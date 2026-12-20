"""Rebuild the optional CMUdict English homophone index without any call data.

A row stores one phoneme sequence including stress, followed by every matching
spelling of 4-64 letters. A word may occur on several rows. Redistribution of
the derived data requires the accompanying original license.
"""

import argparse
import re
import shutil
from collections import defaultdict
from pathlib import Path

from scripts.models import ROOT, fetch, verified

REVISION = "74790861f652b15e4ac49015a90074ad62a27690"
FILES = {
    "cmudict.dict": "81917843c7f44ce2b094ac63873c2c7a4cf802040792c455ba3ca406891c3d22",
    "LICENSE": "bd4ce8e44170a5f9f481310ca85c51de3c4f851a65e679b40e603b143bd3542a",
}
BASE = f"https://raw.githubusercontent.com/cmusphinx/cmudict/{REVISION}"
OUTPUT = Path(__file__).resolve().parents[1] / "workers" / "lexicon"


def homophones(lines):
    groups = defaultdict(set)
    for line in lines:
        entry, *phones = line.partition("#")[0].split()
        word = re.sub(r"\(\d+\)$", "", entry)
        if phones and re.fullmatch("[a-z]{4,64}", word):
            groups[" ".join(phones)].add(word)
    for phones, words in sorted(groups.items()):
        if len(words) > 1:
            yield phones + "\t" + " ".join(sorted(words)) + "\n"


def build(source, out):
    if not all(verified(source / key, digest) for key, digest in FILES.items()):
        raise ValueError("Unverified CMUdict dictionary or license")
    with (source / "cmudict.dict").open(encoding="utf-8") as stream:
        rows = list(homophones(stream))
    out.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(source / "LICENSE", out / "LICENSE")
    (out / "english.tsv").write_text("".join(rows), encoding="ascii")
    print(len(rows), "distinct sounds with multiple spellings")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, help="Previously downloaded CMUdict folder")
    p.add_argument("--out", type=Path, default=OUTPUT)
    args = p.parse_args()
    source = args.source or ROOT / "cmudict"
    if not args.source:
        for name, digest in FILES.items():
            fetch(f"{BASE}/{name}", source / name, digest)
    build(source, args.out)
