"""Descriptive statistics. Missing audio and bad answers still count as attempts."""

from __future__ import annotations

from collections import Counter, defaultdict
from itertools import product

import numpy as np


def quantile(values, p=50):
    x = [v for v in values if v is not None]
    return round(float(np.percentile(x, p)), 2) if x else None


def group(rows, *keys):
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[key] for key in keys)].append(row)
    return groups


def summarize(rows):
    def counts(key):
        return sum(bool(r.get(key)) for r in rows)

    def stat(key, q=50, valid=False):
        return quantile([r.get(key) for r in rows if not valid or r["valid"]], q)

    ok = counts("valid")
    return dict(
        attempts=len(rows),
        returned=sum(r.get("onset_frame") is not None for r in rows),
        timed=sum(r.get("first_speech_ms") is not None for r in rows),
        text_correct=counts("correct"),
        valid=ok,
        passed=counts("passed"),
        inconclusive=sum(r["valid"] and r.get("crosses_500", False) for r in rows),
        stable_passed=sum(r["passed"] and not r.get("crosses_500", False) for r in rows),
        pass_pct=round(100 * counts("passed") / len(rows), 2),
        render_known=sum(r.get("render_ms") is not None for r in rows),
        render_passed=counts("render_passed"),
        early=counts("early"),
        duplicate=counts("duplicate"),
        split=counts("split"),
        status=dict(Counter(r["status"] for r in rows)),
        unsupported=counts("unsupported"),
        valid_no_flag=sum(r["valid"] and not r.get("unsupported", False) for r in rows),
        passed_no_flag=sum(r["passed"] and not r.get("unsupported", False) for r in rows),
        proposed_turns=counts("proposals"),
        cancelled_turns=counts("cancellations"),
        requests=sum(r.get("requests", 0) for r in rows),
        tts_chars=sum(r.get("tts_chars", 0) for r in rows),
        input_tokens=sum(r.get("input_tokens", 0) for r in rows),
        output_tokens=sum(r.get("output_tokens", 0) for r in rows),
        speech_p50=stat("first_speech_ms"),
        speech_p95=stat("first_speech_ms", 95),
        content_p50=stat("first_content_ms"),
        content_p95=stat("first_content_ms", 95),
        valid_p50=stat("first_content_ms", valid=True),
        valid_p95=stat("first_content_ms", 95, True),
        valid_max=stat("first_content_ms", 100, True),
        render_p50=stat("render_ms", valid=True),
        render_p95=stat("render_ms", 95, True),
        setup_p50=stat("ready_ms"),
        decision_p50=stat("provider_end_ms"),
        lead_p50=stat("proposal_lead_ms"),
        request_vs_end_p50=stat("request_vs_end_ms"),
        model_p50=stat("model_ms"),
        first_text_before_gate_p50=stat("first_text_before_gate_ms"),
        tts_p50=stat("synthesis_ms"),
    )


def paired(rows, field="worker", left="pipecat", right="livekit"):
    """Left minus right within pair. Resample whole blocks, never individual turns."""
    blocks = defaultdict(list)
    for (block, _), pair in group(rows, "session_block", "pair_id").items():
        valid = {r[field]: r["first_content_ms"] for r in pair if r["valid"]}
        if left in valid and right in valid:
            blocks[block].append(valid[left] - valid[right])
    data = list(blocks.values())
    n = len(data)
    interval = None
    if 2 <= n <= 5:
        samples = [np.median(np.concatenate(b)) for b in product(data, repeat=n)]
        interval = np.percentile(samples, [2.5, 97.5], method="inverted_cdf").round(2).tolist()
    return dict(
        difference=f"{left} minus {right}",
        pairs=sum(map(len, data)),
        median_ms=quantile([v for block in data for v in block]),
        blocks={k: dict(pairs=len(v), median_ms=quantile(v)) for k, v in sorted(blocks.items())},
        bootstrap_95_ms=interval,
    )
