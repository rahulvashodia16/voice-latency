import pytest

from bench.decoder_report import pair, policy, report


def arm(t, n, d):
    return dict(
        turn=n,
        reference="Ice cubes",
        source="demo/manifest",
        codec="pcm",
        seconds=1,
        sha256=str(d) + str(n),
        dither=d,
        model="test",
        text=t,
    )


def test_conditional_policy_cannot_look_at_reference():
    samples = [
        arm("", 1, 0),
        arm("ice cubes", 1, 8),
        arm("ice cubes", 2, 0),
        arm("", 2, 8),
        arm("ice", 3, 0),
        arm("ice cubes", 3, 8),
    ]
    rows = {r["policy"]: r for r in report(pair(samples))}
    assert rows["raw"]["exact"] == 1
    assert (rows["dither"]["exact"], rows["dither"]["lost"], rows["dither"]["gained"]) == (2, 1, 2)
    assert rows["retry_empty"]["decodes"] == 4
    assert rows["retry_empty"]["gained"] == 1
    assert rows["retry_empty"]["exact"] == 2
    assert rows["retry_empty"]["edits"] == 1
    assert policy("ice", "ice cubes", "retry_empty") == ("ice", 1)


def test_reject_incomplete_and_unpaired():
    a, b = arm("ice", 1, 0), arm("Ice cubes", 1, 8)
    for rows in ([a], [a, a, b], [a, dict(b, reference="Other")], [a, dict(b, sha256=a["sha256"])]):
        with pytest.raises(ValueError):
            list(pair(rows))
