import pytest
from livekit import rtc

from workers.common import observe_output


@pytest.mark.asyncio
async def test_output_probe_measures_first_accepted_voice_and_detaches(monkeypatch):
    import struct
    from types import SimpleNamespace

    events = []
    submitted = []

    async def forward(self, frame):
        if frame.data[0] == 1500:
            raise RuntimeError("disconnected")
        submitted.append(frame.data[0])

    def packet(value):
        return rtc.AudioFrame(struct.pack("<h", value) * 160, 16000, 1, 160)

    monkeypatch.setattr(rtc.AudioSource, "capture_frame", forward)
    source = SimpleNamespace(queued_duration=0.014)
    trace = SimpleNamespace(log=lambda kind, **fields: events.append((kind, fields)))
    with observe_output(trace):
        await rtc.AudioSource.capture_frame(source, packet(2))
        with pytest.raises(RuntimeError):
            await rtc.AudioSource.capture_frame(source, packet(1500))
        assert not events
        await rtc.AudioSource.capture_frame(source, packet(-1450))
        await rtc.AudioSource.capture_frame(source, packet(1600))
    assert submitted == [2, -1450, 1600]
    assert len(events) == 1 and events[0][0] == "output_accepted"
    assert events[0][1]["queued_ms"] == 14 and events[0][1]["submitted_ns"] > 0
    assert rtc.AudioSource.capture_frame is forward
