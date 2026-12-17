"""Pre-authorize bounded sessions. The ledger deliberately never returns unused amounts."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

LIMITS = {"deepgram": 3000, "elevenlabs": 3000, "openai": 5000}  # cents, exclusive
CASCADE = {"deepgram": 2, "elevenlabs": 4, "openai": 2}
REALTIME = {"deepgram": 0, "elevenlabs": 0, "openai": 25}


class Budget:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=5)
        self.db.execute("""CREATE TABLE IF NOT EXISTS reservations (
            session TEXT PRIMARY KEY, started REAL, deepgram INTEGER,
            elevenlabs INTEGER, openai INTEGER)""")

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
        }.get(worker, CASCADE)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            total = self.total()
            for name, cap in LIMITS.items():
                if total[name] + cents[name] >= cap:
                    raise RuntimeError(f"{name} session reservation would reach the spending limit")
            self.db.execute(
                "INSERT INTO reservations VALUES (?,?,?,?,?)",
                (session, time.time(), *(cents[k] for k in LIMITS)),
            )
        return cents.copy()

    def close(self):
        self.db.close()
