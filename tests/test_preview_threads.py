from collections import Counter

import pytest

from bench.preview_threads import schedule
from workers.recognize import WAIT_MS, confirmation_delay


@pytest.mark.parametrize("change_context", [False, True])
def test_reverses_the_comparison_and_preserves_every_turn(change_context):
    blocks = schedule(7, change_context)
    assert len(blocks) == 4
    assert blocks[0]["order"] == blocks[1]["order"] == list(range(7))
    assert blocks[2]["order"] == blocks[3]["order"] == list(reversed(range(7)))
    for j in (0, 1):
        assert blocks[j]["threads"] == blocks[3 - j]["threads"]
        assert blocks[j].get("gap") == blocks[3 - j].get("gap")
    if change_context:
        assert {b["threads"] for b in blocks} == {1}
        assert Counter(b["gap"] for b in blocks) == {
            WAIT_MS["high"]: 2,
            confirmation_delay(None, "Statement."): 2,
        }
    else:
        assert Counter(b["threads"] for b in blocks) == {1: 2, 3: 2}
        assert not any("gap" in b for b in blocks)


def test_single_clip_is_not_a_comparison():
    with pytest.raises(ValueError):
        schedule(1)
