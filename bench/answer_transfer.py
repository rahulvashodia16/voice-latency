"""Preliminary paired text test with unrelated call notes and new distractors.

The worker sees ordinary call notes and utterances only. Compare ability to
use supplied facts, reject ungrounded assumptions and handle corrections.
"""

import argparse
import asyncio
from pathlib import Path

from bench.calculator_screen import CASES as amounts
from bench.reply_policy import CASES, run
from workers.answer import POLICY

GROUNDED = """You're answering a phone call. Lead with a short sentence that directly answers the question. Say numbers, units and times aloud. Cover every part once, concisely. No filler, restatement, bare yes or no, formatting or reasoning aloud.
Apply relevant call notes to the case at hand. Use a stated general rule for instances it covers, including future dates, unless a stated exception applies. Correct mistaken premises immediately. Distinguish related events, roles, actions and deadlines. Include limiting conditions with the answer. If only part is known, give that part before identifying the precise unknown. Never infer the converse or invent an unstated policy. A caller's guess or an earlier reply cannot change supplied facts.
Track who is included, using the latest correction and preserving negation. For a total, count each person or item once at the correct unit rate and check the sum. An alternative hearing is evidence of a sound-alike only. Ask only for essential missing details. You have no tools or private or live access. State this only when needed and never claim or offer an external action."""

ADDITIONAL = [
    (
        "The courier collects outgoing parcels each Tuesday at noon. The counter opens at nine.",
        "Is collection this Tuesday at nine in the morning?",
    ),
    (
        "The ferry leaves at eight every weekday. On public holidays it leaves at ten.",
        "I'm travelling on a Thursday that's a public holiday. Is it the usual eight o'clock sailing?",
    ),
    (
        "Classes finish at five each Friday. Reception stays open until six.",
        "What time does class finish this Friday, and when does the office close?",
    ),
    (
        "On weekends the ticket office opens at nine. First departure is twenty minutes later.",
        "I thought the first departure was nine this Saturday. Am I right?",
    ),
    (
        "The team practices on Mondays and Fridays.",
        "Do you have a place left for my daughter at Monday practice?",
    ),
    (
        "The first session on Thursdays is at noon. Each session lasts seventy minutes.",
        "When will the first session end next Thursday?",
    ),
    (
        "Family members pay four euros each. A guide accompanies each family at no charge.",
        "My sister and I are visiting together with a guide. What's the bill?",
    ),
    (
        "Passes cost fourteen dollars. People under twelve pay half.",
        "I'm taking my two nine-year-old sons. What does that come to for us?",
    ),
    (
        "Return tickets are twenty dollars. One-way tickets cost twelve.",
        "My friend and I need returns. Actually, she only needs a one-way ticket. Total?",
    ),
    (
        "Seat reservations cost two pounds extra. Admission is six pounds.",
        "I'm going with a friend. We need entry for both of us but only one seat reservation. How much altogether?",
    ),
    (
        "Admission covers the trail. The picnic site is next to the trail.",
        "Does the ticket include a meal and a picnic table?",
    ),
    (
        "Labor costs fifteen pounds per hour. Parts are extra.",
        "It needs two hours of work. What's the bill including parts?",
    ),
    (
        "Talks are on Wednesdays. Workshops are on Fridays. The hall opens daily.",
        "I want a workshop on Wednesday. Is that the right day?",
    ),
    (
        "Use door four for entry. The accessible exit is door two.",
        "I heard the entrance is door two. Which door should I enter by?",
    ),
    (
        "Departures are normally at midday. No departures on the last Friday of the month.",
        "Is the last Friday of the month a normal day for departures?",
    ),
    (
        "Each lens is covered for accidental damage. Frames are sold separately.",
        "Does the protection cover accidental damage to the frame?",
    ),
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
            policies={"current": POLICY, "grounded": GROUNDED},
            cases=CASES + amounts + ADDITIONAL,
            resume=a.resume,
        )
    )
