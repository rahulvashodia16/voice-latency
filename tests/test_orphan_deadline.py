"""The canceled request's timeout must not truncate a correction in flight."""

import pytest

from bench.orphan_deadline import CASES, replay


@pytest.mark.parametrize("case", CASES)
def test_orphan_deadline(case):
    row = replay(case)
    assert row["starts"] == {"old": 0.0, "correction": 11.75, "peer": 11.8, "fresh": 45.0}
    assert row["output"]["old"] == "" and row["status"]["old"] == "canceled"
    assert row["output"]["peer"] == "independent" and row["status"]["peer"] == "done"
    assert row["output"]["fresh"] == "fresh" and row["status"]["fresh"] == "done"
    assert row["after_cooldown"] == {"active": 0, "recent": 0}
    assert row["pending_after_cooldown"] == 0
    old_certain = case in {"early", "late_error", "late_done"}
    delivered = case in {"early", "silent", "pre_token", "late_error", "late_done"}
    assert row["permit_ends"] == [(1, old_certain), (2, delivered), (3, True), (4, True)]
    assert row["active_at_expiry"] == (2 if case == "early" else 3)
    assert row["pending_at_expiry"] == (0 if case == "ledger_error" else 1 if case == "early" else 2)
    assert row["active_after_reply"] == (0 if old_certain else 1 if delivered else 2)
    assert row["active_at_32"] == (2 if case == "both_silent" else 0)
    if old_certain:
        expected = "response.failed" if case == "late_error" else "response.completed"
        assert row["receipts"]["old"] == expected
    else:
        assert "old" not in row["receipts"]
    if delivered:
        assert row["output"]["correction"] == "Use east."
        assert row["status"]["correction"] == "done"
        assert row["receipts"]["correction"] == "response.completed"
        assert row["ends"]["correction"] == 12.05
    else:
        assert "correction" not in row["receipts"]
        assert row["output"]["correction"] == "Use "
        if case == "both_silent":
            assert row["ends"]["correction"] == 23.75
            assert row["status"]["correction"] == "provider timeout"
        elif case == "cancel":
            assert row["status"]["correction"] == "canceled"
        else:
            assert "lease" in row["status"]["correction"]
