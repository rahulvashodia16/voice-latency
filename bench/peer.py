"""Python LiveKit caller used for the phone gateway and connection tests."""

import asyncio

from livekit import rtc


class Peer:
    def __init__(self, info, rate=16000):
        self.room = rtc.Room()
        self.info = info
        self.source = rtc.AudioSource(rate, 1, queue_size_ms=40)
        self.rate = rate
        self.subscribed = asyncio.Event()
        self.stream = None

    async def __aenter__(self):
        @self.room.on("track_subscribed")
        def on_track(track, publication, participant):
            if track.kind == rtc.TrackKind.KIND_AUDIO:
                self.stream = rtc.AudioStream(
                    track, sample_rate=self.rate, num_channels=1, frame_size_ms=20
                )
                self.subscribed.set()

        try:
            await self.room.connect(self.info["url"], self.info["token"])
            track = rtc.LocalAudioTrack.create_audio_track("caller", self.source)
            await self.room.local_participant.publish_track(
                track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE, dtx=False)
            )
            await asyncio.wait_for(self.subscribed.wait(), 5)
            return self
        except BaseException:
            await self.__aexit__(None, None, None)
            raise

    async def put(self, pcm):
        await self.source.capture_frame(rtc.AudioFrame(pcm, self.rate, 1, len(pcm) // 2))

    async def __aexit__(self, *args):
        if self.stream:
            await self.stream.aclose()
        await self.room.disconnect()
        await self.source.aclose()
