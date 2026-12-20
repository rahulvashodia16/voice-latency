"""Display the predeclared counts. Each recording appears twice per codec and decoder."""

import csv
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ARMS = ("v2-retry", "v2-long", "nemotron", "zipformer")
N = {"public": 31, "voice1": 10, "voice2": 10, "names": 12, "numbers": 48}


def group(path):
    with path.open(newline="") as f:
        return [r for r in csv.DictReader(f) if r["order"] == "all"]


def counts(root):
    t = group(root / "summary.csv")
    by_key = {(r["source"], r["codec"], r["mode"]): r for r in t}
    keys = {(s, c, a) for s in N for c in ("PCM", "PCMU") for a in ARMS}
    if len(t) != len(keys) or by_key.keys() != keys:
        raise ValueError("Missing or duplicate result group")
    pairs = {
        (r["source"], r["codec"]): r for r in group(root / "paired.csv")
        if r["mode"] == "v2-long" and r["control"] == "v2-retry" and r["metric"] == "stable_end"
    }
    totals = defaultdict(lambda: [0] * len(ARMS))
    for s, n in N.items():
        for c in ("PCM", "PCMU"):
            p = pairs[s, c]
            values = []
            for i, a in enumerate(ARMS):
                r = by_key[s, c, a]
                if int(r["n"]) != n * 2:
                    raise ValueError(f"Changed group size on {s}, {c}, {a}")
                values.append(int(r["stable_end"]))
                for name in (
                    "n", "stable_end", "stable_120", "final_exact", "split", "errors",
                    "words", "events", "drops", "disabled", "revised", "retries", "cpu_s", "wall_s",
                ):
                    cast = float if name.endswith("_s") else int
                    totals[name][i] += cast(r[name])
            gains = [int(p[k]) for k in ("wins", "losses", "won_both_directions", "lost_both_directions")]
            if values[1] - values[0] != gains[0] - gains[1]:
                raise ValueError("Paired counts out of balance")
            print(s, c, 2 * n, *values, *gains, sep=" | ")
    for name, values in totals.items():
        print(name, *(round(v, 2) for v in values), sep=" | ")


if __name__ == "__main__":
    counts(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "tables")
