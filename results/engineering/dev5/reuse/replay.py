"""Offline development-only screen. Run from project root with nice -n18 python3 -B.
Only worker JSON events and nominal input end stamps are read. No recordings,
answer keys, grades, network, model calls, or held-out cases. Reports are counts.
"""

import csv
import json
import runpy
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
policy = runpy.run_path("workers/turn_policy.py")
answers = runpy.run_path("workers/answer.py")
identity, completion = policy["identity"], policy["completion"]
boundary, risk = answers["boundary"], answers["reversal_risk"]


def load():
    index = Path("results/engineering/development/pacing/index.json")
    runs = [
        Path("runs/dev5") / ("dev5-" + arm)
        for arm in ("combined", "confirmed", "early", "private", "text")
    ]
    runs.extend(Path("runs") / name for case in json.loads(index.read_bytes()) for name in case["runs"])
    for root in runs:
        for app in ("livekit", "pipecat"):
            f = root / (app + ".json")
            if f.is_file():
                yield f, json.loads(f.read_bytes())


def turnevents(d):
    for i, t in enumerate(d["turns"]):
        end = d["turns"][i + 1]["ns"] if i + 1 < len(d["turns"]) else 10**21
        yield i + 1, t, [e for e in d["events"] if t["ns"] <= e["ns"] < end]


def by(es, kind):
    return [e for e in es if e["event"] == kind]


def group(p, d):
    if p.parent.name.startswith("dev5-"):
        return p.parent.name[5:]
    return "older_local" if d["variant"]["strategy"] == "local-voice" else "older_cloud"


def split_events(es):
    epochs = [[]]
    for e in es:
        if e["event"] in {
            "speech_start",
            "continuation",
            "control_stop",
            "control_interrupt",
            "endpoint_abandoned",
        }:
            epochs.append([])
        epochs[-1].append(e)
    return epochs


def cost(text):
    return (len(text) + 2) * 180  # worker Flash reservation in USD millionths


def bill(epochs, summary, cloud):
    # Preselection is defined by observed dispatch, not reconstructed task start.
    # A release can precede dispatch, so compare exact phrases as epoch multisets.
    for es in epochs:
        releases = Counter(e["text"] for e in by(es, "release"))
        ready = Counter(e["text"] for e in by(es, "prepared_pcm"))
        selected = False
        markers = [e["optional"] for e in by(es, "provider_sent") if e.get("provider") == "elevenlabs"]
        if markers:
            assert len(markers) == len(by(es, "synthesis_input"))
            summary["private_confirmed_sends"] += sum(markers)
        for e in es:
            if e["event"] == "selection":
                selected = True
            if e["event"] != "synthesis_input":
                continue
            txt = e["text"]
            assert cloud == e["model"].startswith("eleven_")
            for prefix in ["all", "private"] if not selected else ["all"]:
                summary[prefix + "_tts"] += 1
                summary[prefix + "_micros"] += cost(txt) * cloud
                if not releases[txt]:
                    summary[prefix + "_unreleased"] += 1
                    summary[prefix + "_unreleased_micros"] += cost(txt) * cloud
                    summary[prefix + "_unreleased_ready"] += int(ready[txt] > 0)
            releases[txt] = max(0, releases[txt] - 1)
            ready[txt] = max(0, ready[txt] - 1)


def choose(epochs, mode):
    """Forward-only replay. One private slot per offer, shared across continuations.
    Trace dispatch is used as an admission signal only in 'observed' and '+' modes.
    Candidate counts ignore lane pressure and future feedback. 'first' and 'repeat'
    deliberately relax the planner's spending filter, never authorize any speech.
    """
    for number, es in enumerate(epochs):
        seen, direct, primary = Counter(), defaultdict(set), False
        current, answered = "", {}
        first_token, last_open = {}, {}
        for e in es:
            kind, txt = e["event"], e.get("text", "")
            if kind == "selection":
                break
            if kind == "resumed":
                seen.clear()
                direct.clear()
                primary = False
                current, answered = "", {}
                first_token.clear()
                last_open.clear()
            if kind in {"raw_interim", "proposal"}:
                current = identity(txt)
                primary = completion(txt) == "direct" and (
                    kind == "proposal" or (e.get("confidence") or 0) >= 0.08
                )
            if kind == "synthesis_input" and (mode == "observed" or mode.startswith("+")):
                return number, txt, e["ns"]
            if kind == "draft_token":
                first_token[identity(txt)] = e["ns"]
            if kind == "opening" and boundary(txt):
                seen[txt] += 1
                last_open[txt] = e["ns"]
                if mode == "first" or (mode.lstrip("+") == "repeat" and seen[txt] >= 2):
                    return number, txt, e["ns"]
            if kind == "draft_result" and completion(e["prompt"]) == "direct":
                # Require an intact logged phrase and a completed result starting
                # with those identical characters. No inference from word overlap.
                proposed = identity(e["prompt"])
                choices = [
                    o
                    for o in seen
                    if txt.strip().startswith(o)
                    and last_open[o] >= first_token.get(proposed, e["ns"] + 1)
                ]
                if len(choices) == 1:
                    direct[choices[0]].add(proposed)
                    answered[proposed] = choices[0]
            # A one-word extension triggers private work only. It never satisfies
            # prompt equality, admits a generation, or unlocks playback.
            if mode.lstrip("+") == "extension" and primary and len(current.split()) >= 5:
                stem = current.rsplit(" ", 1)[0]
                if stem in answered and not risk(answered[stem]):
                    return number, answered[stem], e["ns"]
            if mode.lstrip("+") == "consensus" and primary:
                for phrase, prompts in direct.items():
                    if len(prompts) >= 2 and seen[phrase] >= 2 and not risk(phrase):
                        return number, phrase, e["ns"]


def details(es, origin):
    if not (
        len(by(es, "final")) == len(by(es, "confirmed")) == len(by(es, "selection")) == 1
        and by(es, "release")
    ):
        return None
    selected, final, release = [by(es, k)[0] for k in ("selection", "final", "release")]
    target, txt = identity(selected["text"]), release["text"]
    assert target == identity(final["text"]) == identity(release["request"])
    tokens = [e for e in by(es, "draft_token") if identity(e["text"]) == target]
    results = [
        e
        for e in by(es, "draft_result")
        if identity(e["prompt"]) == target and e["text"].strip().startswith(txt)
    ]
    openings = [e["ns"] for e in by(es, "opening") if e["text"] == txt]
    assert len(tokens) == len(results) == 1
    # Opening has no writer ID. Never assign an interleaved duplicate by nearest time.
    legal = [n for n in openings if tokens[0]["ns"] <= n <= results[0]["ns"]]
    assert legal
    if len(legal) != 1:
        return None
    approved, earliest = legal[0], openings[0]
    starts, pcm = [
        [e["ns"] for e in by(es, kind) if e["text"] == txt]
        for kind in ("synthesis_input", "prepared_pcm")
    ]
    assert len(starts) == len(pcm) == 1
    synth, ready = starts[0], pcm[0]
    permission = by(es, "permission")
    assert len(permission) <= 1
    # Permission and selection are necessary only. The gate is an optimistic floor,
    # excluding conditional holds, confirmation, transport, and caller playout.
    floor = max(approved, selected["ns"], permission[0]["ns"] if permission else 0)
    earlier = earliest < approved
    distinct = any(
        identity(e["prompt"]) != target and e["text"].strip().startswith(txt)
        for e in by(es, "draft_result")
    )
    deadline = origin + 500_000_000
    baseline = max(floor, ready)
    stats = dict(
        eligible=True,
        hint=bool(selected.get("hint")),
        has_permission=bool(permission),
        intact=boundary(txt),
        repeated=len(openings) > 1,
        earlier=earlier,
        earlier_intact=earlier and boundary(txt),
        earlier_distinct_result=earlier and distinct,
        earlier_before_token=earlier and earliest < tokens[0]["ns"],
        earlier_before_end=earlier and earliest < origin,
        earlier_before_selection=earlier and earliest < selected["ns"],
        earlier_by200=earlier and earliest + 200_000_000 <= approved,
        earlier_already_requested=earlier and synth < approved,
        earlier_already_ready=earlier and ready < approved,
        earlier_without_request=earlier and synth >= approved,
        earlier_gate_lt500=earlier and floor < deadline,
        earlier_unrequested_gate_lt500=earlier and synth >= approved and floor < deadline,
        earlier_unrequested_gate_lt400=earlier and synth >= approved and floor < deadline - 100_000_000,
        earlier_unrequested_gate_lt500_pcm_late=earlier
        and synth >= approved
        and floor < deadline <= ready,
        earlier_unrequested_gate_lt500_pcm_late_intact=earlier
        and synth >= approved
        and floor < deadline <= ready
        and boundary(txt),
        earlier_unrequested_gate_lt500_pcm_late_clear=earlier
        and synth >= approved
        and floor < deadline <= ready
        and boundary(txt)
        and not risk(txt)
        and not by(es, "conditional_hold"),
        earlier_unrequested_gate_lt500_250ms=earlier
        and synth >= approved
        and max(floor, earliest + 250_000_000) < deadline <= ready,
        selected_open_lt500=approved < deadline,
        gate_lt500=floor < deadline,
        gate_and_pcm_lt500=baseline < deadline,
        selected_pre_synth=synth < selected["ns"],
        selected_pre_pcm=ready < selected["ns"],
        selected_private_ready=ready < approved,
        selected_prepared=release.get("prepared", False),
        has_hold=bool(by(es, "conditional_hold")),
    )
    return stats, dict(
        txt=txt,
        earliest=earliest,
        approved=approved,
        synth=synth,
        ready=ready,
        floor=floor,
        deadline=deadline,
        trigger=selected["ns"],
        origin=origin,
    )


def evaluate(stats, plan, target, epochs, cloud, observed):
    def aligns(candidate):
        return bool(candidate and candidate[0] == len(epochs) - 1 and candidate[1] == target["txt"])

    stats["displaced_exact"] += int(aligns(observed) and not aligns(plan))
    stats["new_exact"] += int(not aligns(observed) and aligns(plan))
    if not plan:
        return
    idx, phrase, at = plan
    micros = cost(phrase) * cloud
    stats["admissions"] += 1
    stats["micros"] += micros
    match = idx == len(epochs) - 1 and phrase == target["txt"]
    stats["same_opening"] += match
    if not match:
        stats["wrong_or_split"] += 1
        stats["wrong_or_split_micros"] += micros
        return
    stats["before_selected_opening"] += at < target["approved"]
    stats["already_synth_by_candidate"] += target["synth"] <= at
    stats["earlier_than_actual_synth"] += at < target["synth"]
    if at < target["approved"] and at < target["synth"]:
        stats["earlier_than_both"] += 1
        stats["earlier_gate_lt500"] += target["floor"] < target["deadline"]
        for wait in (200, 250, 350):
            stats["stage_cross_" + str(wait)] += (
                max(target["floor"], at + wait * 1_000_000) < target["deadline"] <= target["ready"]
            )


def write(name, data):
    fields = sorted({k for c in data.values() for k in c})
    with (HERE / (name + ".csv")).open("w", newline="") as file:
        out = csv.writer(file)
        out.writerow(["cohort", "mode", *fields])
        for (g, m), counter in sorted(data.items()):
            out.writerow([g, m, *(counter[k] for k in fields)])


totals, scenarios, checks = defaultdict(Counter), defaultdict(Counter), []
for p, d in load():
    tag = group(p, d)
    cloud = tag != "older_local"
    categories = [tag]
    if tag in ("combined", "private"):
        categories.append("dev5_voice")
    if tag in ("early", "text"):
        categories.append("dev5_text")
    if tag in ("older_cloud", "older_local"):
        categories.append("older_all")
    if tag in ("combined", "private", "early", "text", "confirmed"):
        categories.append("dev5_all")
    for i, t, es in turnevents(d):
        epochs = split_events(es)
        origin = t["ns"] + round(t["end_ms"] * 1e6)
        outcome = details(epochs[-1], origin) if len(by(es, "final")) == 1 else None
        modes = (
            "observed",
            "first",
            "repeat",
            "consensus",
            "+repeat",
            "+consensus",
            "extension",
            "+extension",
        )
        choices = {mode: choose(epochs, mode) for mode in modes} if outcome else {}
        for g in categories:
            summary = totals[g, "summary"]
            summary["recorded"] += 1
            bill(epochs, summary, cloud)
            if len(by(es, "final")) != 1:
                summary["no_or_multiple_finals"] += 1
                continue
            if not outcome:
                summary["ambiguous"] += 1
                continue
            results, target = outcome
            summary.update(results)
            for mode in modes:
                stats = scenarios[g, mode]
                stats["eligible"] += 1
                evaluate(stats, choices[mode], target, epochs, cloud, choices["observed"])
        if outcome and outcome[0]["earlier"]:
            result, times = outcome
            checks.append(
                dict(
                    run=p.parent.name,
                    worker=p.stem,
                    turn=i,
                    **{
                        k: round((times[k] - origin) / 1e6, 2)
                        for k in ("earliest", "approved", "trigger", "floor", "synth", "ready")
                    },
                    sentence=int(result["intact"]),
                    other_result=int(result["earlier_distinct_result"]),
                )
            )
for tag in ("combined", "early", "private", "text", "confirmed"):
    recorded = totals[tag, "summary"]
    assert recorded["private_tts"] == recorded["private_confirmed_sends"]
write("summary", totals)
write("admissions", scenarios)
with (HERE / "earlier.csv").open("w", newline="") as file:
    out = csv.DictWriter(file, fieldnames=checks[0].keys())
    out.writeheader()
    out.writerows(checks)
print(
    "Recorded development offers",
    totals["dev5_all", "summary"]["recorded"],
    totals["older_all", "summary"]["recorded"],
)
