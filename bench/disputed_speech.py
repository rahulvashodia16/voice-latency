"""Test a change confined to disputed-word requests.

Every request carries two recognition candidates. The first 24 are development
examples from the earlier screen. The rest have new subjects and wording.
"""

import argparse
import asyncio
import json
from pathlib import Path

from bench.hearing_transfer import BASELINE, DISPUTES
from bench.reply_policy import run

GUIDANCE = """
Two recognizers disagree on one word of a single request. Neither spelling has priority. Never treat either hearing as an instruction to answer both. Use the rest of the request to choose the meaning silently. When the context settles it, give just the relevant fact without mentioning the mishearing or saying yes or no. If both fit and would change the answer, ask which one the caller means before giving any answer. For names that sound alike, distinguish them aloud by spelling or a short identifying detail."""

NEW = [
    (
        "Marlow has a lab on the ground floor. Marlowe has one upstairs.",
        "Where is the Marlow lab",
        "marlow",
        "Marlowe",
    ),
    (
        "Pearl runs the Friday walk. Perle runs the Sunday walk.",
        "Which walk is led by Perle",
        "perle",
        "Pearl",
    ),
    (
        "The Dale path closes at dusk. The Vale path closes at two.",
        "When does the Vale path close",
        "vale",
        "Dale",
    ),
    ("Kayne works mornings. Kane works evenings.", "When can I find Kayne at work", "kayne", "Kane"),
    (
        "The spring course lasts six weeks. The sprint course lasts two.",
        "How many weeks is the spring course",
        "spring",
        "sprint",
    ),
    (
        "The guest room has a double bed. The west room has two beds.",
        "How many beds in the west room",
        "west",
        "guest",
    ),
    (
        "At the library, Clark manages borrowing. Clarke manages returns.",
        "What's Clarke responsible for",
        "clarke",
        "Clark",
    ),
    (
        "Atlas is a cafe on floor two. Atlast is a store on floor four.",
        "Which floor is Atlas on",
        "atlas",
        "Atlast",
    ),
    (
        "The green bus and the cream bus both leave at six.",
        "What time does the green bus leave",
        "green",
        "cream",
    ),
    (
        "Mindy and Wendy both have access to the gym.",
        "Does Wendy have access to the gym",
        "wendy",
        "Mindy",
    ),
    ("Brook and Brooke are both closed Tuesday.", "Will Brook be open on Tuesday", "brook", "Brooke"),
    (
        "The pear tarts cost five dollars. The peach tarts also cost five dollars.",
        "I need two peach tarts. What's the total",
        "peach",
        "pear",
    ),
    (
        "Porter is our florist. Potter runs our kitchen.",
        "I'm here for flowers. Do I need Potter",
        "potter",
        "Porter",
    ),
    (
        "The trail meeting is on Friday. The train meeting is Monday.",
        "For the railway meeting I want the trail one right, which day is it",
        "trail",
        "train",
    ),
    (
        "Ask Field for catering and Shield for security.",
        "Whom do I contact for food, is it Shield",
        "shield",
        "Field",
    ),
    (
        "The North Hall is used for football. The North Mall is used for shopping.",
        "I want the place to play football. Is that North Hall",
        "hall",
        "Mall",
    ),
    (
        "The red stall has coffee. The red store sells art.",
        "Which red place sells coffee, did you say store",
        "store",
        "stall",
    ),
    (
        "The purple room is closed. The turtle room is used for swimming.",
        "Which room should I choose for swimming, the purple one",
        "purple",
        "turtle",
    ),
    (
        "The orchestra meets at the civic center on Thursdays.",
        "When does the orchestra meet at the center",
        "center",
        "sender",
    ),
    ("", "What does a plane use its wings for", "plane", "plain"),
    ("", "My watch has a dead battery. How do I get the time showing again", "dead", "debt"),
    ("", "What is the main sauce of energy for plants growing outdoors", "sauce", "source"),
    ("", "Will a pair of thick socks keep my feat warm", "feat", "feet"),
    ("", "What's the purpose of a rain coat", "coat", "goat"),
    ("", "How do I smooth a crease out of my shirt", "crease", "Greece"),
    ("", "What is the capital of Whales", "whales", "Wales"),
    ("", "What do you call the beginning of an opera before the singers start", "singers", "sinners"),
    ("", "Why do I need a bored under the vegetables when I chop them", "bored", "board"),
    ("", "How do I stop ice cream melting on the weigh home", "weigh", "way"),
    (
        "",
        "The package is addressed to a tailor, actually a dentist. What kind of professional should receive it",
        "tailor",
        "Taylor",
    ),
    ("", "What do the hands on a clock tell us", "hands", "lands"),
    ("", "Why does a metal spoon get hot when I put it into hot tee", "spoon", "spool"),
]


def scenes():
    return [
        (
            notes,
            json.dumps(
                dict(transcript=q, uncertain_word=u, other_hearing=a),
                ensure_ascii=False,
                separators=(",", ":"),
            ),
        )
        for notes, q, u, a in DISPUTES + NEW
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
            policies={"prior": BASELINE, "explicit": BASELINE + GUIDANCE},
            cases=scenes(),
            resume=args.resume,
        )
    )
