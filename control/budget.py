"""Pre-authorize bounded sessions. The ledger deliberately never returns unused amounts."""

from __future__ import annotations

import math
import sqlite3
import time
from pathlib import Path

LIMITS = {"deepgram": 3000, "elevenlabs": 3000, "openai": 5000}  # cents, exclusive
CASCADE = {"deepgram": 2, "elevenlabs": 4, "openai": 2}
REALTIME = {"deepgram": 0, "elevenlabs": 0, "openai": 25}
# The same conservative rate as a 240-character, four-cent session.
CHARS_PER_CENT = 60


class Budget:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=5)
        self.db.execute("""CREATE TABLE IF NOT EXISTS reservations (
            session TEXT PRIMARY KEY, started REAL, deepgram INTEGER,
            elevenlabs INTEGER, openai INTEGER)""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS speech_units (
            id INTEGER PRIMARY KEY CHECK(id = 1), used INTEGER NOT NULL)""")

    def total(self):
        row = self.db.execute(
            "SELECT sum(deepgram),sum(elevenlabs),sum(openai) FROM reservations"
        ).fetchone()
        return {k: v or 0 for k, v in zip(LIMITS, row, strict=True)}

    def reserve(self, session: str, worker: str):
        cents = {
            "livekit_realtime": REALTIME,
            "narration": dict(deepgram=0, elevenlabs=6, openai=0),
            "chat": dict(deepgram=0, elevenlabs=0, openai=2),
            "flux": dict(deepgram=2, elevenlabs=0, openai=0),
            "metered": {**CASCADE, "elevenlabs": 0},
        }.get(worker, CASCADE)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if worker == "metered" and self.remaining_speech() <= 0:
                raise RuntimeError("elevenlabs session reservation would reach the spending limit")
            self._insert(session, cents)
        return cents.copy()

    def _insert(self, session, cents):
        total = self.total()
        for name, cap in LIMITS.items():
            if total[name] + cents[name] >= cap:
                raise RuntimeError(f"{name} session reservation would reach the spending limit")
        self.db.execute(
            "INSERT INTO reservations VALUES (?,?,?,?,?)",
            (session, time.time(), *(cents[k] for k in LIMITS)),
        )

    def _used(self):
        return self.db.execute("SELECT coalesce(max(used), 0) FROM speech_units").fetchone()[0]

    def remaining_speech(self):
        free = LIMITS["elevenlabs"] - 1 - self.total()["elevenlabs"]
        return free * CHARS_PER_CENT + (-self._used()) % CHARS_PER_CENT

    def speech(self, chars):
        """Prepay each new block before sending text, including canceled drafts and retries."""
        if type(chars) is not int or chars <= 0:
            raise ValueError("A positive speech length is required")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            used = self._used()
            new = used + chars
            cents = math.ceil(new / CHARS_PER_CENT) - math.ceil(used / CHARS_PER_CENT)
            if cents:
                self._insert(f"speech-{new}", dict(deepgram=0, elevenlabs=cents, openai=0))
            self.db.execute("INSERT OR REPLACE INTO speech_units VALUES (1, ?)", (new,))

    def close(self):
        self.db.close()
