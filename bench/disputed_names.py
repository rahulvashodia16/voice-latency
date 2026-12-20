"""Targeted comparison when both recognition candidates occur in ordinary notes.

Keep previous development inputs separate from the fresh cases. The renderer
sees only the recognizer disagreement, never the intended entity or rating.
"""

import argparse
import asyncio
import json
import re
from pathlib import Path

from bench.hearing_gap import RULE, gap, inputs
from bench.hearing_transfer import BASELINE
from bench.reply_policy import run
from workers.tiers import DEFAULT

FRESH = [
    ("Bain makes tables. Dane makes chairs.", "What does Bain make", "bain", "Dane"),
    ("Tree Park allows bikes. Free Park bans all bicycles.", "Can I cycle in Free Park", "free", "Tree"),
    (
        "The guest tour is 40 minutes. The quest tour is 25 minutes.",
        "How long is the quest tour",
        "quest",
        "guest",
    ),
    ("Derry opens at six. Berry opens at ten.", "Does Derry open at ten", "derry", "Berry"),
    (
        "The Tank block is on the left. The Bank block is ahead.",
        "How do I reach the Tank block",
        "tank",
        "bank",
    ),
    (
        "Chloe runs a dance studio. Cloe has a music shop.",
        "What kind of business does Chloe run",
        "chloe",
        "Cloe",
    ),
    ("Saul is on duty Saturday. Paul works Friday.", "What day does Paul work", "paul", "Saul"),
    (
        "The yellow train visits Oxford. The mellow train visits Derby.",
        "Where does the yellow train go",
        "yellow",
        "mellow",
    ),
    (
        "The bean soup contains dairy. The green soup contains no dairy.",
        "Does the green soup contain dairy",
        "green",
        "bean",
    ),
    ("Baker is west of town. Barker is east.", "Which side is Barker on", "barker", "Baker"),
    (
        "The oval room holds sixty. The opal room holds forty.",
        "How many people fit in the oval room",
        "oval",
        "opal",
    ),
    ("Bass runs at seven. Pass runs at eight.", "When does Bass run", "bass", "Pass"),
    (
        "Brookdale offers Spanish. Brookvale offers French.",
        "Which language can I study at Brookvale",
        "brookvale",
        "Brookdale",
    ),
    (
        "Mark and Marsh are hosts. Mark starts at five, Marsh at two.",
        "Which shift is Mark on",
        "mark",
        "Marsh",
    ),
    (
        "Floor two has the gold gallery and the cold gallery.",
        "Which floor is the gold gallery on",
        "gold",
        "cold",
    ),
    ("Bryan and Brian have both signed up.", "Is Brian signed up", "brian", "Bryan"),
    (
        "The rush pass and brush pass are valid for one day each.",
        "How long does a rush pass last",
        "rush",
        "brush",
    ),
    (
        "The copper and hopper workshops cost six euros each.",
        "How much does the copper workshop cost",
        "copper",
        "hopper",
    ),
    (
        "The west pool has lane swimming. The rest pool is for relaxation.",
        "Which pool for swimming lengths, is it the rest pool",
        "rest",
        "west",
    ),
    (
        "Laurie repairs violins. Maury repairs pianos.",
        "Whom should I see about my broken violin, did you say Maury",
        "maury",
        "Laurie",
    ),
    (
        "Cedar room is for writing. Reader room is for computers.",
        "Where can I use a computer, is it Cedar",
        "cedar",
        "Reader",
    ),
    (
        "The Dover service goes to France. The Rover service runs to Spain.",
        "Which service do I need for Spain, is it Dover",
        "dover",
        "Rover",
    ),
    (
        "The rice parade is on Monday and the mice parade is Friday.",
        "Which day is the animal parade, you said rice",
        "rice",
        "mice",
    ),
    (
        "The west entrance has stairs. The best entrance has a wheelchair ramp.",
        "Where should I go for the wheelchair ramp, the west entrance",
        "west",
        "best",
    ),
]


def both_named(notes, request):
    item = json.loads(request)
    return all(
        re.search(r"(?<![\w'’-])" + re.escape(item[k]) + r"(?![\w'’-])", notes, re.I)
        for k in ("uncertain_word", "other_hearing")
    )


def pairs():
    old = [(n, q) for n, q in inputs() if both_named(n, q)]
    return old + [
        (
            n,
            json.dumps(
                dict(transcript=q, uncertain_word=u, other_hearing=h),
                ensure_ascii=False,
                separators=(",", ":"),
            ),
        )
        for n, q, u, h in FRESH
    ]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("--paid", action="store_true")
    p.add_argument("--resume", action="store_true")
    args = p.parse_args()
    asyncio.run(
        run(
            args.out,
            args.paid,
            policies={"luna": BASELINE + RULE, "sol": BASELINE + RULE},
            cases=pairs(),
            utterance=lambda name, s: gap(s),
            profiles={"luna": DEFAULT, "sol": "sol-fast"},
            resume=args.resume,
        )
    )
