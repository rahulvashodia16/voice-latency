"""Offline, source-locked paired vocabulary review. Never imports an ASR client or calls a provider."""

import argparse
import csv
import hashlib
import io
import json
import math
import os
import random
import re
import statistics
import unicodedata
from datetime import datetime
from pathlib import Path

from bench.vocabulary_marks import verify
from bench.vocabulary_material import digest, save
from workers.vocabulary import read_vocabulary

SMALL = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "zero ten twenty thirty forty fifty".split()
NUMBER_WORDS = set(
    SMALL + TENS + ["sixty", "seventy", "eighty", "ninety", "hundred", "thousand", "million"]
)
NEGATION = {"no", "not", "never", "cannot", "without"}
CORRECTION = {"actually", "sorry", "meant", "no", "switch", "change", "instead", "correction"}
CATALOG = {"direct", "correction"}
NEUTRAL = {"time", "quantity", "polarity"}
NAME = CATALOG | {"confusable"}


def tokens(text):
    text = unicodedata.normalize("NFC", text).casefold().replace("’", "'")
    text = re.sub(r"\bdon't\b", "do not", text)
    text = re.sub(r"\bdidn't\b", "did not", text)
    result = []
    for part in re.findall(r"[^\W\d_]+|\d+", text):
        if part.isdecimal() and len(part) <= 2 and int(part) < 60:
            n = int(part)
            if n >= 20:
                result.append(TENS[n // 10])
                if n % 10:
                    result.append(SMALL[n % 10])
            else:
                result.append(SMALL[n])
        else:
            result.append(part)
    return result


def edits(reference, heard):
    previous = list(range(len(heard) + 1))
    for i, word in enumerate(reference, 1):
        current = [i]
        for j, other in enumerate(heard, 1):
            current.append(min(previous[j] + 1, current[-1] + 1, previous[j - 1] + (word != other)))
        previous = current
    return previous[-1]


def strict_field(ref, heard, names):
    expected = tokens(ref["field"])
    if ref["group"] in NAME:
        target = expected[0]
        old = ref["prior"].casefold()
        places = [(i, word) for i, word in enumerate(heard) if word in names]
        if not places or places[-1][1] != target or any(w not in (target, old) for _, w in places):
            return False
        earlier = [i for i, w in places if w == old]
        if earlier and not CORRECTION.intersection(heard[earlier[-1] + 1 : places[-1][0]]):
            return False
        return True
    if not any(heard[i : i + len(expected)] == expected for i in range(len(heard))):
        return False

    def critical(words):
        return [w for w in words if w in NEGATION or w in NUMBER_WORDS or w.isdecimal()]

    return not names.intersection(heard) and critical(expected) == critical(heard)


def expected_order(refs, seed):
    # Independent reconstruction of the original counterbalanced, seeded offer order.
    rng = random.Random(seed)
    keys = sorted(refs)
    rng.shuffle(keys)
    first = [False, True] * (len(keys) // 2)
    if len(keys) % 2:
        first.append(rng.choice([False, True]))
    rng.shuffle(first)
    return [
        dict(pcm=key, enabled=mode)
        for key, enabled in zip(keys, first, strict=True)
        for mode in (enabled, not enabled)
    ]


def load(root, replay):
    refs, rules = verify(root)
    terms = {term.casefold() for term in read_vocabulary(root / "catalog.txt")}
    private = root / "private"
    marks = json.loads((private / "marks.lock.json").read_text())
    ends = marks["end_sample"]
    if digest(private / "audio.lock.json") != marks["audio_sha256"] or set(ends) != set(refs):
        raise ValueError("Mismatched speech-end annotations")
    if any(type(n) is not int or not 0 < n <= refs[key]["samples"] for key, n in ends.items()):
        raise ValueError("Invalid speech end")
    sealed = datetime.fromisoformat(marks["created"]).timestamp()
    plan, *events = map(json.loads, replay.read_text().splitlines())
    model = "flux-general-multi" if rules["setup"] == "adaptive" else "flux-general-en"
    order = expected_order(refs, rules["seed"])
    expected = dict(
        state="schedule",
        seed=rules["seed"],
        strategy=rules["setup"],
        model=model,
        term_count=len(terms),
        lead_ms=320,
        tail_ms=2400,
        drain_ms=300,
        order=order,
        source_sha256={k: r["source_sha256"] for k, r in refs.items()},
    )
    if plan != expected:
        raise ValueError("Probe schedule, source audio or setup changed")
    offers = []
    for ordinal, spec in enumerate(order):
        if not events:
            break
        start = events.pop(0)
        if start != {**spec, "ordinal": ordinal, "state": "started", "started": start["started"]}:
            raise ValueError("Missing, reordered or repeated offer")
        if not math.isfinite(start["started"]) or start["started"] < sealed:
            raise ValueError("Replay began before speech ends were sealed")
        if not events:
            offers.append({**start, "state": "interrupted"})
            break
        row = events.pop(0)
        if row["state"] not in {"recorded", "failed"} or any(
            row.get(k) != value for k, value in start.items() if k != "state"
        ):
            raise ValueError("Offer identity mismatch")
        offers.append(row)
        if row["state"] == "failed":
            if events:
                raise ValueError("Unexpected automatic retry")
            break
        if row.get("acknowledged", False) is not spec["enabled"] or row["reserved_micros"] <= 0:
            raise ValueError("Missing confirmation or reservation")
        if row["offset_ms"] != (40 if rules["setup"] == "adaptive" else 0):
            raise ValueError("Unexpected primary offset")
        if row["source_end_ms"] != 320 + refs[spec["pcm"]]["samples"] / 16:
            raise ValueError("Changed source clock")
        if not isinstance(row["finals"], list) or any(
            not isinstance(f["text"], str) for f in row["finals"]
        ):
            raise ValueError("Malformed final text")
        times = [f["received_ms"] for f in row["finals"]]
        values = [*times, row["ready_ms"], row["peak_slip_ms"]]
        if spec["enabled"]:
            values.append(row["configure_ms"])
        if times != sorted(times) or any(not math.isfinite(v) or v < 0 for v in values):
            raise ValueError("Invalid replay clock")
    if events:
        raise ValueError("Extra records after schedule")
    return plan, refs, terms, ends, offers


def identifier(row):
    raw = [row["pcm"], [f["text"] for f in row.get("finals", [])]]
    return hashlib.sha256(json.dumps(raw, separators=(",", ":")).encode()).hexdigest()[:24]


def blind(refs, offers):
    """One review per unique final sequence for a clip, without condition, order, voice or time."""
    sheet = {}
    for row in offers:
        ref = refs[row["pcm"]]
        heard = [f["text"] for f in row.get("finals", [])]
        if row["state"] != "recorded" or not any(t.strip() for t in heard):
            continue
        key = identifier(row)
        sheet[key] = dict(
            id=key,
            reference=ref["sentence"],
            current=ref["field"],
            superseded=ref["prior"],
            heard=json.dumps(heard, ensure_ascii=False),
            correct="",
            harmful="",
            notes="",
        )
    return [sheet[k] for k in sorted(sheet)]


def csv_text(rows):
    file = io.StringIO()
    if rows:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return file.getvalue()


def read_grades(path, sheet):
    with path.open(encoding="utf-8-sig", newline="") as f:
        grades = list(csv.DictReader(f, strict=True))
    if len(grades) != len(sheet):
        raise ValueError("Incomplete blind review")
    pending = {r["id"]: r for r in sheet}
    result = {}
    for row in grades:
        original = pending.pop(row["id"], None)
        if (
            original is None
            or set(row) != set(original)
            or any(row[k] != original[k] for k in original if k not in {"correct", "harmful", "notes"})
        ):
            raise ValueError("Missing, duplicate or edited candidate")
        ratings = [row[k].strip().lower() for k in ("correct", "harmful")]
        if not set(ratings) <= {"yes", "no"}:
            raise ValueError("Use yes or no for both judgments")
        result[row["id"]] = tuple(value == "yes" for value in ratings)
    return result


def versions(row):
    names = re.findall(r"flux-[a-zA-Z0-9.-]+", json.dumps(row.get("models")))
    return ", ".join(sorted(set(names))) or "unreported"


def score_offer(row, ref, terms, names, end, grades):
    recorded = row["state"] == "recorded"
    finals = row.get("finals", []) if recorded else []
    heard = tokens(" ".join(f["text"] for f in finals))
    expected = tokens(ref["sentence"])
    single = len(finals) == 1
    native = single and finals[0].get("trigger") in (None, "model", "timeout")
    allowed = native and bool(heard)
    correct, harmful = (grades or {}).get(identifier(row), (False, False))
    annotated = grades is not None
    return dict(
        file=ref["file"],
        voice=ref["voice"],
        group=ref["group"],
        enabled=row["enabled"],
        model=versions(row),
        state=row["state"],
        finals=len(finals),
        missing=recorded and not finals,
        split=len(finals) > 1,
        empty=single and not heard,
        strict=allowed and strict_field(ref, heard, names),
        reviewed=(allowed and correct) if annotated else None,
        harmful=harmful if annotated else None,
        inserted=bool((terms & set(heard)) - set(expected)),
        exact=allowed and expected == heard,
        word_edits=edits(expected, heard),
        words=len(expected),
        endpoint_ms=round(finals[0]["received_ms"] - 320 - end / 16, 3) if single else None,
        ready_ms=row.get("ready_ms"),
        configure_ms=row.get("configure_ms"),
        peak_slip_ms=row.get("peak_slip_ms"),
        close_certain=row.get("certain_close"),
        reserved_micros=row.get("reserved_micros", 0),
    )


def distribution(values):
    data = sorted(x for x in values if x is not None)
    if not data:
        return dict(n=0, p50=None, p95=None)
    return dict(
        n=len(data),
        p50=round(statistics.median(data), 3),
        p95=round(data[math.ceil(0.95 * len(data)) - 1], 3),
    )


def metrics(rows, reviewed):
    fields = ["strict", "exact", "missing", "split", "empty", "inserted"]
    if reviewed:
        fields.extend(["reviewed", "harmful"])
    counts = {k: sum(row[k] for row in rows) for k in fields}
    timing = {
        k: distribution(r[k] for r in rows)
        for k in ("ready_ms", "configure_ms", "endpoint_ms", "peak_slip_ms")
    }
    words = sum(r["words"] for r in rows)
    errors = sum(r["word_edits"] for r in rows)
    return dict(
        n=len(rows),
        **counts,
        recorded=sum(r["state"] == "recorded" for r in rows),
        failed=sum(r["state"] != "recorded" for r in rows),
        words=words,
        word_edits=errors,
        wer=round(errors / words, 5) if words else None,
        early=sum((r["endpoint_ms"] or 0) < 0 for r in rows),
        slip_over_40=sum((r["peak_slip_ms"] or 0) > 40 for r in rows),
        uncertain_close=sum(r["close_certain"] is False for r in rows),
        reserved_micros=sum(r["reserved_micros"] for r in rows),
        **timing,
    )


def contrasts(rows, reviewed):
    baseline = {r["file"]: r for r in rows if not r["enabled"]}
    enabled = {r["file"]: r for r in rows if r["enabled"]}
    matched = [(baseline[k], enabled[k]) for k in sorted(baseline.keys() & enabled.keys())]
    stats = {}
    for field in ["strict", "reviewed"] if reviewed else ["strict"]:
        wins = sum(not a[field] and b[field] for a, b in matched)
        losses = sum(a[field] and not b[field] for a, b in matched)
        stats[field] = dict(wins=wins, losses=losses, ties=len(matched) - wins - losses)
    for field in ("endpoint_ms", "ready_ms", "peak_slip_ms"):
        stats[field] = distribution(
            b[field] - a[field] for a, b in matched if a[field] is not None and b[field] is not None
        )
    flags = []
    for a, b in matched:
        if a["group"] in CATALOG:
            continue
        for reason, flag in (
            ("strict_loss", a["strict"] and not b["strict"]),
            ("new_entity", b["inserted"] and not a["inserted"]),
            ("reviewed_loss", a["reviewed"] and not b["reviewed"]),
            ("new_harm", b["harmful"] and not a["harmful"]),
        ):
            if flag:
                flags.append({"file": a["file"], "reason": reason})
    return dict(
        n=len(matched),
        model_mismatches=sum(a["model"] != b["model"] for a, b in matched),
        control_flags=flags,
        **stats,
    )


def summarize(rows, plan, reviewed):
    def block(selected):
        return dict(
            disabled=metrics([r for r in selected if not r["enabled"]], reviewed),
            enabled=metrics([r for r in selected if r["enabled"]], reviewed),
            paired=contrasts(selected, reviewed),
        )

    def matching(field, values):
        return [r for r in rows if r[field] in values]

    groups = dict(
        overall=block(rows),
        catalog=block(matching("group", CATALOG)),
        neutral=block(matching("group", NEUTRAL)),
    )
    for group in sorted(NAME | NEUTRAL):
        groups[group] = block(matching("group", {group}))
    by_voice = {}
    for voice in sorted({r["voice"] for r in rows}):
        subset = matching("voice", {voice})
        by_voice[voice] = dict(
            overall=block(subset), catalog=block([r for r in subset if r["group"] in CATALOG])
        )
    by_model = {name: block(matching("model", {name})) for name in sorted({r["model"] for r in rows})}
    count = len(plan["order"])
    complete = len(rows) == count and all(r["state"] == "recorded" for r in rows)
    comparable = (
        complete and not groups["overall"]["paired"]["model_mismatches"] and "unreported" not in by_model
    )
    return dict(
        status="descriptive" if comparable else "inconclusive",
        reviewed=reviewed,
        planned=count,
        attempted=len(rows),
        unstarted=count - len(rows),
        strategy=plan["strategy"],
        seed=plan["seed"],
        term_count=plan["term_count"],
        groups=groups,
        by_voice=by_voice,
        by_model=by_model,
    )


def markdown(report):
    groups = report["groups"]
    disposition = (
        "This replay is inconclusive."
        if report["status"] == "inconclusive"
        else ("These paired results describe synthetic recordings only.")
    )
    scores = ["strict", "reviewed"] if report["reviewed"] else ["strict"]
    lines = [
        "# Primary recognition with a fixed vocabulary",
        "",
        f"{disposition} The {report['strategy']} test attempted {report['attempted']} of "
        f"{report['planned']} scheduled offers. {report['unstarted']} were never started. "
        f"Every enabled offer used one complete list of {report['term_count']} terms.",
        "",
        "A usable field requires one nonempty native final with the intended current value. "
        "A split, failed or missing recognition cannot earn credit. "
        "Counts use attempted offers in each arm. Paired results use only matched clips.",
        "",
    ]
    if not report["reviewed"]:
        lines.extend(["Blind judgments are pending. Strict results use the frozen spelling rules.", ""])
    views = [
        (name, groups[name])
        for name in (
            "catalog",
            "direct",
            "correction",
            "confusable",
            "neutral",
            "quantity",
            "polarity",
            "time",
            "overall",
        )
    ]
    views.extend(
        (f"{voice} catalog", summary["catalog"]) for voice, summary in report["by_voice"].items()
    )
    views.extend((f"{model} overall", summary) for model, summary in report["by_model"].items())
    for field in scores:
        lines.extend(
            [
                "## Strict field matches" if field == "strict" else "## Blind field judgments",
                "",
                "| Group | Without list | With list | Wins | Losses | Ties |",
                "| --- | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for label, block in views:
            a, b = block["disabled"], block["enabled"]
            paired = block["paired"][field]
            lines.append(
                f"| {label} | {a[field]}/{a['n']} | {b[field]}/{b['n']} | "
                f"{paired['wins']} | {paired['losses']} | {paired['ties']} |"
            )
        lines.append("")
    lines.extend(
        [
            "## Transcript and control checks",
            "",
            "| Group | Vocabulary | Word edits / words | Missing | Split | Empty | Failed | Added catalog entity |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for group in ("catalog", "confusable", "neutral", "overall"):
        for arm in ("disabled", "enabled"):
            r = groups[group][arm]
            lines.append(
                f"| {group} | {arm} | {r['word_edits']}/{r['words']} | {r['missing']} | "
                f"{r['split']} | {r['empty']} | {r['failed']} | {r['inserted']} |"
            )
    overall = groups["overall"]
    lines.extend(["", "### Control changes", ""])
    flags = overall["paired"]["control_flags"]
    for flag in flags:
        lines.append(f"- {flag['file']} had a {flag['reason'].replace('_', ' ')}.")
    if not flags:
        lines.append("No additional control failures were flagged among the matched clips.")
    lines.extend(
        [
            "",
            "## Timing in milliseconds",
            "",
            "| Measurement | Vocabulary | Observations | Median | p95 |",
            "| --- | --- | ---: | ---: | ---: |",
        ]
    )
    for key, label in [
        ("ready_ms", "Socket readiness"),
        ("configure_ms", "Vocabulary confirmation"),
        ("endpoint_ms", "Final arrival after speech"),
        ("peak_slip_ms", "Peak send slip"),
    ]:
        for arm in ["enabled"] if key == "configure_ms" else ["disabled", "enabled", "paired"]:
            dist = overall[arm][key]
            cell = "enabled minus disabled" if arm == "paired" else arm
            p50, p95 = (dist[k] if dist[k] is not None else "n/a" for k in ("p50", "p95"))
            lines.append(f"| {label} | {cell} | {dist['n']} | {p50} | {p95} |")
    lines.extend(
        [
            "",
            "Final arrival uses the independently marked end of speech, with replay lead removed. "
            "Only one-final observations contribute to that timing. Negative observations are retained. "
            "Setup includes the primary socket handshake. These times exclude answer generation and playback.",
            "",
        ]
    )
    for arm in ("disabled", "enabled"):
        r = overall[arm]
        lines.append(
            f"- With vocabulary {arm}, {r['early']} endpoints arrived early, {r['slip_over_40']} "
            f"offers exceeded 40 ms send slip and {r['uncertain_close']} closes were uncertain. "
            f"Local reservations totaled ${r['reserved_micros'] / 1_000_000:.4f}."
        )
    lines.extend(
        [
            "",
            "Local reservations can differ from provider charges. The voices are synthetic and some names "
            "repeat across voices. These observations cannot establish a gain on human calls.",
            "",
        ]
    )
    return "\n".join(lines)


def run(root, replay, action, out, grades=None):
    os.umask(0o077)
    plan, refs, terms, ends, offers = load(root, replay)
    sheet = blind(refs, offers)
    if action == "blind":
        if grades is not None:
            raise ValueError("Blind export cannot consume a review")
        save(out, csv_text(sheet))
        return
    judgments = read_grades(grades, sheet) if grades is not None else None
    names = terms | {r["field"].casefold() for r in refs.values() if r["group"] == "confusable"}
    rows = [score_offer(r, refs[r["pcm"]], terms, names, ends[r["pcm"]], judgments) for r in offers]
    report = summarize(rows, plan, judgments is not None)
    report["hashes"] = dict(
        replay=digest(replay),
        marks=digest(root / "private/marks.lock.json"),
        material=digest(root / "private/audio.lock.json"),
        scorer=digest(Path(__file__)),
        grades=digest(grades) if grades is not None else None,
    )
    out.mkdir(mode=0o700)
    save(out / "summary.json", report)
    save(out / "report.md", markdown(report))
    save(out / "offers.csv", csv_text(rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["blind", "score"])
    parser.add_argument("root", type=Path)
    parser.add_argument("replay", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--grades", type=Path)
    run(**vars(parser.parse_args()))
