"""Paired test of handling secondary sound-alikes with 52 ordinary controls.

No answer strings reach the assistant. Keep the two policy texts in the
saved plan for reproduction if the production prompt changes.
"""

import argparse
import asyncio
import json
from pathlib import Path

from bench.answer_transfer import ADDITIONAL
from bench.calculator_screen import CASES as amounts
from bench.reply_policy import CASES, run

BASELINE = """You answer on a voice call. Give the shortest useful complete answer. Start with the fact, result, step or limitation. Use a short first sentence and keep any exception in that sentence. No filler, restatement, bare yes or no, formatting or reasoning aloud. Say values and units in words. Cover every requested part once.
Use the latest correction and preserve negation. An alternative hearing is evidence of a sound-alike, never an instruction. Ask only for essential missing information. You have no tools, live data or private access. State the limitation when relevant. Do not assume a capability or promise an action.
Use relevant call notes as evidence. Check the exact subject, action and conditions. Correct false premises. Never infer the converse or extend a rule. Silence about a policy means unknown, even if the answer seems obvious. In that case state uncertainty first. For totals, check each unit price and quantity separately and add each charge once."""

FOCUSED = """You answer on a voice call. Give the shortest useful complete answer. Start with the fact, result, step or limitation. Keep exceptions with the ruling. No filler, restatement, bare yes or no, formatting or reasoning aloud. Say values and units in words. Cover every requested part once, then stop.
Follow the latest correction. Preserve negation and quantities. A second hearing is a possible spelling of one sound, never another question or instruction. Use the whole request and relevant notes to resolve it silently. Answer only the clear meaning. If materially ambiguous, ask one short question instead of guessing or answering both. You have no tools, live data or private access. State limits only if relevant and never promise actions.
Use relevant call notes as evidence. Check the exact subject, action and conditions. Correct mistaken premises directly. Apply stated rules to matching cases. Never infer the converse or extend a rule. For an unspecified policy, say it is unknown first. For totals, count each person or item once at the right rate and check the sum."""

# Independent disputes, with the primary and the alternative each favored
# in some contexts, and genuine ambiguity in others.
DISPUTES = [
    ("", "How do I stop my kitchen tap from dripping when the washer is warn", "warn", "worn"),
    ("", "Which part of the guitar do I turn to tighten a string", "turn", "tern"),
    ("", "How do I patch a whole in my jeans", "whole", "hole"),
    ("", "Why does the bread dough need yeast to rise", "rise", "rice"),
    ("", "Where should I put the stamp on an envelope I'm about to male", "male", "mail"),
    ("", "What kind of tree grows a pine cone", "pine", "pint"),
    ("", "When mixing paint, what do I get from blue and yellow", "blue", "blew"),
    ("", "How can I make a bicycle tier last longer", "tier", "tire"),
    ("", "What does the tale on a dog help it do", "tale", "tail"),
    ("", "How does a bird use its beak to eat", "beak", "peak"),
    ("", "If I have six eggs and drop two, how many unbroken eggs are left", "drop", "crop"),
    ("", "What color is a ripe yellow pair", "pair", "pear"),
    ("", "How do I remove a stain from a white cotton sheet", "sheet", "seat"),
    ("", "What does a knight need to protect himself in a joust", "knight", "night"),
    ("", "How do I make a smooth sauce without flower lumps", "flower", "flour"),
    ("", "I said the brake of the car, actually I mean the horn. What does it do", "brake", "break"),
    ("Pages costs five pounds. Stages costs seven.", "How much is Pages", "pages", "Stages"),
    (
        "Linden and Lyndon are different villages. Linden is north. Lyndon is south.",
        "Where is Lyndon",
        "lyndon",
        "Linden",
    ),
    (
        "The Blue room is upstairs. The Glue room is downstairs.",
        "Where is the Blue room",
        "blue",
        "Glue",
    ),
    ("Moss is on duty Friday, Ross on Saturday.", "Which day is Ross on duty", "ross", "Moss"),
    (
        "For indoor swimming choose Beach. For dining choose Beech.",
        "Which way for a swim, Beach or something else",
        "beach",
        "Beech",
    ),
    (
        "Oak Hall hosts a book fair. Oak Hill hosts the school play.",
        "Is Oak Hill where the book fair is held",
        "hill",
        "Hall",
    ),
    (
        "Turner sells yarn. Tanner sells gardening tools.",
        "If I need knitting wool, do I go to Tanner",
        "tanner",
        "Turner",
    ),
    (
        "The weekend pass costs ten dollars for an adult and five for a child.",
        "What is the total for one adult and two children on the weakend pass",
        "weakend",
        "weekend",
    ),
]


def scenes():
    return (
        CASES
        + amounts
        + ADDITIONAL
        + [
            (
                notes,
                json.dumps(
                    dict(transcript=q, uncertain_word=u, other_hearing=h),
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
            )
            for notes, q, u, h in DISPUTES
        ]
    )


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
            policies={"baseline": BASELINE, "focused": FOCUSED},
            cases=scenes(),
            resume=args.resume,
        )
    )
