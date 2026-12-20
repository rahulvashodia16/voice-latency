"""Independent answer variants after a known missing request. No playout privileges."""

from workers.answer import instructions
from workers.evidence import PROFILE, evidence, verified_request
from workers.evidence import verify as verify
from workers.history_gap import context
from workers.tiers import DEFAULT, request_body

PROFILES = {"marked": DEFAULT, "strong": "sol-fast", "grounded": PROFILE}


def body(case, arm):
    parts = (case["notes"], case["before"], case["after"], case["question"])
    if arm == "grounded":
        return verified_request(evidence(*parts))
    notes, before, after, question = parts
    return request_body(
        PROFILES[arm],
        [
            dict(role="system", content=instructions(notes)),
            *context(before + after, len(before)),
            dict(role="user", content=question),
        ],
    )
