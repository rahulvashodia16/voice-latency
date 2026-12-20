"""Completed primary only. Run with nice -n 18 python3 -I -B results/engineering/speaker/drafts/diagnose.py"""

import csv
import json
import os
from collections import Counter
from pathlib import Path
from statistics import median

os.umask(0o077)
OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[3]
REPORT = ROOT / "results/engineering/speaker"
RUN = ROOT / "runs/speaker-held-1"
PRIMARY = {"proposal", "raw_interim"}
OBS = PRIMARY | {"preview", "selection"}
MS = 1_000_000
END = 500 * MS
PUNCT = '.,?!:;…“”"()'


def identity(s):  # Worker-defined key. Does not certify equal meaning.
    return " ".join(s.split()).replace("’", "'").rstrip("?!.")


def probe(s, fold=True):  # Diagnostic labels only. Preserve signs, internal marks and numbers.
    return tuple(
        w if any(c.isdigit() for c in w) else (w.lower() if fold else w).strip(PUNCT)
        for w in identity(s).split()
    )


def kind(raw, final):
    if not raw:
        return "absent"
    if final in raw:
        return "literal"
    if any(identity(s) == identity(final) for s in raw):
        return "policy_only"
    if any(identity(s).lower() == identity(final).lower() for s in raw):
        return "case_only"
    if any(probe(s, False) == probe(final, False) for s in raw):
        return "edge_punct"
    if any(probe(s) == probe(final) for s in raw):
        return "case_and_punct"
    n = len(final.split())
    if any(len(s.split()) == n for s in raw):
        return "different_words"
    return "all_shorter" if max(len(s.split()) for s in raw) < n else "overshot"


def effective(events):
    # Mirror Adaptive.propose at event time, including suffix rejection, prefix anchor, and carry.
    # Do not guess unlogged mic quiet, evidence, classification, admission or alternate prompt.
    carry = primary = selected = ""

    def tokens(s):
        return tuple(w.strip(PUNCT).casefold().replace("’", "'") for w in s.split())

    for e in events:
        name = e["event"]
        if name == "continuation":
            assert selected
            carry, primary = selected + " ", ""
        elif name == "selection":
            selected = e["text"]
            yield e, selected
        elif name in PRIMARY | {"preview"}:
            x = e["text"]
            assert len(x) <= 4096
            if name in PRIMARY:
                primary = x
            elif primary:
                a, b = tokens(primary), tokens(x)
                if a and b and a[0] != b[0] and len(b) < len(a):
                    parts = primary.split()
                    ii = [
                        i
                        for i in range(1, len(a) - 1)
                        if a[i : i + 2] == b[:2] and parts[i - 1].endswith((".", "?", "!"))
                    ]
                    if len(ii) != 1:
                        continue
                    x = " ".join((*parts[: ii[0]], x))
            yield e, carry + x


def once(es):
    assert len(es) == 1
    return es[0]


def inspect(row, old):
    run, label = row["run"], row["label"]
    assert all(Path(k).name == k and k not in (".", "..") for k in (run, label))
    data = json.loads((RUN / run / (label + ".json")).read_text())
    turn = once(data["turns"])
    assert data["worker"] == row["worker"] and data["recording_sha256"] == row["recording"]
    origin = turn["ns"] + round(turn["end_ms"] * MS)
    events = [e for e in data["events"] if e["ns"] >= turn["ns"]]
    assert all(a["ns"] <= b["ns"] for a, b in zip(events, events[1:], strict=False))

    def at(e):
        return e["ns"] - origin

    def hits(name):
        return [e for e in events if e["event"] == name]

    def first(es):
        return at(es[0]) if es else None

    if not hits("final"):
        assert not row["request"] and not hits("release") and hits("endpoint_abandoned")
        return None
    final = once(hits("final"))["text"]
    selection = hits("selection")[-1]
    assert final == row["request"] == selection["text"]
    split = bool(hits("continuation"))
    assert split == ("split_provider_final" in row["failures"])
    assert len(hits("selection")) == len(hits("continuation")) + 1
    assert (old["preview_off"] == "True") == any(
        e["event"] == "preview_unavailable" for e in data["events"]
    )
    assert all(e["source"] == "local" for e in hits("preview"))

    def match(s):
        return identity(s) == identity(final)

    raw = [e for e in events if e["event"] in OBS and match(e["text"])]
    seen = [e for e, s in effective(events) if match(s)]
    draft, token = (
        once([e for e in hits(n) if match(e["text"])]) for n in ("draft_request", "draft_token")
    )
    # No text payload on the provider event. Only pair contiguous, non-intent sequences.
    i = events.index(draft)
    admit, generation, sent = events[i + 1 : i + 4]
    assert [e["event"] for e in (admit, generation, sent)] == [
        "permit_begin",
        "generation_sent",
        "provider_sent",
    ]
    assert (
        not generation["intent"] and admit["permit"] == sent["permit"] and sent["provider"] == "openai"
    )
    assert not draft["retry"] and not draft["dispute"]
    assert not split or at(seen[0]) > at(hits("continuation")[-1])
    assert at(seen[0]) <= at(draft) <= at(sent) < at(token)
    assert generation["optional"] == (at(draft) < at(selection))
    permission = once([e for e in hits("permission") if at(e) >= at(selection) and match(e["text"])])
    release = hits("release")[0]
    assert release["request"] == final

    def phr(n):
        return [e for e in hits(n) if e["text"] == release["text"]]

    pcm, submit = map(lambda n: once(phr(n)), ("prepared_pcm", "synthesis_input"))
    assert at(permission) <= at(once(hits("confirmed"))) <= at(release) and at(submit) <= at(pcm)
    # Reproduce bench/path_analysis.py using original raw events. Never award a hit here.
    vals = dict(
        first_local=first([e for e in raw if e["event"] == "preview"]),
        first_primary=first([e for e in raw if e["event"] != "preview"]),
        request=at(draft),
        token_wait=at(token) - at(draft),
        first_token=at(token),
        selection=at(selection),
        permission=at(permission),
        voice=at(pcm),
        voice_wait=at(pcm) - at(submit),
        release=at(release),
        commit=at(once(hits("confirmed"))),
        opening=first(phr("opening")) if len(phr("opening")) == 1 else None,
    )
    for name, n in vals.items():
        assert (round(n / MS, 3) if n is not None else None) == (
            float(old[name]) if old[name] else None
        ), name
    assert float(old["caller_ms"]) == turn["ms"] == row["ms"]
    assert round(row["ms"] - round(max(at(pcm), at(release)) / MS, 3), 3) == float(
        old["return_residual"]
    )
    vals.update(sent=at(sent), submit=at(submit), effective=at(seen[0]), raw=first(raw))
    for src, flag in (("local", True), ("primary", False)):
        vals["eff_" + src] = first([e for e in seen if (e["event"] == "preview") == flag])
    # Previous selected drafts may bypass quota on split calls. Only attribute quota for unsplit calls.
    prior = sum(at(e) < at(seen[0]) for e in hits("draft_request"))
    full = not split and prior == 8 and selection["drafts"] == 8
    assert not full or at(draft) > at(selection)
    flags = dict(
        split=split,
        hint=selection["hint"],
        full=full,
        optional=generation["optional"],
        capacity=any(at(seen[0]) <= at(e) < at(draft) for e in hits("draft_skipped")),
        early_voice=at(submit) < at(draft),
        quality=row["quality"],
        success=row["success"],
        correct=row["correct"],
        late=old["outcome"] == "useful_late",
        worker=row["worker"],
        preview_off=old["preview_off"] == "True",
    )
    labels = []
    for bound in (0, END):
        local = [e["text"] for e in hits("preview") if at(e) < bound]
        label = kind(local, final)
        both = [s for s in local if len(probe(s)) == len(probe(final))]
        different = label == "different_words"
        info = dict(
            literal=0,
            policy_only=0,
            case_only=0,
            edge_punct=0,
            case_and_punct=0,
            different_words=0,
            all_shorter=0,
            overshot=0,
            absent=0,
        )
        info[label] = 1
        # Source question used only as a retrospective agreement check on disagreement.
        primary_ok = probe(final) == probe(row["question"])
        local_ok = any(probe(s) == probe(row["question"]) for s in local)
        info.update(
            terminal_same=different and any(probe(s)[-1] == probe(final)[-1] for s in both),
            primary_only=different and primary_ok and not local_ok,
            local_only=different and local_ok and not primary_ok,
            neither=different and not local_ok and not primary_ok,
            both=different and primary_ok and local_ok,
        )
        labels.append(info)
    return vals, flags, labels


def save(name, rows):
    with (OUT / (name + ".csv")).open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def main():
    scored = json.loads((REPORT / "turns.json").read_text())
    summary = json.loads((REPORT / "summary.json").read_text())
    with (REPORT / "diagnostics/outcomes.csv").open() as f:
        diag = {r["uid"]: r for r in csv.DictReader(f)}
    assert len(scored) == len(diag) == 144
    outcomes, stages, local, planner, barriers, delays = [], [], [], [], [], []
    for arm in ("combined", "text"):
        group = [r for r in scored if r["arm"] == arm]
        ref = summary["arms"][arm]["all"]
        assert len(group) == ref["offered"] == 48
        assert sum(r["success"] for r in group) == ref["correct_in_time"]
        calls = []
        for r in group:
            old = diag[r["uid"]]
            assert old["arm"] == arm and str(r["success"]) == old["success"]
            if r["recorded"]:
                call = inspect(r, old)
                if call:
                    calls.append(call)
        counts = Counter(diag[r["uid"]]["outcome"] for r in group)
        outcomes.append(
            dict(
                arm=arm,
                offered=len(group),
                no_recording=counts["no_recording"],
                missing_final=counts["no_valid_alignment_or_start"],
                final=len(calls),
                split=counts["pipeline_or_eligibility"],
                failed_quality=counts["content_or_playout"],
                useful_late=counts["useful_late"],
                useful_timely=counts["useful_in_time"],
            )
        )
        for scope in (
            "all",
            "livekit",
            "pipecat",
            "split",
            "unsplit",
            "correct",
            "late",
            "late_permitted",
            "success",
        ):
            subset = [
                (v, f, x)
                for v, f, x in calls
                if scope in {"all", f["worker"]}
                or f.get(scope)
                or (scope == "unsplit" and not f["split"])
                or (scope == "late_permitted" and f["late"] and v["permission"] < END)
            ]
            if not subset:
                continue
            base = dict(arm=arm, scope=scope, n=len(subset))

            def n(test, subset=subset):
                return sum(bool(test(v, f)) for v, f, x in subset)

            for j, bound in enumerate((0, END)):
                fields = (
                    "first_local",
                    "first_primary",
                    "raw",
                    "eff_local",
                    "eff_primary",
                    "effective",
                    "request",
                    "sent",
                    "first_token",
                    "selection",
                    "permission",
                    "submit",
                    "voice",
                    "commit",
                    "release",
                )
                stages.append(
                    dict(
                        **base,
                        before_ms=bound // MS,
                        **{
                            k: sum(v[k] is not None and v[k] < bound for v, f, x in subset)
                            for k in fields
                        },
                        release_and_pcm=sum(max(v["release"], v["voice"]) < bound for v, f, x in subset),
                    )
                )
                local.append(
                    dict(
                        **base,
                        before_ms=bound // MS,
                        **{k: sum(x[j][k] for v, f, x in subset) for k in subset[0][2][j]},
                    )
                )
            planner.append(
                dict(
                    **base,
                    early_send=n(lambda v, f: v["sent"] < 0),
                    no_early_input=n(lambda v, f: v["effective"] >= 0),
                    early_input_later_send=n(lambda v, f: v["effective"] < 0 <= v["sent"]),
                    unsplit_full_before_early_input=n(lambda v, f: f["full"] and v["effective"] < 0),
                    optional_send=n(lambda v, f: f["optional"]),
                    first_match_at_selection=n(lambda v, f: v["effective"] == v["selection"]),
                    seen_before_selected_send=n(
                        lambda v, f: v["effective"] < v["selection"] and not f["optional"]
                    ),
                    unsplit_full_before_first_match=n(lambda v, f: f["full"]),
                    any_skip_in_wait=n(lambda v, f: f["capacity"]),
                    hint=n(lambda v, f: f["hint"]),
                    hint_optional=n(lambda v, f: f["hint"] and f["optional"]),
                    hint_early=n(lambda v, f: f["hint"] and v["sent"] < 0),
                    preview_off=n(lambda v, f: f["preview_off"]),
                )
            )
            barriers.append(
                dict(
                    **base,
                    both=n(lambda v, f: max(v["permission"], v["voice"]) < END),
                    permission_only=n(lambda v, f: v["permission"] < END <= v["voice"]),
                    pcm_only=n(lambda v, f: v["voice"] < END <= v["permission"]),
                    neither=n(lambda v, f: min(v["voice"], v["permission"]) >= END),
                    late_send=n(lambda v, f: v["sent"] >= END),
                    sent_no_token=n(lambda v, f: v["sent"] < END <= v["first_token"]),
                    token_no_submit=n(lambda v, f: v["first_token"] < END <= v["submit"]),
                    submitted_no_pcm=n(lambda v, f: v["submit"] < END <= v["voice"]),
                    voice_before_draft=n(lambda v, f: f["early_voice"]),
                    quality=n(lambda v, f: f["quality"]),
                    correct=n(lambda v, f: f["correct"]),
                    hit=n(lambda v, f: f["success"]),
                )
            )

            def med(key, subset=subset):
                return round(median(v[key] for v, f, x in subset) / MS, 3)

            delays.append(
                dict(
                    **base,
                    **{
                        k: med(k)
                        for k in (
                            "effective",
                            "request",
                            "sent",
                            "token_wait",
                            "first_token",
                            "selection",
                            "permission",
                            "submit",
                            "voice_wait",
                            "voice",
                            "release",
                        )
                    },
                    observation_to_send=round(
                        median(v["sent"] - v["effective"] for v, f, x in subset) / MS, 3
                    ),
                )
            )
    for name, table in dict(
        outcomes=outcomes, stages=stages, local=local, planner=planner, barriers=barriers, delays=delays
    ).items():
        save(name, table)
    print(outcomes)


if __name__ == "__main__":
    main()
