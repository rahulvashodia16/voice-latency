"""Local service envelopes shared by the opt-in cloud workers on this host.

Occupancy is independent of the spend ledger. A dropped Python consumer does
not release capacity. Uncertain terminations keep a local cooldown. These
limits bound our own starts and cannot reveal an account's remote queues.
"""

import sqlite3
import time
from collections import defaultdict
from contextlib import nullcontext
from contextvars import ContextVar
from dataclasses import dataclass

from control.budget import CloudMeter


@dataclass(frozen=True)
class Limit:
    simultaneous: int
    per_second: int
    reserve: int
    cooldown: float


# Host safety settings, separate from any provider plan. Short connections
# may overlap. Leave confirmed traffic room for an extra stream in each call.
LIMITS = {
    "openai": Limit(12, 24, 4, 20),
    "elevenlabs": Limit(5, 10, 2, 20),
    "deepgram": Limit(6, 8, 2, 60),
}
optional_work = ContextVar("optional_work", default=False)


def _measure(trace, kind):
    if getattr(trace, "measure_media", False) is True:
        media = getattr(trace, "media", None)
        if media is not None:
            return media.synchronous(kind)
    return nullcontext()


class Pressure(RuntimeError):
    pass


@dataclass
class Permit:
    pool: object
    row: int
    provider: str
    closed: bool = False

    def finish(self, *, certain):
        if self.closed:
            return
        self.closed = True
        now = self.pool.clock()
        until = now if certain else now + self.pool.limits[self.provider].cooldown
        try:
            with _measure(self.pool.trace, "permit_finish"), self.pool.db:
                self.pool.db.execute(
                    "UPDATE voice_slots SET until=? WHERE rowid=? AND provider=? AND until>?",
                    (until, self.row, self.provider, now),
                )
        except sqlite3.Error:
            # Failed cleanup leaves the original longer lease in place.
            self.pool.trace.log("permit_cleanup_failed", provider=self.provider)
            return
        self.pool.trace.log("permit_end", provider=self.provider, permit=self.row, certain=certain)


class Admission:
    def __init__(self, db, trace, *, limits=None, clock=time.time):
        self.db, self.trace, self.limits, self.clock = db, trace, limits or LIMITS, clock
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS voice_slots (
                       slot INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT NOT NULL,
                       started REAL NOT NULL, until REAL NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS voice_slots_provider ON voice_slots(provider)")
            db.execute(
                "DELETE FROM voice_slots WHERE until < ? AND started < ?", (clock() - 60, clock() - 60)
            )

    def snapshot(self, provider):
        now = self.clock()
        row = self.db.execute(
            """SELECT count(*) FILTER(WHERE until>?),
            count(*) FILTER(WHERE started>?) FROM voice_slots WHERE provider=?""",
            (now, now - 1, provider),
        ).fetchone()
        return dict(active=row[0], recent=row[1])

    def request(self, provider, *, optional=False):
        limit = self.limits[provider]
        reserve = limit.reserve if optional else 0
        with _measure(self.trace, "permit_begin"), self.db:
            self.db.execute("BEGIN IMMEDIATE")
            counts = self.snapshot(provider)
            if (
                counts["active"] >= limit.simultaneous - reserve
                or counts["recent"] >= limit.per_second - reserve
            ):
                self.trace.log("admission_refused", provider=provider, optional=optional, **counts)
                raise Pressure("host capacity")
            now = self.clock()
            # Text and speech requests have bounded absolute deadlines.
            # Recognition lifetime is renewed by the audio driver.
            row = self.db.execute(
                "INSERT INTO voice_slots(provider,started,until) VALUES (?,?,?)",
                (provider, now, now + limit.cooldown + 30),
            ).lastrowid
        self.trace.log("permit_begin", provider=provider, permit=row, optional=optional, **counts)
        return Permit(self, row, provider)

    def renew(self, permit):
        if permit.pool is not self or permit.closed:
            raise Pressure("Inactive permit")
        with _measure(self.trace, "permit_renew"), self.db:
            self.db.execute("BEGIN IMMEDIATE")
            now = self.clock()
            cursor = self.db.execute(
                "UPDATE voice_slots SET until=? WHERE rowid=? AND provider=? AND until>?",
                (now + self.limits[permit.provider].cooldown + 30, permit.row, permit.provider, now),
            )
            if cursor.rowcount != 1:
                permit.closed = True
                self.trace.log("permit_expired", provider=permit.provider, permit=permit.row)
                raise Pressure("Expired permit")


class RecordedMeter(CloudMeter):
    """Expose this call's reservations and estimated usage without reading others."""

    def __init__(self, path, trace):
        super().__init__(path)
        self.trace = trace
        self.reservations = {}
        self.posted = {}
        self.admission = Admission(self.db, trace)

    def reserve(self, provider, micros, detail):
        with _measure(self.trace, "reserve"):
            row = super().reserve(provider, micros, detail)
        self.reservations[row] = (provider, micros)
        return row

    def settle_openai(self, row, held, used):
        if (
            row in self.posted
            or self.reservations.get(row) != ("openai", held)
            or type(used) is not int
            or not 0 < used <= held
        ):
            return
        with _measure(self.trace, "settle"):
            super().settle_openai(row, held, used)
        self.posted[row] = used

    def ledger(self):
        result = defaultdict(lambda: dict(reserved=0, posted=0, unresolved=0))
        for row, (provider, value) in self.reservations.items():
            entry = result[provider]
            entry["reserved"] += value
            if row in self.posted:
                entry["posted"] += self.posted[row]
            else:
                entry["unresolved"] += value
        return dict(result)

    def close(self):
        try:
            self.trace.log("reservations", micros=self.ledger())
        finally:
            super().close()
