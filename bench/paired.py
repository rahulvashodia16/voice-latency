"""Randomized blocked caller trials. All offers are written before the first call.

Each offer starts a fresh backend and isolated session. Scoring and human
judgment are offline. One controller runs at a time so the local ledger window
can be compared with the event stream, including setup failures.
"""

import argparse
import asyncio
import fcntl
import json
import os
import random
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from bench import device, seal, study_guard
from bench.trial import Journal, durable, freeze, load_plan, sha
from workers.cloud import LEDGER
from workers.common import HYBRID_STRATEGIES, PREVIEW_ASR

ARMS = ("overlap", "confirmed", "text", "early", "private", "combined", "joined", "worded", "clarify", "guarded", "rescue", "hearing", "phonon",
        "values", "buffered", "local-values", "ask", "verified", *HYBRID_STRATEGIES)


def schedule(arms, labels, seed):
    """Randomized cyclic permutations balance order separately on each worker."""
    if len(set(arms)) != len(arms) or not len(arms) >= 2 or set(arms) - set(ARMS):
        raise ValueError("Use at least two distinct study arms")
    if not labels or len(set(labels)) != len(labels):
        raise ValueError("Use unique matched calls")
    rng = random.Random(seed)
    blocks = []
    for worker in sorted({label.split("-")[0] for label in labels}):
        series = [label for label in labels if label.split("-")[0] == worker]
        rng.shuffle(series)
        for start in range(0, len(series), len(arms)):
            order = rng.sample(list(arms), k=len(arms))
            shifts = rng.sample(range(len(arms)), k=len(arms))
            for label, k in zip(series[start : start + len(arms)], shifts, strict=False):
                blocks.append((label, order[k:] + order[:k]))
    rng.shuffle(blocks)
    return [dict(label=label, arm=arm) for label, block in blocks for arm in block]


def config(args, arm):
    if arm not in ARMS:
        raise ValueError("Unknown policy")
    baseline = arm == "overlap"
    strategy = args.strategy
    if baseline or arm in HYBRID_STRATEGIES:
        strategy = arm
    elif arm in {"phonon", "local-values"}:
        strategy = "local-voice"
    return argparse.Namespace(
        input=args.input,
        out=args.out / f"{args.out.name}-{arm}",
        record=True,
        keep_going=False,
        separate=not args.conversation,
        only=None,
        worker=args.worker,
        resume=args.resume,
        large=False,
        tuned=False,
        adapter=None,
        concise=False,
        cloud=True,
        strategy=strategy,
        pcm=True,
        eagerness=args.eagerness,
        sip=args.sip,
        short_buffer=args.short_buffer,
        isolated_input=getattr(args, "isolated_input", False),
        preview_asr=getattr(args, "preview_asr", None) if strategy in {"assisted", "local-voice"} else None,
        join_previews=arm == "joined",
        worded=arm == "worded",
        clarify_ambiguity=arm in ("clarify", "hearing"),
        resolve_disputes=arm == "hearing",
        guard_last_word=arm == "guarded",
        clarify_missed=arm in {"ask", "verified"},
        verify_missed=arm == "verified",
        recover_speech=arm == "rescue",
        direct_values=arm in {"values", "local-values"},
        complete_voice=arm == "buffered",
        native_end=arm in ("confirmed", "text", "private"),
        text_only=arm in ("confirmed", "text", "early"),
        confirmed_only=arm == "confirmed",
        max_drafts=None if baseline else args.max_drafts,
        seed=args.seed,
        impairment=args.impairment,
    )


def totals():
    if not LEDGER.exists():
        return {}
    with sqlite3.connect(LEDGER.as_uri() + "?mode=ro", uri=True) as db:
        return dict(db.execute("SELECT provider,sum(micros) FROM fees GROUP BY provider"))


def prepare(args):
    if getattr(args, "preview_asr", None) and (
        args.strategy not in {"assisted", "local-voice"}
        or not set(args.arms).difference({"overlap", *HYBRID_STRATEGIES})
    ):
        raise ValueError("--preview-asr requires assisted or local-voice")
    if args.short_buffer and not args.sip or args.impairment and not args.sip:
        raise ValueError("Local telephone options require --sip")
    scenario, _ = device.read_inputs(args.input, 8000 if args.sip else device.RATE)
    if args.conversation and any("notes" in t for t in scenario["turns"]):
        raise ValueError("Per-turn call notes require independent rooms")
    if not args.conversation and any(t.get("interrupt") for t in scenario["turns"]):
        raise ValueError("An interruption requires a conversation")
    if "values" in args.arms and args.strategy not in {"adaptive", "assisted", "local-voice"}:
        raise ValueError("Direct values require a primary adaptive Flux stream")
    if {"ask", "verified"}.intersection(args.arms) and args.strategy not in {"adaptive", "assisted"}:
        raise ValueError("Clarifying missed audio requires adaptive or assisted Flash speech")
    if "buffered" in args.arms and args.strategy not in {"adaptive", "assisted"}:
        raise ValueError("Complete phrase delivery requires adaptive or assisted Flash speech")
    if {"phonon", "local-values"}.intersection(args.arms) and args.strategy != "assisted":
        raise ValueError("Phonon comparison requires the assisted baseline")
    if "hearing" in args.arms and args.strategy not in {"assisted", "adaptive", "local-voice"}:
        raise ValueError("Joint recognition evidence requires adaptive Flux")
    if "rescue" in args.arms and args.strategy not in {"assisted", "adaptive"}:
        raise ValueError("Voice recovery requires adaptive or assisted Flash speech")
    if "worded" in args.arms and args.strategy != "assisted":
        raise ValueError("Private spelling requires the assisted strategy")
    if "joined" in args.arms and args.strategy not in {"assisted", "local-voice"}:
        raise ValueError("Joining previews requires assisted or local-voice")
    configs = {arm: config(args, arm) for arm in args.arms}
    plans = {arm: freeze(c, scenario) for arm, c in configs.items()}
    labels = list(next(iter(plans.values()))["calls"])
    if any(list(d["calls"]) != labels for d in plans.values()):
        raise ValueError("Unmatched callers")
    order = schedule(args.arms, labels, args.seed)
    driver = [
        Path(__file__),
        Path(__file__).with_name("outcomes.py"),
        Path(__file__).with_name("cloud_review.py"),
    ]
    body = dict(seed=args.seed, order=order, plans=plans, driver={p.name: sha(p) for p in driver})
    study_guard.register(args, body)
    if set(args.arms).intersection((*HYBRID_STRATEGIES, "worded")):
        body["binaries"] = study_guard.executables()
    return scenario, configs, body


def write(path, blob):
    with path.open("x") as f:
        durable(f, blob)


def mark(events, **values):
    with events.open("a") as f:
        durable(f, dict(stamp_ns=time.time_ns(), load=os.getloadavg(), **values))


def past(events, journals, schedule, digest):
    """Never delete or repeat an attempted offer, even when interrupted in setup."""
    from bench.outcomes import receipt_windows

    done = set()
    if events.is_file():
        history = [json.loads(line) for line in events.read_text().splitlines()]
        # Check the actual ordered prefix and its matching receipts before spending again.
        # A missing terminal event is a retained miss, never permission to retry.
        receipt_windows(schedule, history, digest)
        done = {(e["arm"], e["label"]) for e in history if e["state"] == "start"}
    for arm, j in journals.items():
        _, log = load_plan(j.path.parent)
        for row in log:
            if (
                row["state"] in {"started", "setup_failed"}
                and (arm, row.get("offered", row["label"])) not in done
            ):
                raise ValueError("Attempt missing from block record")
    return done


@contextmanager
def controller_lock(folder):
    """Serialize paid paired trials sharing the same spend ledger."""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".paired.lock").open("a") as guard:
        try:
            fcntl.flock(guard.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as e:
            raise RuntimeError("Another paired trial is still running") from e
        yield


def unchanged(config, scenario, body, arm, file, digest):
    return (
        sha(file) == digest
        and ("binaries" not in body or study_guard.executables() == body["binaries"])
        and all(sha(Path(__file__).with_name(f)) == d for f, d in body["driver"].items())
        and freeze(config, scenario) == body["plans"][arm]
    )


async def run(args):
    if args.paid:
        with controller_lock(LEDGER.parent):
            await dispatch(args)
    else:
        await dispatch(args)


async def dispatch(args):
    scenario, configs, body = prepare(args)
    if not args.paid:
        print(f"Plan only. {len(body['order'])} metered calls with {len(args.arms)} arms.")
        return
    source = seal.assemble(body["plans"])
    body["source_sha256"] = seal.digest(source)
    if args.match:
        study_guard.matched(body, args.match)
    file = args.out / "schedule.json"
    events = args.out / "blocks.jsonl"
    if args.resume:
        if json.loads(file.read_text()) != body:
            raise ValueError("Mismatched trial, code, input, or randomization")
    else:
        args.out.mkdir(parents=True, exist_ok=False)
        with (args.out / "source.zip").open("xb") as f:
            f.write(source)
        write(file, body)
    seal.verify(args.out, body)
    digest = sha(file)
    journals = {}
    for arm, c in configs.items():
        c.out.mkdir(exist_ok=args.resume)
        journals[arm] = Journal(c, scenario)
    done = past(events, journals, body["order"], digest)

    consecutive = 0
    failures = []
    for index, entry in enumerate(body["order"], 1):
        arm = entry["arm"]
        label = entry["label"]
        if (arm, label) in done:
            continue
        c = configs[arm]
        j = journals[arm]
        if not unchanged(c, scenario, body, arm, file, digest):
            j.mark("inputs_changed")
            raise RuntimeError("Plan changed")
        worker, _, suffix = label.partition("-")
        selected = argparse.Namespace(**vars(c))
        selected.only = int(suffix) if suffix else None
        selected.worker = [worker]
        selected.resume = False
        key = dict(index=index, label=label, arm=arm, schedule=digest)
        print(index, len(body["order"]), arm, label, flush=True)
        before = totals()
        started = time.monotonic()
        mark(events, state="start", **key)
        state = "failed"
        try:
            route = device.sip_call if c.sip else device.browser_call
            await device._run(selected, 8000 if c.sip else device.RATE, route, j)
            state = "recorded"
            consecutive = 0
        except BaseException as exc:
            if not j.label:
                j.mark("setup_failed", offered=label, kind=type(exc).__name__)
            j.failed(exc)
            consecutive += 1
            failures.append((arm, label))
            if (
                not isinstance(exc, Exception)
                or consecutive >= 2
                or any(
                    word in str(exc).lower()
                    for word in ("credit", "quota", "spending limit", "auth", "provider configuration")
                )
            ):
                raise
        finally:
            after = totals()
            mark(
                events,
                state=state,
                elapsed=round(time.monotonic() - started, 3),
                ledger_delta={p: value - before.get(p, 0) for p, value in after.items()},
                **key,
            )
            if not unchanged(c, scenario, body, arm, file, digest):
                j.mark("inputs_changed")
                raise RuntimeError("Inputs or worker changed")
    seal.verify(args.out, body)
    for j in journals.values():
        j.mark("finished")
    if failures:
        print("Failed admissions retained", failures)


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("input", type=Path)
    cli.add_argument("out", type=Path)
    cli.add_argument("--arms", choices=ARMS, nargs="+", required=True)
    cli.add_argument(
        "--worker", choices=["livekit", "pipecat"], nargs="+", default=["livekit", "pipecat"]
    )
    cli.add_argument("--preview-asr", choices=PREVIEW_ASR, help="Fixed local recognizer for the experimental family")
    cli.add_argument("--isolated-input", action="store_true", help="Disable LiveKit echo warmup in every arm")
    cli.add_argument("--strategy", choices=["adaptive", "assisted", "local-voice"], default="assisted")
    cli.add_argument("--eagerness", choices=["low", "medium", "high"], default="high")
    cli.add_argument("--max-drafts", type=int, choices=range(1, 9))
    cli.add_argument("--seed", type=int, default=64102)
    cli.add_argument("--independent", choices=["primary", "secondary"])
    cli.add_argument("--bounds", type=Path)
    cli.add_argument("--references", type=Path)
    cli.add_argument(
        "--match", type=Path, help="Verify builds and settings against a previous primary trial"
    )
    cli.add_argument("--impairment", choices=["clear", "fixed", "jitter", "burst"])
    for flag in ("conversation", "sip", "short-buffer", "resume", "paid"):
        cli.add_argument("--" + flag, action="store_true")
    return cli


if __name__ == "__main__":
    asyncio.run(run(parser().parse_args()))
