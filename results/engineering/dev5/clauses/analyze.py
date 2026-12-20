"""Offline dev5 clause timing sensitivity. Run from voice-latency/ with nice -n 18 python3 -B."""

import csv
import hashlib
import json
import math
import re
from pathlib import Path
from statistics import median

OUT = Path(__file__).resolve().parent
DEV = Path("results/engineering/dev5")
inputs = {}
MARK = re.compile(r"[,;:—–]")


def read(path):
    raw = path.read_bytes()
    inputs[str(path)] = hashlib.sha256(raw).hexdigest()
    return raw.decode()


def dump(name, rows):
    with (OUT / name).open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows([{k: round(v, 3) if type(v) is float else v for k, v in r.items()} for r in rows])


def q95(xs):
    return sorted(xs)[math.ceil(0.95 * len(xs)) - 1]


def ident(text):  # workers.turn_policy.identity
    return " ".join(text.split()).replace("’", "'").rstrip("?!.")


def one(items):
    items = list(items)
    assert len(items) == 1, len(items)
    return items[0]


def close(a, b):
    assert abs(float(a) - float(b)) < 0.002, (a, b)


def observe(j, ref, trial):
    n = j["index"] - 1
    t = trial["turns"][n]
    assert trial["worker"] == j["worker"] and t["aligned"] == j["aligned"] and t["ms"] == j["ms"]
    stop = trial["turns"][n + 1]["ns"] if n + 1 < len(trial["turns"]) else math.inf
    events = [e for e in trial["events"] if t["ns"] <= e["ns"] < stop]
    origin = t["ns"] + round(t["end_ms"] * 1e6)

    def pos(e):
        return (e["ns"] - origin) / 1e6

    def group(kind):
        return [e for e in events if e["event"] == kind]

    rel = group("release")[0]
    phrase = rel["text"]
    final = ident(one(e["text"] for e in group("final") if e.get("text")))
    assert final == ident(rel["request"]) == ident(j["request"])

    def exact(kind):
        return [e for e in group(kind) if ident(e["text"]) == final]

    req, token = one(exact("draft_request")), one(exact("draft_token"))
    sel = [e for e in exact("selection") if e["ns"] <= rel["ns"]][-1]
    permit = one(e for e in exact("permission") if sel["ns"] <= e["ns"] <= rel["ns"])
    result = one(
        e for e in group("draft_result") if ident(e["prompt"]) == final and e["text"].startswith(phrase)
    )

    def rendered(kind):
        return [e for e in group(kind) if e["text"] == phrase]

    openings = rendered("opening")
    # No generation ID on opening. Nonunique strings belong in sensitivity only.
    opening = one(e for e in openings if token["ns"] <= e["ns"] <= min(result["ns"], rel["ns"]))
    send, pcm = one(rendered("synthesis_input")), one(rendered("prepared_pcm"))
    commit = [e for e in group("confirmed") if e["ns"] <= rel["ns"]][-1]
    x, tt, y, p, o, s, v, c, released = map(
        pos, (req, token, sel, permit, opening, send, pcm, commit, rel)
    )
    g = j["ms"]
    residual = g - max(v, released)
    assert x <= tt <= o <= released and y <= p <= c <= released and s <= v
    for k, a in dict(
        first_token=tt,
        request=x,
        selection=y,
        permission=p,
        voice=v,
        voice_wait=v - s,
        commit=c,
        release=released,
        return_residual=residual,
        caller_ms=g,
    ).items():
        close(a, ref[k])
    assert bool(ref["opening"]) == (len(openings) == 1)
    if ref["opening"]:
        close(o, ref["opening"])
    private = not trial["variant"]["experiment"]["text_only"]
    if not private:
        assert s >= p
    span = o - tt
    # Change only moment of text availability, keeping voice service, admission
    # overhead, post-gate handoff and residual constant. Be generous on private
    # arms: assume full speculative eligibility from the first text delta.
    d = max(0, o - (tt if private else max(tt, p))) if s >= o else 0
    gain = min(d, max(0, v - max(o, p)))
    # Separate optimistic stress test: also erase all post-readiness handoff
    # and excess listening holds. No proposal to bypass those in live calls.
    instant = max(o, p, v - d) + residual
    # Stress test only: permit token dispatch with zero admission/dispatch lag.
    no_lag = max(o, p, min(v, (tt if private else max(tt, p)) + (v - s))) + residual
    # Positive budget only where the unchanged opening and permission can
    # support a result. The target is strict, so service must be below budget.
    zero_service_gap = g - min(d + v - s, max(0, v - max(o, p)))
    service_budget = (v - s) + d - (g - 500) if zero_service_gap < 500 else None
    free_budget = (
        500 - residual - (tt if private else max(tt, p)) if max(o, p) + residual < 500 else None
    )
    assert gain >= 0 and gain <= span + 0.001
    return dict(
        uid=j["uid"],
        arm=j["arm"],
        worker=j["worker"],
        index=j["index"],
        accepted=j["correct"],
        unique_opening=len(openings) == 1,
        matching_openings=len(openings),
        mark=bool(MARK.search(phrase)),
        held=bool(group("conditional_hold")),
        private_allowed=private,
        reused_earlier_render=s < o,
        nominal_request=x,
        token=tt,
        selection=y,
        permission=p,
        opening=o,
        submit=s,
        pcm=v,
        confirmation=c,
        release=released,
        residual=residual,
        received=g,
        token_wait=tt - x,
        token_to_opening=span,
        voice_wait=v - s,
        excess=g - 500,
        naive_gap=g - span,
        dispatch_gain=d,
        exposed_gain=gain,
        screen_gap=g - gain,
        instant_handoff_gap=instant,
        no_dispatch_or_handoff_lag_gap=no_lag,
        zero_service_gap=zero_service_gap,
        service_budget=service_budget,
        free_budget=free_budget,
        opening_words=len(phrase.split()),
        draft_requests=len(group("draft_request")),
        first_mark_words=len(MARK.split(phrase, maxsplit=1)[0].split()) if MARK.search(phrase) else "",
    )


def summarize(name, rr):
    def vals(k):
        return [r[k] for r in rr]

    def crossed(k):
        return sum(0 <= r[k] < 500 for r in rr)

    keys = "nominal_request token_wait token opening selection permission submit voice_wait pcm confirmation release residual received excess token_to_opening exposed_gain".split()
    return dict(
        group=name,
        n=len(rr),
        **{k + "_median": median(vals(k)) for k in keys},
        span_p95=q95(vals("token_to_opening")),
        span_max=max(vals("token_to_opening")),
        span_lt1=sum(x < 1 for x in vals("token_to_opening")),
        span_lt10=sum(x < 10 for x in vals("token_to_opening")),
        span_ge100=sum(x >= 100 for x in vals("token_to_opening")),
        exposed_p95=q95(vals("exposed_gain")),
        exposed_zero=sum(x == 0 for x in vals("exposed_gain")),
        negative_residual=sum(x < 0 for x in vals("residual")),
        naive_cross=crossed("naive_gap"),
        screen_cross=crossed("screen_gap"),
        best_screen_gap=min(vals("screen_gap")),
        screen_within_10=sum(abs(x - 500) < 10 for x in vals("screen_gap")),
        instant_cross=crossed("instant_handoff_gap"),
        no_lag_cross=crossed("no_dispatch_or_handoff_lag_gap"),
        zero_service_cross=crossed("zero_service_gap"),
        zero_service_and_free_cross=sum(x is not None and x > 0 for x in vals("free_budget")),
        marked=sum(vals("mark")),
        holds=sum(vals("held")),
        reuse=sum(vals("reused_earlier_render")),
    )


def dev():
    refs = {r["uid"]: r for r in csv.DictReader(read(DEV / "diagnostics/outcomes.csv").splitlines())}
    graded = json.loads(read(DEV / "turns.json"))
    assert len(refs) == len(graded) == 100 and {g["uid"] for g in graded} == set(refs)
    trials, rows = {}, []
    for j in graded:
        if not j["aligned"] or j["ms"] is None or j["ms"] < 500:
            continue
        r = refs[j["uid"]]
        assert (r["outcome"] == "useful_late") == j["correct"]
        assert j["run"] == "dev5-" + j["arm"] and j["worker"] in {"livekit", "pipecat"}
        fn = Path("runs/dev5") / j["run"] / (j["worker"] + ".json")
        if fn not in trials:
            trials[fn] = json.loads(read(fn))
        rows.append(observe(j, r, trials[fn]))
    dump("late.csv", rows)
    summary = []
    for name, base in [("all", rows), ("accepted", [r for r in rows if r["accepted"]])]:
        for label, rr in [
            ("unique", [r for r in base if r["unique_opening"]]),
            ("inclusive", base),
            ("repeated", [r for r in base if not r["unique_opening"]]),
            ("marked", [r for r in base if r["mark"]]),
            ("positive_residual", [r for r in base if r["residual"] >= 0]),
            ("private_allowed", [r for r in base if r["private_allowed"]]),
        ]:
            summary.append(summarize(name + "_" + label, rr))
        for arm in sorted(set(r["arm"] for r in base)):
            summary.append(summarize(name + "_" + arm, [r for r in base if r["arm"] == arm]))
    dump("summary.csv", summary)
    pressure = []
    for fn, trial in trials.items():
        es = trial["events"]

        def allof(kind, es=es):
            return [e for e in es if e["event"] == kind]

        permits = [e for e in allof("permit_begin") if e["provider"] == "elevenlabs"]
        pressure.append(
            dict(
                arm=fn.parent.name,
                worker=trial["worker"],
                draft_requests=len(allof("draft_request")),
                openings=len(allof("opening")),
                selections=len(allof("selection")),
                rendered=len(allof("synthesis_input")),
                permissions=len(allof("permission")),
                releases=len(allof("release")),
                optional_voice=sum(e["optional"] for e in permits),
                active_at_voice_permit_max=max(e["active"] for e in permits),
            )
        )
    dump("pressure.csv", pressure)


def stages():
    plan = {r["uid"]: r for r in json.loads(read(Path("runs/text-delivery-01/plan.json")))["offers"]}
    text = []
    for line in read(Path("runs/text-delivery-01/offers.jsonl")).splitlines():
        r = json.loads(line)
        if r["state"] != "completed" or r["warmup"]:
            continue
        a = r["answer"]
        assert a["first_ms"] <= a["sentence_ms"] <= a["complete_ms"]
        text.append(
            dict(
                uid=r["uid"],
                arm=plan[r["uid"]]["arm"],
                first=a["first_ms"],
                opening=a["sentence_ms"],
                span=a["sentence_ms"] - a["first_ms"],
                fallback_possible=a["sentence_ms"] == a["complete_ms"],
            )
        )
    assert len(text) == len(set(r["uid"] for r in text)) == 108
    dump("text_rows.csv", text)
    summaries = []
    for arm in ("all", "socket", "fork", "http"):
        rr = [r for r in text if arm == "all" or r["arm"] == arm]
        spans = [r["span"] for r in rr]
        summaries.append(
            dict(
                arm=arm,
                n=len(rr),
                token_median=median(r["first"] for r in rr),
                sentence_median=median(r["opening"] for r in rr),
                span_median=median(spans),
                span_p95=q95(spans),
                span_max=max(spans),
                span_lt1=sum(x < 1 for x in spans),
                span_lt10=sum(x < 10 for x in spans),
                span_ge100=sum(x >= 100 for x in spans),
                possible_fallback=sum(r["fallback_possible"] for r in rr),
            )
        )
    dump("text_summary.csv", summaries)
    flash = [
        r
        for line in read(Path("runs/flash-delivery-01/offers.jsonl")).splitlines()
        if (r := json.loads(line))["state"] == "recorded" and not r["warmup"]
    ]
    pairs = {(r["block"], r["index"], r["arm"]): r for r in flash}
    assert len(pairs) == len(flash) == 48
    summaries = []
    for arm in ("socket", "http"):
        rr = [r for r in flash if r["arm"] == arm]
        delays = [r["ready_ms"] for r in rr]
        diffs = []
        for r in rr:
            other = pairs[(r["block"], r["index"], "socket")]
            assert other["text"] == r["text"] and r["reused"]
            diffs.append(other["ready_ms"] - r["ready_ms"])
        summaries.append(
            dict(
                arm=arm,
                n=len(rr),
                ready_min=min(delays),
                ready_median=median(delays),
                ready_p95=q95(delays),
                paired_improvement_median=median(diffs),
                faster_than_socket=sum(d > 0 for d in diffs),
            )
        )
    dump("speech_summary.csv", summaries)


if __name__ == "__main__":
    dev()
    stages()
    (OUT / "inputs.json").write_text(json.dumps(inputs, sort_keys=True, indent=2) + "\n")
