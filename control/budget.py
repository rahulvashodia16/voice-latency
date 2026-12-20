"""Pre-authorize the fixed trials and check voice credit for interactive calls."""

from __future__ import annotations

import math
import os
import sqlite3
import time
from pathlib import Path

import aiohttp

LIMITS = {"deepgram": 3000, "elevenlabs": 3000, "openai": 5000}  # cents, exclusive
# Separate cloud ledger. Amounts include outstanding reservations, in cents.
CLOUD_LIMITS = {"deepgram": 5000, "elevenlabs": 5000, "openai": 7000}
CASCADE = {"deepgram": 2, "elevenlabs": 4, "openai": 2}
REALTIME = {"deepgram": 0, "elevenlabs": 0, "openai": 25}
# The same conservative rate as a 240-character, four-cent session.
CHARS_PER_CENT = 60


async def check_voice_credit():
    """Read only the balance signal. Some synthesis keys cannot read subscription data."""
    unknown = "Voice credit could not be verified. Provider charges may apply."
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4)) as client:
            async with client.get(
                "https://api.elevenlabs.io/v1/user/subscription",
                headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"]},
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    return unknown
                data = await response.json()
                remaining = int(data["character_limit"]) - int(data["character_count"])
    except (aiohttp.ClientError, TimeoutError, KeyError, TypeError, ValueError):
        return unknown
    if remaining <= 0 and not data.get("can_extend_character_limit"):
        raise RuntimeError(
            "No ElevenLabs speech credits remaining. Check billing before starting a call."
        )
    if remaining < 1000:
        return "ElevenLabs credit is low. Longer calls may incur overages or stop."
    return ""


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


class CloudMeter:
    """Separate authorization for the three-provider experiment, in millionths of a dollar."""

    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=5)
        self.db.execute("CREATE TABLE IF NOT EXISTS fees (provider TEXT, micros INTEGER, detail TEXT, stamp REAL)")

    def total(self):
        return dict(self.db.execute("SELECT provider, sum(micros) FROM fees GROUP BY provider"))

    def reserve(self, provider, micros, detail):
        if type(micros) is not int or micros <= 0:
            raise ValueError("Expected a positive reservation")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            # Hold the same writer lock across the check and insert, but
            # aggregate only this provider. Do not sort all historical fees
            # or reuse any total from a previous transaction.
            row = self.db.execute(
                "SELECT sum(micros) FROM fees WHERE provider=? GROUP BY provider", (provider,)
            ).fetchone()
            used = row[0] if row is not None else 0
            if used + micros >= CLOUD_LIMITS[provider] * 10000:
                raise RuntimeError(f"{provider} spending limit")
            return self.db.execute(
                "INSERT INTO fees VALUES (?,?,?,?)", (provider, micros, detail, time.time())
            ).lastrowid

    def settle_openai(self, row, held, used):
        # Only a completed response with metered usage can release its own excess reservation.
        if type(used) is not int or not 0 < used < held:
            return
        with self.db:
            self.db.execute(
                "UPDATE fees SET micros=? WHERE rowid=? AND provider='openai' AND micros=?",
                (used, row, held),
            )

    def close(self):
        self.db.close()
