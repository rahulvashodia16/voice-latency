"""One isolated, sequential inference process for the notes experiment."""

import argparse
import json
import sys
import time
from dataclasses import asdict

from bench.note_reader import Reader


def run(full):
    before = time.perf_counter()
    model = Reader(full=full)
    model.read("An empty room.", "Where is it?")
    print(json.dumps({"ready_ms": round(1000 * (time.perf_counter() - before), 3)}), flush=True)
    for line in sys.stdin:
        notes, question = json.loads(line)
        start = time.perf_counter()
        span = model.read(notes, question)
        ms = round(1000 * (time.perf_counter() - start), 3)
        print(json.dumps(dict(ms=ms, span=asdict(span) if span else None)), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--full", action="store_true")
    run(cli.parse_args().full)
