"""Aggregate read-only diagnostic for the frozen primary study. Python 3.9+, no imports from the app.
From the repository root run with "umask 077" then "nice -n 18 python3 -IB results/engineering/speaker/endpoints/audit.py".
Output is aggregate JSON on stdout. No audio, prompts, examples or offer identifiers are emitted.
"""

import csv
import json
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
REPORT = ROOT / "results/engineering/speaker"
TRIAL = ROOT / "runs/speaker-held-1"
ARMS = ("text", "combined", "overlap")
WORKERS = ("livekit", "pipecat")


def words(text):
    return re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)*", text.lower().replace("’", "'"))


def edit_bounds(x, y):
    """Unit edit distance, min and max reference deletions across all optimal alignments."""
    row = [(j, 0, 0) for j in range(len(y) + 1)]
    for i, a in enumerate(x, 1):
        prev, row = row, [(i, i, i)]
        for j, b in enumerate(y, 1):
            options = [(prev[j], 1, 1), (row[j - 1], 1, 0), (prev[j - 1], int(a != b), 0)]
            cost = min(z[0] + c for z, c, _ in options)
            tied = [(z[1] + d, z[2] + d) for z, c, d in options if z[0] + c == cost]
            row.append((cost, min(lo for lo, _ in tied), max(hi for _, hi in tied)))
    return row[-1]


def times(xs):
    values = [x for x in xs if x is not None]
    if not values:
        return None
    return dict(
        n=len(values),
        min=round(min(values), 3),
        median=round(statistics.median(values), 3),
        max=round(max(values), 3),
    )


def count(rows, *keys):
    return {k: sum(r.get(k) or 0 for r in rows) for k in keys}


def enrich(r, diag):
    assert r["run"] == TRIAL.name + "-" + r["arm"] and Path(r["label"]).name == r["label"]
    assert diag["arm"] == r["arm"] and diag["worker"] == r["worker"]
    ref, heard = words(r["question"]), words(r.get("request", ""))
    cost, lo, hi = edit_bounds(ref, heard)
    assert (len(ref), cost, str(ref == heard)) == (
        int(diag["reference_words"]),
        int(diag["word_edits"]),
        diag["exact"],
    )
    r.update(kind="missing", ends=[], measured=bool(heard))
    if not r["recorded"]:
        assert not (heard or r["timed"] or r["success"])
        return
    call = json.loads((TRIAL / r["run"] / (r["label"] + ".json")).read_text())
    assert call["recording_sha256"] == r["recording"] and call["worker"] == r["worker"]
    (t,) = call["turns"]
    assert all(t[k] == r[k] for k in ("first", "aligned", "ms")) and t["text"] == r["question"]
    origin = t["ns"] + round(t["end_ms"] * 1e6)
    ev = defaultdict(list)
    for e in call["events"]:
        if e["ns"] >= t["ns"]:
            e["at"] = (e["ns"] - origin) / 1e6
            ev[e["event"]].append(e)
    for key, log in (
        ("provider_finals", "flux_trigger"),
        ("sdk_finals", "final"),
        ("answers", "answer"),
        ("continuations", "continuation"),
        ("resumptions", "resumed"),
    ):
        assert len(ev[log]) == r[key]
    ends = ev["flux_trigger"]
    n = len(ends)
    assert n >= 1 and (n > 1) == ("split_provider_final" in r["failures"])
    adaptive = r["arm"] != "overlap"
    assert len(ev["selection"]) == (n if adaptive else 0)
    assert r["timed"] == bool(heard) == bool(ev["release"]) == (r["ms"] is not None)
    assert r["sdk_finals"] == r["answers"] == int(r["timed"])
    r.update(
        kind="split" if n > 1 else "single" if heard else "silent",
        request_count=len(ev["manual_end_requested"]),
        requested=bool(ev["manual_end_requested"]),
        resumed_call=bool(ev["resumed"]),
        first_end=ends[0]["at"],
        last_end=ends[-1]["at"],
        final_manual=ends[-1]["trigger"] == "manual",
        releases=len(ev["release"]),
        multiple_phrases=len(ev["release"]) > 1,
        holds=len(ev["conditional_hold"]),
        selections=len(ev["selection"]),
        abandoned=len(ev["endpoint_abandoned"]),
        permissions=len(ev["permission"]),
    )
    if heard:
        (f,) = ev["final"]
        (a,) = ev["answer"]
        assert f["text"] == r["request"] and not (a["interrupted"] or r["interrupted"])
        assert ends[-1]["ns"] <= f["ns"] <= ev["release"][0]["ns"] and f["ns"] <= a["ns"]
        phrases = [e["text"] for e in ev["release"]]
        assert len(set(phrases)) == len(phrases)
        assert all(words(e["request"]) == heard for e in ev["release"])
        assert words(" ".join(phrases)) == words(a["text"])
        if adaptive:
            assert ev["selection"][-1]["text"] == f["text"] and len(ev["confirmed"]) == 1
        r.update(
            edits=cost,
            reference=len(ref),
            deletion_low=lo,
            deletion_high=hi,
            deletion_required=lo > 0,
            possible_deletion=hi > 0,
            exact=ref == heard,
            strict_prefix=len(heard) < len(ref) and heard == ref[: len(heard)],
            sdk_ms=f["at"],
            end_to_sdk=f["at"] - ends[-1]["at"],
            release_ms=ev["release"][0]["at"],
            permission_ms=ev["permission"][-1]["at"] if ev["permission"] else None,
        )
    else:
        (selection,) = ev["selection"]
        (abandon,) = ev["endpoint_abandoned"]
        assert not ev["permission"] and not ev["confirmed"] and abandon["reason"] == "resumed"
        r.update(
            silent_exact=words(selection["text"]) == ref,
            silent_already_resumed=selection["resumed"],
            abandon_ms=abandon["at"] - selection["at"],
        )

    for i, end in enumerate(ends):
        previous = ends[i - 1]["ns"] if i else t["ns"] - 1
        last = i == n - 1
        following = ends[i + 1]["ns"] if not last else float("inf")
        cmds = [m for m in ev["manual_end_requested"] if previous < m["ns"] <= end["ns"]]
        assert len(cmds) <= 1 and end["trigger"] in ("model", "manual", "timeout")
        assert cmds or end["trigger"] != "manual"

        def during(name, start=end["ns"], following=following):
            return [e for e in ev[name] if start <= e["ns"] < following]

        x = dict(
            trigger=end["trigger"],
            requested=bool(cmds),
            extra=not last,
            before_nominal=end["at"] < 0,
            continuations=len(during("continuation")),
            permission=len(during("permission")),
            releases=len(during("release")),
            confirmations=len(during("confirmed")),
        )
        if cmds:
            (cmd,) = cmds
            x.update(
                to_trigger=end["at"] - cmd["at"],
                request_before_nominal=cmd["at"] < 0,
                interim_after_request=any(
                    cmd["ns"] < e["ns"] < end["ns"] for k in ("raw_interim", "proposal") for e in ev[k]
                ),
            )
        if not last:
            assert x["continuations"] == 1 and not (x["releases"] or x["confirmations"])
        if adaptive:
            (sel,) = during("selection")
            x["already_resumed"] = sel["resumed"]
            if cmds:
                assert cmd["covered_ms"] >= cmd["last_sound_ms"] and cmd["quiet_ms"] >= cmd["wait_ms"]
                if sel["restart_ms"] > cmd["last_sound_ms"] + cmd["quiet_ms"]:
                    x["new_restart_ms"] = sel["restart_ms"] - (cmd["last_sound_ms"] + cmd["quiet_ms"])
                    assert sel["resumed"] and sel["restart_ms"] > sel["covered_ms"]
            if not last:
                (cont,) = during("continuation")
                assert ev["selection"][i + 1]["text"].startswith(sel["text"] + " ")
                assert all(e["ns"] <= cont["ns"] for e in during("permission"))
                x.update(prefix_preserved=True, selection_to_continuation=cont["at"] - sel["at"])
        r["ends"].append(x)
    assert sum(x["requested"] for x in r["ends"]) == r["request_count"]
    assert sum(x["continuations"] for x in r["ends"]) == r["continuations"]


def summary(group):
    ends = [x for r in group for x in r["ends"]]
    output = dict(
        offers=len(group), units=len({r["unit"] for r in group}), kinds=Counter(r["kind"] for r in group)
    )
    output.update(
        count(
            group,
            "attempts",
            "recorded",
            "timed",
            "early",
            "answers",
            "sdk_finals",
            "provider_finals",
            "request_count",
            "requested",
            "final_manual",
            "continuations",
            "resumptions",
            "resumed_call",
            "selections",
            "permissions",
            "holds",
            "abandoned",
            "releases",
            "multiple_phrases",
            "opening",
            "complete",
            "safe",
            "quality",
            "fast",
            "correct",
            "success",
            "sdk_only_success",
            "silent_exact",
            "silent_already_resumed",
        )
    )
    output["end_counts"] = Counter(len(r["ends"]) for r in group)
    for key, subset in (("all_ends", ends), ("nonterminal", [x for x in ends if x["extra"]])):
        part = count(
            subset,
            "requested",
            "before_nominal",
            "request_before_nominal",
            "continuations",
            "permission",
            "confirmations",
            "releases",
            "prefix_preserved",
            "already_resumed",
            "interim_after_request",
        )
        part["triggers"] = Counter(x["trigger"] for x in subset)
        part["requested_then"] = Counter(x["trigger"] for x in subset if x["requested"])
        part["before_nominal_by_trigger"] = Counter(x["trigger"] for x in subset if x["before_nominal"])
        part["restart_by_trigger"] = Counter(x["trigger"] for x in subset if x.get("new_restart_ms"))
        for k in ("new_restart_ms", "to_trigger", "selection_to_continuation"):
            part[k] = times(x.get(k) for x in subset)
        if group and group[0]["arm"] == "overlap":
            for k in (
                "permission",
                "confirmations",
                "prefix_preserved",
                "already_resumed",
                "restart_by_trigger",
            ):
                part[k] = None
            output["selections"] = output["permissions"] = output["holds"] = output["abandoned"] = None
        output[key] = part
    output["measured_words"] = count(
        group,
        "measured",
        "reference",
        "edits",
        "deletion_low",
        "deletion_high",
        "deletion_required",
        "possible_deletion",
        "exact",
        "strict_prefix",
    )
    output["ms"] = {
        k: times(r.get(k) for r in group)
        for k in (
            "first_end",
            "last_end",
            "permission_ms",
            "sdk_ms",
            "end_to_sdk",
            "release_ms",
            "ms",
            "abandon_ms",
        )
    }
    return output


def main():
    if not __debug__:
        raise RuntimeError("Checks require an unoptimized interpreter.")
    rows = json.loads((REPORT / "turns.json").read_text())
    official = json.loads((REPORT / "summary.json").read_text())["arms"]
    with (REPORT / "diagnostics/outcomes.csv").open() as f:
        diags = {x["uid"]: x for x in csv.DictReader(f)}
    units = {r["unit"] for r in rows}
    assert len(units) == 24 and len(rows) == len(diags) == 144
    assert len({(r["run"], r["label"]) for r in rows}) == len(rows)
    paired = {(r["unit"], r["worker"], r["arm"]): r for r in rows}
    assert set(paired) == {(u, w, a) for u in units for w in WORKERS for a in ARMS}
    for r in rows:
        enrich(r, diags.pop(r["uid"]))
    result = {}
    for arm in ARMS:
        g = [r for r in rows if r["arm"] == arm]
        parts = {"all": g, **{k: [r for r in g if r["kind"] == k] for k in ("split", "single")}}
        result[arm] = {k: summary(part) for k, part in parts.items()}
        for worker in WORKERS:
            subset = [r for r in g if r["worker"] == worker]
            result[arm][worker] = summary(subset)
        for name in ("all", *WORKERS):
            check = official[arm]["all"] if name == "all" else official[arm]["by_worker"][name]
            z = result[arm][name]
            for k in (
                "provider_finals",
                "sdk_finals",
                "continuations",
                "resumptions",
                "timed",
                "early",
                "correct",
                "fast",
                "opening",
                "complete",
                "safe",
                "sdk_only_success",
            ):
                assert check[k] == z[k]
            assert z["offers"] == check["offered"] and z["success"] == check["correct_in_time"]
            assert z["kinds"]["split"] == check["failed_checks"].get("split_provider_final", 0)
            assert z["ms"]["ms"]["median"] == check["p50_ms"]
    result["patterns_text_combined_overlap"] = Counter(
        " ".join(paired[u, w, a]["kind"] for a in ARMS) for u in units for w in WORKERS
    )
    result["split_units"] = len({r["unit"] for r in rows if r["kind"] == "split"})
    result["affected_units"] = len({r["unit"] for r in rows if r.get("deletion_required")})
    result["units_with_split_and_deletion"] = len(
        {r["unit"] for r in rows if r["kind"] == "split" and r["deletion_required"]}
    )
    transitions = defaultdict(Counter)
    for u in sorted(units):
        for w in WORKERS:
            text, combined = (paired[u, w, arm] for arm in ARMS[:2])
            z = transitions[text["kind"] + " to " + combined["kind"]]
            z["pairs"] += 1
            z["useful_losses"] += int(text["correct"] and not combined["correct"])
            z["useful_wins"] += int(combined["correct"] and not text["correct"])
            z["text_quality"] += int(text["quality"])
            z["combined_quality"] += int(combined["quality"])
            z["first_combined_end_manual"] += int(
                bool(combined["ends"]) and combined["ends"][0]["trigger"] == "manual"
            )
    result["text_to_combined"] = transitions
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
