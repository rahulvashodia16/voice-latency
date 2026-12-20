"""Deterministic serializer test. Pure Python, no SDK, providers or stored speech."""

import json
import random
import sys
from pathlib import Path
from types import SimpleNamespace

if not sys.flags.isolated:
    raise RuntimeError("run with -IB")
sys.path.insert(0, str(Path.cwd()))
from workers.playout import NativeReceipt

rnd = random.Random(281930)


def packet(data):
    return SimpleNamespace(
        data=memoryview(data).cast("h"), sample_rate=24000, num_channels=1,
        samples_per_channel=len(data) // 2,
    )


def submit(items, held, fault):
    receipt = NativeReceipt()
    src = object()
    count = 0

    def expect(phrase, split):
        receipt.expect(phrase[:split], first=True)
        receipt.expect(phrase[split:], first=False)

    if held:
        for phrase, split, _ in items:
            expect(phrase, split)
    for i, (phrase, split, pad) in enumerate(items):
        if not held:
            expect(phrase, split)
        payload = bytearray(phrase + pad)
        if i + 1 == len(items):
            mid = len(phrase) // 2 & ~1
            if fault == "alter":
                payload[mid] ^= 0x80
            if fault == "extra":
                payload.extend(b"\x00\x08")
            if fault == "omit":
                del payload[mid:mid + 2]
        while payload:
            n = min(len(payload), 2 * rnd.randint(1, 240))
            receipt.accept(src,packet(payload[:n]))
            del payload[:n]
            count += 1
    return receipt.matches(),count


accepted = {}
packets = 0
for k in range(768):
    items = []
    total = 0
    for _ in range(1 + k % 5):
        leading = rnd.randint(0, 192)
        n = rnd.randint(481, 1320)
        phrase = (bytes(2 * leading) + b"\x00\x07" + rnd.randbytes(2 * n)
                  + b"\x00\xfc" + bytes(2 * rnd.randint(0, 191)))
        split = 2 * (leading + 1 + rnd.randint(240, n))
        total += len(phrase)
        padding = rnd.choice([0, 480, -total % 960])
        total += padding
        items.append((phrase, split, bytes(padding)))
    for fault in ("clean", "alter", "extra", "omit"):
        result, count = submit(items, k % 2, fault)
        packets += count
        accepted[fault] = accepted.get(fault, 0) + result
        if result != (fault == "clean"):
            raise AssertionError((k, fault))
print(json.dumps(dict(accepted=accepted, attempts_per_setting=768, packets=packets),sort_keys=True))

