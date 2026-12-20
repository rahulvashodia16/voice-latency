from unittest.mock import MagicMock, patch

import pytest

from bench.device import HostSampler


def test_load_and_loop_slips_are_diagnostic_and_no_spinning():
    loop = MagicMock()
    loop.time.side_effect = [0.0, 0.25, 2.5, 2.6]
    with patch("bench.device.asyncio.get_running_loop", return_value=loop):
        probe = HostSampler()
        with probe as metrics:
            probe._sample()
            probe._sample()
    assert metrics["peak_delay_ms"] == 2000
    assert metrics["callbacks"] == 2 and metrics["over_20ms"] == 1
    assert [p[0] for p in metrics["load"]] == [0, 2.5, 2.6]
    assert [c.args[0] for c in loop.call_at.call_args_list] == [0.25, 0.5, 2.75]
    loop.call_at.return_value.cancel.assert_called_once()


def test_final_starvation_and_original_error_are_preserved():
    loop = MagicMock()
    loop.time.side_effect = [0, 2.5]
    with patch("bench.device.asyncio.get_running_loop", return_value=loop), pytest.raises(TimeoutError):
        with HostSampler() as stats:
            raise TimeoutError
    assert stats["peak_delay_ms"] == 2250
    assert stats["over_20ms"] == 1
    loop.call_at.return_value.cancel.assert_called_once()
