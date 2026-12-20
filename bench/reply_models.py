"""Compare grounded answers on controlled text without changing the call profile."""

import argparse
import asyncio
from pathlib import Path

from bench.calculator_screen import CASES as arithmetic
from bench.reply_policy import CASES, run
from workers.answer import POLICY
from workers.tiers import DEFAULT, PROFILES

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--other", choices=sorted(PROFILES.keys() - {DEFAULT}), default="sol-fast")
    parser.add_argument("--paid", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    models = (DEFAULT, args.other)
    asyncio.run(
        run(
            args.folder,
            args.paid,
            resume=args.resume,
            cases=CASES + arithmetic,
            policies={m: POLICY for m in models},
            profiles={m: m for m in models},
        )
    )
