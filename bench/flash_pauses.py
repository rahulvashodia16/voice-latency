"""Isolated Flash readback. Only the explicit run --paid action may open a socket.

The score is faithful pronunciation of fixed synthetic development sentences.
No worker uses this fixture list, scorer or trial punctuation transform.
"""

import argparse
import asyncio
import csv
import hashlib
import io
import json
import math
import os
import random
import re
import statistics
import zipfile
from contextlib import AsyncExitStack, closing
from pathlib import Path

import aiohttp
import soundfile as sf
from scipy.signal import resample_poly

from bench.flash_mode import measure
from bench.trial import durable, sha
from control.admission import RecordedMeter
from control.budget import CLOUD_LIMITS
from workers.cloud import LEDGER
from workers.voice_output import Flash

SEED = 389217
WARM = "The library has three floors."
QUESTIONS = (
    "Which booth are you in—Oak or Pine?",
    "Which coordinator called—Clara or Spencer?",
    "Which port did you leave from—Dover or Calais?",
    "Which fabric should I order—linen or cotton?",
    "What shade did you choose—amber or teal?",
    "Which trail did you walk—Raven Ridge or Fern Brook?",
    "Which day suits you—Thursday or Saturday?",
    "Who sent the parcel—Noah or Grace?",
    "Where is the leak—upstairs or downstairs?",
    "Which size would you prefer—medium or large?",
    "Which tournament did you enter—singles or doubles?",
    "What should I label the folder—minutes or invoices?",
)
CONTROLS = (
    "Elliot edits the local news.",
    "Tie on the tail before the flying line.",
    "I don’t know whether Willow Works has a sewing machine.",
    "Frances files the ferry forms.",
    "Call Morgan after the first rehearsal.",
    "Tessa needs twelve metres of blue thread.",
    "The narrow shelf takes ten kilograms.",
    "Rinse the filter before replacing the lid.",
    "Graham poured fifteen millilitres into the bowl.",
    "The permit expires at six in the evening.",
    "Jordan borrowed four pairs of skates.",
    "Leave the orange crate beside the silver gate.",
)
TARGETS = (WARM, *QUESTIONS, *CONTROLS)
LANGUAGES = ("unspecified", "en")
ERRORS = ("insertion", "omission", "substitution", "unclear")
JUDGE = ("listened", *ERRORS, "note")
HEADERS = ("uid", "clip_sha256", "question", "heard", *JUDGE)
METHOD = (
    "bench/flash_pauses.py",
    "results/engineering/development/flash-pauses/PROTOCOL.md",
    "bench/flash_mode.py",
    "bench/hear.py",
    "bench/trial.py",
    "bench/paired.py",
    "workers/common.py",
    "workers/cloud.py",
    "workers/voice_output.py",
    "workers/voice_streams.py",
    "control/admission.py",
    "control/budget.py",
)


def comma(text):
    """Change just an internal unspaced em dash between English letters."""
    return re.sub(r"(?<=[A-Za-z])—(?=[A-Za-z])", ", ", text)


def schedule():
    rng = random.Random(SEED)
    ids = list(range(1, len(TARGETS)))
    rng.shuffle(ids)
    block = []
    for i in ids:
        forms = ["original", "comma"] if i <= len(QUESTIONS) else ["original"]
        treatments = [(i, lang, form) for lang in LANGUAGES for form in forms]
        rng.shuffle(treatments)
        block.extend(treatments)
    offers = []
    for b, step in ((1, 1), (2, -1)):
        warmups = [(0, lang, "original") for lang in LANGUAGES[::step]]
        for i, lang, form in warmups + block[::step]:
            text = TARGETS[i] if form == "original" else comma(TARGETS[i])
            offers.append(
                dict(
                    seq=len(offers) + 1,
                    block=b,
                    item=i,
                    language=lang,
                    form=form,
                    warmup=i == 0,
                    text=text,
                    units=len(text) + 2,
                )
            )
    return offers


def digest(data):
    return hashlib.sha256(data).hexdigest()


def source(name):
    return (Path(__file__).resolve().parents[1] if name in METHOD[:2] else Path.cwd()) / name


def plan():
    offers = schedule()
    units = sum(o["units"] for o in offers)
    return dict(
        seed=SEED,
        offers=offers,
        units=units,
        planned_micros=units * 180,
        model=Flash.model,
        voice=Flash.voice,
        normalization="on",
        auto_mode="false",
        rate=24000,
        sources={f: sha(source(f)) for f in METHOD},
    )


def data(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


class Trace:
    """Count only this run's submissions and completed lanes. No provider bodies."""

    def __init__(self):
        self.sent = self.ended = 0

    def log(self, name, **fields):
        if name == "provider_sent":
            self.sent += 1
        if name == "permit_end" and fields["certain"]:
            self.ended += 1


def reserved(meter):
    return meter.ledger().get("elevenlabs", {}).get("reserved", 0)


def filename(row):
    return f"take-{row['seq']:03d}.flac"


async def collect(folder, spec, meter, trace):
    initial = meter.total().get("elevenlabs", 0)
    if initial + spec["planned_micros"] >= 10000 * CLOUD_LIMITS["elevenlabs"]:
        raise RuntimeError("Insufficient credit for the schedule")
    with (folder / "offers.jsonl").open("x") as journal:
        for b in (1, 2):
            async with AsyncExitStack() as stack:
                client = await stack.enter_async_context(aiohttp.ClientSession())
                voices = {}
                for row in (o for o in spec["offers"] if o["block"] == b):
                    seq, lang = row["seq"], row["language"]
                    durable(journal, dict(seq=seq, state="begin"))
                    start = reserved(meter)
                    try:
                        if row["warmup"]:
                            v = Flash(client, trace, meter)
                            v.channel.admission = meter.admission
                            if lang == "en":
                                v.channel.params["language_code"] = "en"
                            stack.push_async_callback(v.close)
                            voices[lang] = v
                        v = voices[lang]
                        old = v.channel.ws
                        if not row["warmup"] and (old is None or old.closed):
                            raise RuntimeError("Socket closed between measurements")
                        info = await measure(v, row["text"], folder / filename(row))
                        reused = old is not None and old is v.channel.ws
                        fee = reserved(meter) - start
                        if (
                            fee != row["units"] * 180
                            or trace.sent != seq
                            or trace.ended != seq
                            or reused == row["warmup"]
                        ):
                            raise RuntimeError("Unexpected send, reservation or socket")
                    except Exception as exc:
                        durable(
                            journal,
                            dict(
                                seq=seq,
                                state="failed",
                                error=type(exc).__name__,
                                micros=reserved(meter) - start,
                            ),
                        )
                        print("Stopped at", seq, type(exc).__name__, flush=True)
                        return False
                    durable(journal, dict(seq=seq, state="recorded", micros=fee, reused=reused, **info))
                    print(seq, "of", len(spec["offers"]), info["ready_ms"], flush=True)
    if reserved(meter) != spec["planned_micros"] or meter.total().get(
        "elevenlabs", 0
    ) - initial != reserved(meter):
        raise RuntimeError("Ledger window mismatch")
    return True


async def run(folder, spec):
    from bench.paired import controller_lock

    with controller_lock(LEDGER.parent):
        trace = Trace()
        with closing(RecordedMeter(LEDGER, trace)) as meter:
            complete = await collect(folder, spec, meter, trace)
            receipt = dict(
                complete=complete,
                reserved=reserved(meter),
                plan_sha256=sha(folder / "plan.json"),
                journal_sha256=sha(folder / "offers.jsonl"),
            )
            with (folder / "receipt.json").open("xb") as f:
                f.write(data(receipt))
            print("Reserved micros", receipt["reserved"])
            if not complete:
                raise RuntimeError("Unfinished schedule, retain all failures. No retry.")


def checked(folder, spec):
    """Verify all dispositions, costs, and the exact original 24 kHz recording for each success."""
    receipt = json.loads((folder / "receipt.json").read_text())
    journal = folder / "offers.jsonl"
    if receipt["plan_sha256"] != sha(folder / "plan.json") or receipt["journal_sha256"] != sha(journal):
        raise ValueError("Receipt mismatch")
    events = iter(map(json.loads, journal.read_text().splitlines()))
    failed = False
    rows = []
    for o in spec["offers"]:
        if failed:
            rows.append(dict(o, state="unsent", micros=0))
            continue
        if next(events, None) != dict(seq=o["seq"], state="begin"):
            raise ValueError("Missing or out of order start")
        end = next(events, {})
        if (
            end.get("seq") != o["seq"]
            or end.get("state") not in ("recorded", "failed")
            or end.get("micros") not in (0, o["units"] * 180)
            or set(o).intersection(end) != {"seq"}
        ):
            raise ValueError("Invalid terminal event")
        failed = end["state"] == "failed"
        if not failed:
            p = folder / filename(o)
            if (
                end["recording"] != p.name
                or p.is_symlink()
                or sha(p) != end["sha256"]
                or end["reused"] is not (not o["warmup"])
                or not end["micros"]
                or not 0 <= end["first_ms"] <= end["ready_ms"] <= end["done_ms"] < math.inf
            ):
                raise ValueError("Changed recording, timing or cost")
        rows.append({**o, **end})
    if (
        next(events, None) is not None
        or receipt["complete"] is not (not failed)
        or sum(r["micros"] for r in rows) != receipt["reserved"]
    ):
        raise ValueError("Extra events or invalid receipt")
    return rows


def save(path, rows, columns=None):
    with path.open("x", newline="") as f:
        w = csv.DictWriter(f, columns or list(dict.fromkeys(k for r in rows for k in r)))
        w.writeheader()
        w.writerows(rows)


def packet(folder, rows, dest, *, verify):
    """Rebuild the blinded packet byte for byte when scoring."""
    if not verify:
        dest.mkdir(exist_ok=False, parents=True)
    panel = []
    basis = sha(folder / "receipt.json")
    for row in rows:
        if row["warmup"] or row["state"] != "recorded":
            continue
        uid = digest(f"flash-hear-v1|{basis}|{row['seq']}".encode())[:24]
        x, sr = sf.read(folder / filename(row))
        if sr != 24000 or x.ndim != 1 or not len(x) or round(len(x) / 24, 3) != row["duration_ms"]:
            raise ValueError("Expected original mono 24 kHz stream")
        buf = io.BytesIO()
        sf.write(buf, resample_poly(x, 2, 1), 48000, format="FLAC", subtype="PCM_16")
        contents = buf.getvalue()
        path = dest / (uid + ".flac")
        if verify:
            if path.is_symlink() or sha(path) != digest(contents):
                raise ValueError("Review audio changed")
        else:
            with path.open("xb") as f:
                f.write(contents)
        row["uid"] = uid
        panel.append(
            dict(
                uid=uid,
                clip_sha256=digest(contents),
                question=comma(TARGETS[row["item"]]),
                heard="",
                **dict.fromkeys(JUDGE, ""),
            )
        )
    result = sorted(panel, key=lambda x: x["uid"])
    if {p.stem for p in dest.glob("*.flac")} != {r["uid"] for r in result} or len(
        {r["uid"] for r in result}
    ) != len(result):
        raise ValueError("Unexpected listening inventory")
    if not verify:
        save(dest / "review.csv", result, HEADERS)
        print(len(result), "clips")
    return result


def grade(folder, rows, dest):
    panel = packet(folder, rows, dest, verify=True)
    grades = {}
    for name in ("review.csv", "graded.csv"):
        with (dest / name).open(newline="") as f:
            reader = csv.DictReader(f)
            if tuple(reader.fieldnames) != HEADERS:
                raise ValueError("Wrong reader columns")
            for original, r in zip(panel, reader, strict=True):
                if name == "review.csv":
                    if r != original:
                        raise ValueError("Review changed")
                    continue
                if (
                    set(r) != set(HEADERS)
                    or any(r[k] != original[k] for k in r if k not in JUDGE)
                    or r["listened"] != "yes"
                    or not (r["note"] or "").strip()
                    or any(r[k] not in {"yes", "no"} for k in ERRORS)
                ):
                    raise ValueError("Missing review or changed evidence")
                grades[r["uid"]] = {k: r[k] for k in JUDGE}
    for r in rows:
        if not r["warmup"]:
            answers = grades.get(r.get("uid"))
            r.update(answers or {}, accepted=bool(answers) and all(answers[k] == "no" for k in ERRORS))


def groups(rows):
    for block in (0, 1, 2):
        for label, dash in (("choice", True), ("control", False)):
            group = [
                r
                for r in rows
                if not r["warmup"]
                and (not block or r["block"] == block)
                and (r["item"] <= len(QUESTIONS)) == dash
            ]
            yield dict(block=block or "all", group=label), group


def summarize(rows):
    for key, group in groups(rows):
        for lang, form in sorted({(r["language"], r["form"]) for r in group}):
            cases = [r for r in group if r["language"] == lang and r["form"] == form]
            times = sorted(r["ready_ms"] for r in cases if r["state"] == "recorded")
            yield dict(
                **key,
                language=lang,
                form=form,
                scheduled=len(cases),
                recorded=len(times),
                accepted=sum(r["accepted"] for r in cases),
                **{k: sum(r.get(k) == "yes" for r in cases) for k in ERRORS},
                ready_median_ms=round(statistics.median(times), 3) if times else None,
                ready_p95_ms=times[math.ceil(0.95 * len(times)) - 1] if times else None,
                micros=sum(r["micros"] for r in cases),
            )


def contrasts(rows):
    for key, group in groups(rows):
        for change, hold, old, new in (
            ("language", "form", "unspecified", "en"),
            ("form", "language", "original", "comma"),
        ):
            if change == "form" and key["group"] == "control":
                continue
            for value in sorted({r[hold] for r in group}):
                pairs = {}
                for r in group:
                    if r[hold] == value:
                        pairs.setdefault((r["block"], r["item"]), {})[r[change]] = r["accepted"]
                delta = [int(p[new]) - int(p[old]) for p in pairs.values()]
                yield dict(
                    **key,
                    change=change,
                    from_arm=old,
                    to_arm=new,
                    fixed=value,
                    pairs=len(delta),
                    gained=delta.count(1),
                    lost=delta.count(-1),
                    ties=delta.count(0),
                )


def main(folder, action, *, paid=False, panel=None, dest=None):
    if (
        paid != (action == "run")
        or (panel is not None) != (action in {"export", "score"})
        or (dest is not None) != (action == "score")
    ):
        raise ValueError("Use --paid for run only, --panel for export and score, --dest for score")
    spec = plan()
    if action == "plan":
        folder.mkdir(exist_ok=False, parents=True)
        (folder / "plan.json").write_bytes(data(spec))
        print(
            len(spec["offers"]),
            "including warmups",
            spec["units"],
            "units",
            spec["planned_micros"],
            "micros",
            sha(folder / "plan.json"),
        )
        return
    if data(spec) != (folder / "plan.json").read_bytes():
        raise ValueError("Plan or sources changed")
    if action == "run":
        if set(folder.iterdir()) != {folder / "plan.json"}:
            raise FileExistsError("Refuse to repeat a trial")
        asyncio.run(run(folder, spec))
        return
    rows = checked(folder, spec)
    if action == "export":
        packet(folder, rows, panel, verify=False)
        return
    grade(folder, rows, panel)
    dest.mkdir(exist_ok=False, parents=True)
    save(dest / "offers.csv", rows)
    save(dest / "summary.csv", list(summarize(rows)))
    save(dest / "changes.csv", list(contrasts(rows)))
    with zipfile.ZipFile(dest / "method.zip", "x", compression=zipfile.ZIP_DEFLATED) as z:
        for f in METHOD:
            z.writestr(f, source(f).read_bytes())
        for p in ("plan.json", "offers.jsonl", "receipt.json"):
            z.writestr(p, (folder / p).read_bytes())
    (dest / "hashes.json").write_bytes(
        data({p.name: sha(p) for p in [*dest.iterdir(), panel / "review.csv", panel / "graded.csv"]})
    )


if __name__ == "__main__":
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("action", choices=("plan", "run", "export", "score"))
    p.add_argument("--paid", action="store_true")
    p.add_argument("--panel", type=Path)
    p.add_argument("--dest", type=Path)
    main(**vars(p.parse_args()))
