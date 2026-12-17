"""Time fresh interpreter launches without a server, microphone, or API call."""

import asyncio
import time

from bench.run import OUT, save_json
from control.rooms import LOCAL, Worker


async def measure():
    (LOCAL / "log").mkdir(exist_ok=True, parents=True)
    OUT.mkdir(exist_ok=True)
    timings = []
    names = ("livekit", "pipecat")
    for i in range(3):
        for name in names[:: -1 if i % 2 else 1]:
            worker = Worker(name)
            try:
                start = time.perf_counter()
                await worker.boot()
                elapsed = round((time.perf_counter() - start) * 1000, 2)
                assert elapsed > 0 and worker.process.returncode is None
                timings.append(dict(worker=name, run=i + 1, process_ms=elapsed))
                print(name, elapsed, "ms", flush=True)
            finally:
                await worker.close()
    save_json(OUT / "cold.json", timings)


if __name__ == "__main__":
    asyncio.run(measure())
