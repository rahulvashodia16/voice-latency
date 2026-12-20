"""Separate matched text-only arithmetic screen. Usage requires explicit --paid."""

import argparse
import asyncio
from pathlib import Path

from bench.arithmetic import GUIDE, render
from bench.reply_policy import run
from workers.answer import POLICY

CASES = [
    (
        "A mat costs seventeen euros. Each shipment costs three euros.",
        "What do four mats in one shipment cost?",
    ),
    (
        "Entry costs thirteen dollars per visitor. A map is two dollars.",
        "Total for four visitors and one map?",
    ),
    (
        "A room costs ninety pounds a night with a single cleaning charge of fifteen pounds.",
        "How much for three nights?",
    ),
    (
        "Coffee is two pounds fifty. One biscuit costs ninety pence.",
        "Three coffees and two biscuits cost how much?",
    ),
    (
        "Each postcard costs sixty cents. A stamp costs one dollar.",
        "How much are five cards and three stamps?",
    ),
    (
        "The lift can carry two hundred kilograms.",
        "We have four crates of forty-six kilos each. How much capacity is left?",
    ),
    (
        "The package costs twenty dollars per person. There is a five-dollar group discount.",
        "Seven people in my group. How much do we pay?",
    ),
    ("A box holds twelve items.", "I have seven boxes, sorry, six. How many items will fit now?"),
    ("", "How many seconds are there in four and a half minutes?"),
    ("", "What's seventeen times twenty-three minus sixty?"),
    ("", "If I walk two point seven kilometers each day for five days, what's the distance?"),
    ("", "The total is eighty-four. Split it equally among seven people."),
    ("", "What is twelve and a half percent of ninety-six?"),
    ("", "How many full trays of eight can I fill with fifty-five rolls, and how many are left over?"),
    ("", "I buy six pens at one euro forty each and pay with a ten euro note. What's my change?"),
    ("", "A machine does four hundred jobs an hour. How many will it finish in fifteen minutes?"),
    ("", "If I had fifty coins and spent seven, then another eight, how many are left?"),
    ("", "I need three of the packs and two extra batteries. How much will that cost?"),
]


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    cli.add_argument("--paid", action="store_true")
    args = cli.parse_args()
    asyncio.run(
        run(
            args.out,
            args.paid,
            cases=CASES,
            policies={"plain": POLICY, "expression": POLICY + GUIDE},
            transform=render,
        )
    )
