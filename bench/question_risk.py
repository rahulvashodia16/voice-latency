"""Prefix ambiguity screen for English questions. Offline copies, no response audio."""

import argparse
import io
import json
from pathlib import Path

import numpy as np

from bench.turn_delay_replay import (
    GROUPS,
    DirectRequest,
    Replay,
    logger,
    main_clips,
    worker,
    write_rows,
)


def missing_content(tags):
    # A finite verb and a predicate with no content-bearing object. This is
    # only a signal of possible continuation, never proof of a missing word.
    return tags[:3] == ["Verb", "Pronoun", "Verb"] and tags[3:] in (
        ["Pronoun"],
        ["Determiner"],
        ["Preposition"],
        ["Conjunction"],
    )


class QuestionRisk:
    def __init__(self, engine):
        self.engine = engine
        self.checks = {}

    def __call__(self, t, quiet, text, tentative, audio, delay):
        if self.mode == "unchanged" or tentative or not text or quiet < 96 or not text.endswith("?"):
            return delay
        if len(text.split()) != 4:
            return delay
        key = (t - quiet, text)
        if key not in self.checks:
            grammar = self.engine.grammar
            eligible = missing_content(grammar.tag(text))
            if grammar.child is None:
                raise RuntimeError("Syntax helper unavailable")
            self.checks[key] = self.engine.score(np.concatenate(audio[-250:])) if eligible else None
        p = self.checks[key]
        if p is not None:
            if self.mode == "syntax" or p <= 0.5:
                return max(720, delay)
        return delay

    def observe(self, mode):
        test = self.engine
        self.mode = mode
        test.index = 0
        raw = io.BytesIO(test.pcm)
        test.hooked.__globals__["probe"] = self
        return [
            (raw.tell() // 32, text)
            for kind, text in test.hooked(
                raw,
                test.asr,
                test,
                None,
                worker.WAIT_MS["medium"],
                decoder=test.decode,
                recover=True,
                direct=test.direct,
                guard_restarts=True,
                defer_statements=True,
            )
            if kind == "end"
        ]


def run(folder, dest):
    labels = json.loads((folder / "input.json").read_text())["turns"]
    pairing = {r["file"]: r for r in labels}
    GROUPS["pairs"] = folder
    rows = []
    logger.remove()
    with DirectRequest() as grammar:
        engine = Replay(grammar)
        for i, (item, pcm) in enumerate(main_clips()):
            engine.begin(pcm)
            risk = QuestionRisk(engine)
            outcomes = {mode: risk.observe(mode) for mode in ("unchanged", "syntax", "syntax_smart")}
            first = outcomes["unchanged"]
            base = [(e["t"], e["text"]) for e in engine.run("defer", True)[0] if e["event"] == "end"]
            if not first or base != first:
                raise ValueError("Unmatched baseline or missing utterance")
            paired = item["group"] == "pairs"
            ref = pairing[Path(item["clip"]).name] if paired else {}
            if paired and item["sha256"] != ref["sha256"]:
                raise ValueError("Changed source")
            for mode, events in outcomes.items():
                start, end = events[0][0] - item["end"], events[-1][0] - item["end"]
                rows.append(
                    dict(
                        group=item["group"],
                        clip=item["clip"],
                        sha256=item["sha256"],
                        mode=mode,
                        pause_ms=ref.get("pause_ms"),
                        pair=ref.get("pair"),
                        voice=ref.get("voice"),
                        early=int(start < 0),
                        split=int(len(events) > 1),
                        first_ms=start,
                        last_ms=end,
                        changed=int(events != first),
                        transcript=" | ".join(s for _, s in events),
                    )
                )
            if i % 40 == 0:
                print(i + 1, item["group"], flush=True)
    write_rows(dest, rows)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("dest", type=Path)
    args = cli.parse_args()
    run(args.folder, args.dest)
