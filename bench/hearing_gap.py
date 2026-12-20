"""Test how the order and representation of disputed words affect spoken answers.

The listener sees the original input for both arms. Only one uncertain word
is tagged, without identifying a preferred hearing. No selection by labels.
"""

import argparse
import asyncio
import json
import re
from pathlib import Path

from bench.disputed_speech import scenes
from bench.hearing_transfer import BASELINE
from bench.reply_policy import run

RULE = """
A bracketed gap marks ONE disputed word of a voice request. The possibilities are equally likely, sorted by spelling. If context selects one meaning, or the answer is the same either way, give only the requested fact, without yes or no. Never mention an implausible interpretation. If BOTH readings fit and would give different answers, ask the caller which word they meant. Give no answer until clarified. Distinguish similar names by spelling the differing letters aloud. Ask only about the name, never the fact the caller is seeking."""

FRESH = [
    ("Dunn runs the salon. Dunne runs the bookstore.", "Which shop does Dunn run", "dunn", "Dunne"),
    (
        "Dr Lane is in room three and Dr Kane is in room ten.",
        "What room for Doctor Kane",
        "kane",
        "Lane",
    ),
    (
        "Medal is a local train. Metal is an express service.",
        "Is the Metal the express",
        "metal",
        "Medal",
    ),
    ("Kite runs from 9 to 11. Bite runs from 12 to 3.", "When does Kite start", "kite", "Bite"),
    (
        "Hill boats carry four people. Mill boats carry two.",
        "How many can use a Hill boat",
        "hill",
        "Mill",
    ),
    ("Cedar is about physics. Ceder is about art.", "What is Ceder about", "ceder", "Cedar"),
    ("Swan has a bus stop. Swain has a tram stop.", "Is there a tram stop at Swan", "swan", "Swain"),
    ("Janet teaches chess. Jeanette teaches cooking.", "What does Jeanette teach", "jeanette", "Janet"),
    ("Lakes opens at nine, Lanes at seven.", "What time does Lakes open", "lakes", "Lanes"),
    ("Cable and Table both cost three euros.", "What do I pay for Cable", "cable", "Table"),
    (
        "In winter, the main gate and the mail gate are locked.",
        "Is the mail gate open in winter",
        "mail",
        "main",
    ),
    ("Hazel and Basil meet on Sundays.", "Which day does Basil meet", "basil", "Hazel"),
    (
        "Pears cost thirty cents. Bears are stuffed toys for six dollars.",
        "How much for two bears to eat",
        "bears",
        "pears",
    ),
    (
        "Perry is the mechanic. Terry is the baker.",
        "Who should fix my engine, did you say Terry",
        "terry",
        "Perry",
    ),
    (
        "The stone bridge is for cyclists. The stove bridge takes pedestrians only.",
        "Which bridge can I cycle over, the stove bridge",
        "stove",
        "stone",
    ),
    (
        "The Queen room has a grand piano. The green room has a projector.",
        "Where can I practice piano, the Queen room",
        "queen",
        "green",
    ),
    (
        "The costume desk has masks. The customs desk takes declarations.",
        "Where do I get a mask, is it customs",
        "customs",
        "costume",
    ),
    ("", "Do I use a knife or a fork to cut a stake", "stake", "steak"),
    ("", "What does a deer normally eat in the wild", "deer", "dear"),
    ("", "How does a key open a luck", "luck", "lock"),
    ("", "Why do bees land on flowers to collect nectar", "flowers", "flours"),
    ("", "How do I keep the rain off my head with an umbrella", "head", "herd"),
    ("", "Where does a wild bare sleep in winter", "bare", "bear"),
    ("", "I thought the mare would have a calf. What is a baby horse called", "mare", "mayor"),
]


def gap(request):
    try:
        info = json.loads(request)
    except (ValueError, TypeError):
        return request
    if not isinstance(info, dict) or set(info) != {"transcript", "uncertain_word", "other_hearing"}:
        return request
    q, u, v = info["transcript"], info["uncertain_word"], info["other_hearing"]
    if not all(isinstance(value, str) for value in (q, u, v)):
        return request
    if not u.isalpha() or not v.isalpha() or u.casefold() == v.casefold():
        return request
    hits = list(re.finditer(r"(?<![\w'’-])" + re.escape(u) + r"(?![\w'’-])", q, re.I))
    if len(hits) != 1:
        return request
    h = hits[0]
    a, b = sorted((u.casefold(), v.casefold()))
    return q[: h.start()] + f"[{a} | {b}]" + q[h.end() :]


def inputs():
    return scenes() + [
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
    a = p.parse_args()
    asyncio.run(
        run(
            a.out,
            a.paid,
            policies={"prior": BASELINE, "gap": BASELINE + RULE},
            cases=inputs(),
            utterance=lambda name, s: gap(s) if name == "gap" else s,
            resume=a.resume,
        )
    )
