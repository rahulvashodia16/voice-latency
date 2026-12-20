"""Exercise the pinned adapters in their own Python environments without providers."""

import asyncio
import sys
from unittest.mock import AsyncMock, patch

from workers.common import SENTENCE_GRACE


async def livekit():
    from workers.livekit.agent import LiveSentences

    tokenizer = LiveSentences(min_sentence_len=1, retain_format=True)
    stream = tokenizer.stream()
    stream.push_text("Kyoto is in Japan.")
    # Upstream is still open, including when the usage event is delayed.
    first = await asyncio.wait_for(anext(stream), 1)
    assert first.token.strip() == "Kyoto is in Japan."
    stream.push_text("The fare is 5.")
    stream.push_text("25 dollars.")
    stream.end_input()
    assert [part.token.strip() async for part in stream] == ["The fare is 5.25 dollars."]
    interrupted = tokenizer.stream()
    interrupted.push_text("Canceled.")
    await interrupted.aclose()
    await asyncio.sleep(SENTENCE_GRACE * 2)
    assert not [part async for part in interrupted]


async def pipecat():
    from workers.pipecat.agent import TTS_MODEL, VOICE, ElevenLabsTTSService, F, LiveSpeech

    voice = LiveSpeech(api_key="test", settings=LiveSpeech.Settings(model=TTS_MODEL, voice=VOICE))
    voice.create_task = asyncio.create_task
    queue = asyncio.Queue()
    voice.queue_frame = queue.put
    voice._handle_aggregated_text = AsyncMock()
    voice.stop_text_aggregation_metrics = AsyncMock()
    # Keep the SDK text aggregator, leaving the transport and synthesis socket disconnected.
    with patch.object(ElevenLabsTTSService, "process_frame", new_callable=AsyncMock):
        sentence = F.LLMTextFrame("Kyoto is in Japan.")
        await voice.process_frame(sentence, None)
        await voice._handle_text(sentence)
        marker = await asyncio.wait_for(queue.get(), 1)
        await voice.process_frame(marker, None)
        await voice.process_frame(marker, None)
        assert voice._handle_aggregated_text.await_count == 1
        assert voice._handle_aggregated_text.await_args.args[0].text.strip() == sentence.text
        assert await voice._text_aggregator.flush() is None
        await voice.process_frame(sentence, None)
        await voice._handle_text(sentence)
        stale = await asyncio.wait_for(queue.get(), 1)
        await voice.process_frame(F.InterruptionFrame(), None)
        await voice.process_frame(stale, None)
        assert voice._handle_aggregated_text.await_count == 1


if __name__ == "__main__":
    asyncio.run({"livekit": livekit, "pipecat": pipecat}[sys.argv[1]]())
