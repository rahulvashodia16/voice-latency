"""Offline, paired detector screen. Reads the two plans and JSONL logs only.

Full-window local transcripts cannot establish causal availability, latency,
streaming precision or the effect of any clarification on answer quality.
"""

import argparse
import json
from collections import defaultdict
from pathlib import Path

from bench.decoder_screen import spelling
from bench.line_report import important, numeric
from bench.protected_shadow import LOW, detect, normalized

_CODEC = {"wide": "linear", "phone": "PCMU"}


def _score(text):
    tokens = spelling(text)
    return tokens, numeric(tokens), important(tokens)


def _scores(event):
    words = event.get("words") or []
    if [w.get("word") for w in words] != event["text"].split():
        return ()
    return tuple(w.get("confidence") for w in words)


def _lines(folder, plan):
    expected = {(x["uid"], x["kind"], x["region"]): x["pcm"] for x in plan["order"]}
    if not expected or len(expected) != len(plan["order"]):
        raise ValueError("Empty or duplicate line plan")
    started, ended = set(), set()
    with (folder / "records.jsonl").open() as f:
        for line in f:
            r = json.loads(line)
            key = (r["uid"], r["kind"], r["region"])
            if key not in expected or r["pcm"] != expected[key]:
                raise ValueError("Unplanned line observation or changed PCM")
            if r["state"] == "started" and key not in started:
                started.add(key)
            elif r["state"] == "terminal" and key in started and key not in ended:
                ended.add(key)
                if r["kind"] in _CODEC:
                    yield r
            else:
                raise ValueError("Duplicate or out-of-order line observation")
    if ended != set(expected):
        raise ValueError("Incomplete line observations")


def _local(folder, manifest, level):
    plan = json.loads((folder / "plan.json").read_text())
    models = plan["models"]
    if not models or len(models) != len(set(models)):
        raise ValueError("Empty or duplicate model list")
    expected = (dict(s, model=m) for m in models for s in plan["samples"])
    local = {}
    base = {}
    transformed = {}
    with (folder / "results.jsonl").open() as f:
        for line, s in zip(f, expected, strict=True):
            r = json.loads(line)
            if any(r[k] != v for k, v in s.items()):
                raise ValueError("Local observations differ from plan")
            if plan["inputs"][s["source"]] != manifest:
                continue
            index = r["turn"], r["codec"], r["model"]
            dither = r.get("dither", plan.get("dither_level", 0))
            if not dither:
                if index in base:
                    raise ValueError("Duplicate local PCM in the same condition")
                base[index] = r
            if dither == level:
                if index in transformed:
                    raise ValueError("Duplicate transformed audio")
                transformed[index] = r
    if set(base) != set(transformed):
        raise ValueError("Incomplete transformation pairs")
    for index, original in base.items():
        r = transformed[index]
        if original["reference"] != r["reference"] or (level and original["sha256"] == r["sha256"]):
            raise ValueError("Invalid source for transformation")
        key = original["sha256"], original["codec"], original["model"]
        if key in local:
            raise ValueError("Repeated acoustic input")
        local[key] = r
    return models, local


def paired(lines, window, level=0, labels=None):
    plan = json.loads((lines / "plan.json").read_text())
    models, local = _local(window, plan["manifest"], level)
    regional_only = plan.get("regional_only", False)
    if type(regional_only) is not bool:
        raise ValueError("Invalid schedule mode")
    references = {}
    if labels is not None:
        turns = json.loads(labels.read_text())["turns"]
        references = {t["sha256"]: (i, t["text"]) for i, t in enumerate(turns, 1)}
        if (
            len(references) != len(turns)
            or set(references) != {r["uid"] for r in plan["order"]}
            or not all(text.strip() for _, text in references.values())
        ):
            raise ValueError("Mismatched offline references")
    used, identities, conditions = set(), {}, defaultdict(set)
    for line in _lines(lines, plan):
        codec = _CODEC[line["kind"]]
        uid = line["uid"]
        conditions[uid].add((line["region"], codec))
        for model in models:
            key = (line["pcm"], codec, model)
            if key not in local:
                raise ValueError(f"Missing local observation for {codec}, {model}")
            used.add(key)
            sample = local[key]
            if references:
                position, ref = references[uid]
                if sample["turn"] != position or sample["reference"] != "":
                    raise ValueError("Expected a masked turn with matching position")
                sample = dict(sample, reference=ref)
            elif not sample["reference"].strip():
                raise ValueError("Missing offline reference")
            identity = (sample["source"], sample["turn"], sample["reference"])
            if identities.setdefault(uid, identity) != identity:
                raise ValueError("Different turn or label across matched conditions")
            yield line, sample
    if not used or used != set(local) or len(set(identities.values())) != len(identities):
        raise ValueError("Incomplete or ambiguous pairing")
    required = {("in", "linear"), ("in", "PCMU")}
    if not regional_only:
        required.add(("global", "PCMU"))
    if any(c != required for c in conditions.values()):
        raise ValueError("Unbalanced primary conditions")


def assess(line, sample):
    primary = [e for e in line["events"] if e["kind"] == "EndOfTurn"]
    valid = len(primary) == 1 and "failure" not in line and bool(primary[0]["text"].strip())
    available = bool(sample["text"].strip()) and "error" not in sample
    primary_text = primary[0]["text"] if valid else ""
    local_text = sample["text"] if available else ""
    scores = _scores(primary[0]) if valid else ()
    flag = detect(primary_text, local_text, scores, complete=True) if valid and available else None

    # References first enter here, after the decision. Restrict strict capture
    # credit to a complete alternate matching both normalizations.
    reference = sample["reference"]
    words, numbers, critical = _score(reference)
    heard, values, important = _score(primary_text)
    local_exact = (
        available and _score(local_text)[0] == words and normalized(local_text) == normalized(reference)
    )
    critical_error = valid and important != critical
    return dict(
        turn=sample["turn"],
        codec=sample["codec"],
        model=sample["model"],
        region=line["region"],
        valid_primary=valid,
        local_available=available,
        aligned_scores=bool(scores),
        primary_exact=valid and heard == words,
        numeric_error=valid and values != numbers,
        critical_error=critical_error,
        local_exact=local_exact,
        opportunity=critical_error and local_exact,
        kind=flag.kind if flag else None,
        confidence=flag.confidence if flag else None,
        low=bool(flag and flag.low),
    )


def summarize(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[r["region"], r["codec"], r["model"]].append(r)
    for (region, codec, model), group in sorted(groups.items()):
        for policy in ("all", "low"):
            flags = [r for r in group if r["kind"] and (policy == "all" or r["low"])]
            yield dict(
                region=region,
                codec=codec,
                model=model,
                policy=policy,
                n=len(group),
                invalid_primary=sum(not r["valid_primary"] for r in group),
                unavailable_local=sum(not r["local_available"] for r in group),
                aligned_scores=sum(r["aligned_scores"] for r in group),
                primary_exact=sum(r["primary_exact"] for r in group),
                critical_errors=sum(r["critical_error"] for r in group),
                numeric_errors=sum(r["numeric_error"] for r in group),
                opportunities=sum(r["opportunity"] for r in group),
                flags=len(flags),
                missing_confidence=sum(r["confidence"] is None for r in flags),
                exact_false_alarms=sum(r["primary_exact"] for r in flags),
                probe_false_alarms=sum(not r["critical_error"] for r in flags),
                confirmed_captures=sum(r["opportunity"] for r in flags),
                numeric_captures=sum(r["numeric_error"] and r["local_exact"] for r in flags),
                unverified=sum(r["critical_error"] and not r["local_exact"] for r in flags),
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lines", type=Path)
    parser.add_argument("window", type=Path)
    parser.add_argument(
        "--detail", type=Path, help="Create a new per-turn JSONL file without transcripts"
    )
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--local-dither", type=int, default=0, choices=(0, 8))
    args = parser.parse_args()
    rows = [
        assess(line, sample)
        for line, sample in paired(args.lines, args.window, args.local_dither, args.labels)
    ]
    if args.detail:
        with args.detail.open("x") as stream:
            for row in rows:
                print(json.dumps(row), file=stream)
    print(
        json.dumps(
            {
                "scope": "offline_full_window",
                "local_dither": args.local_dither,
                "low_below": LOW,
                "groups": list(summarize(rows)),
            },
            indent=2,
        )
    )
