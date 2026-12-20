from argparse import Namespace
from unittest.mock import patch

import pytest

from bench.concurrent import shared_pool, switches
from bench.paired import config


@pytest.mark.parametrize("arm", ["text", "combined"])
def test_labs_match_the_sequential_settings(tmp_path, arm):
    args = Namespace(
        strategy="assisted",
        preview_asr="v2-dither",
        arm=arm,
        out=tmp_path,
        input=tmp_path / "call.json",
        worker=["livekit", "pipecat"],
        seed=17,
        max_drafts=None,
        conversation=False,
        resume=False,
        sip=False,
        impairment=None,
        short_buffer=False,
        eagerness="high",
    )
    solo = config(args, arm)
    with patch("bench.concurrent.CloudPool") as factory:
        factory.return_value.slots = [Namespace(), Namespace()]
        labs = shared_pool(args).slots
        factory.assert_called_once_with(2, strategy=args.strategy, preview_asr=args.preview_asr)
    assert all(lab.experiment == {k: getattr(solo, k) for k in switches(arm)} for lab in labs)
    assert labs[0].experiment is not labs[1].experiment


def test_invalid_match():
    with pytest.raises(ValueError):
        switches("unknown")
    with pytest.raises(ValueError):
        shared_pool(Namespace(strategy="hybrid", preview_asr="v2-dither", arm="combined"))
