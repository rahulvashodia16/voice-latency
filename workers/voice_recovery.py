"""One optional recovery of a silent, already authorized ElevenLabs opening.

Preserve the pending socket and its receipt. If two deliveries start, a single
consumer owns the winner for the entire phrase. Never splice one into another.
"""

import asyncio
import os
from contextlib import aclosing, asynccontextmanager

import aiohttp

from control.admission import Pressure
from workers.voice_output import Flash
from workers.voice_streams import ProviderFault

# Longer than the observed cold HTTP and warm socket starts. This timer never
# authorizes an answer. The selected draft has its own shorter retry window.
STALL_SECONDS = 0.8


def idle_until(channel, first):
    """Measure from a completed write, and exclude any later socket activity."""
    if (
        first.done()
        or channel.closed
        or not channel.reader
        or channel.reader.done()
        or channel.reader.cancelling()
    ):
        return None
    for lane in channel.pending.values():
        if (
            lane.owner is first
            and not lane.abandoned
            and lane.inbox.empty()
            and lane.submitted is not None
            and channel.last_received < lane.submitted
        ):
            return lane.submitted + STALL_SECONDS
    return None


def waiting(channel, first):
    due = idle_until(channel, first)
    return due is not None and asyncio.get_running_loop().time() >= due


async def standby(voice, text, first, eligible, claim):
    channel = voice.channel
    if channel.admission is None or not eligible() or not waiting(channel, first):
        return
    try:
        permit = channel.admission.request("elevenlabs", optional=True)
    except Pressure:
        voice.trace.log("speech_recovery_skipped", reason="capacity")
        return
    certain = True
    try:
        if not eligible() or not waiting(channel, first):
            return
        try:
            voice.meter.reserve("elevenlabs", (len(text) + 2) * 180, voice.model)
        except RuntimeError:
            voice.trace.log("speech_recovery_skipped", reason="budget")
            return
        # No yield between the final checks, reservation and claim.
        claim()
        voice.trace.log("synthesis_input", text=text, model=voice.model, transport="http")
        certain = False
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice.voice}/stream"
        async with channel.session.post(
            url,
            headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"]},
            json=dict(text=text + " ", model_id=voice.model, apply_text_normalization="on"),
            params={"output_format": "pcm_24000"},
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=6),
        ) as response:
            if response.status != 200 or response.content_type not in {
                "audio/pcm",
                "audio/x-pcm",
                "audio/raw",
                "application/octet-stream",
            }:
                raise ProviderFault("speech recovery rejected")
            voice.trace.log("provider_sent", provider="elevenlabs", permit=permit.row, optional=True)
            pending = bytearray()
            audible = False
            size = 0
            first_sent = False
            async for data in response.content.iter_any():
                size += len(data)
                if size > 24000 * 2 * 45:
                    raise ProviderFault("excess recovery audio")
                pending.extend(data)
                # Preserve split samples and the onset. Coalesce subsequent
                # tiny reads to keep the ordinary bounded PCM queue intact.
                if not audible:
                    end = len(pending) & ~1
                    audible = any(abs(x) > 140 for x in memoryview(pending)[:end].cast("h"))
                    if not audible:
                        if len(pending) > 386:
                            del pending[: end - 384]
                        continue
                if len(pending) >= (4096 if first_sent else 480):
                    cut = len(pending) & ~1
                    if cut:
                        output = bytes(pending[:cut])
                        del pending[:cut]
                        first_sent = True
                        yield output
            certain = True
            if len(pending) % 2 or not audible or not first_sent:
                raise ProviderFault("missing or truncated recovery audio")
            if pending:
                yield bytes(pending)
    except (aiohttp.ClientError, OSError, TimeoutError) as exc:
        raise ProviderFault("speech recovery transport") from exc
    finally:
        permit.finish(certain=certain)


async def first_block(stream):
    async for data in stream:
        if data:
            if len(data) % 2 or len(data) > 24000 * 2 * 45:
                raise ProviderFault("invalid PCM")
            return data
    raise ProviderFault("empty audio")


async def guard(channel, original, submitted, confirmation):
    # Private synthesis may begin before the acoustic hold completes. Start
    # the idle clock only after all four messages have actually been sent.
    await submitted.wait()
    await confirmation.wait()
    due = idle_until(channel, original)
    if due is not None:
        await asyncio.sleep(max(0, due - asyncio.get_running_loop().time()))


async def retire_standby(voice, stream, losing_tasks):
    # The socket's first packet must not wait for HTTP cleanup. Closing a
    # loser cannot fail the selected stream, including on a simultaneous tie.
    try:
        if losing_tasks:
            await asyncio.gather(*losing_tasks, return_exceptions=True)
        await stream.aclose()
    except Exception as exc:
        voice.trace.log("speech_recovery_cleanup", kind=type(exc).__name__)


async def competition(voice, text, primary, eligible, current, claim, launch, submitted, confirmation):
    original = launch(first_block(primary))
    watch = launch(guard(voice.channel, original, submitted, confirmation))
    backup = standby(voice, text, original, eligible, claim)
    candidates = {original: primary}
    cleanup = None
    try:
        await asyncio.wait([original, watch], return_when=asyncio.FIRST_COMPLETED)
        if not original.done() and eligible() and waiting(voice.channel, original):
            candidates[launch(first_block(backup))] = backup
        winner = None
        fault = None
        while winner is None and candidates:
            done, _ = await asyncio.wait(candidates, return_when=asyncio.FIRST_COMPLETED)
            for task in list(candidates):
                if task not in done:
                    continue
                source = candidates.pop(task)
                try:
                    block = task.result()
                except Exception as error:
                    if task is original:
                        fault = error
                    elif not isinstance(error, ProviderFault) or str(error) != "empty audio":
                        voice.trace.log("speech_recovery_error", kind=type(error).__name__)
                    continue
                if task is not original and not current():
                    await source.aclose()
                    continue
                winner = source
                break
        if winner is None:
            raise fault or ProviderFault("no speech")
        watch.cancel()
        for task in candidates:
            task.cancel()
        if winner is backup:
            if candidates:
                await asyncio.gather(*candidates, return_exceptions=True)
                candidates.clear()
            await primary.aclose()
            if not current():
                return
            voice.trace.log("speech_recovered", transport="http")
        else:
            cleanup = asyncio.create_task(retire_standby(voice, backup, tuple(candidates)))
            voice.channel.retire(cleanup)
            candidates.clear()
        yield block
        async for data in winner:
            yield data
    finally:
        watch.cancel()
        for task in candidates:
            task.cancel()
        await asyncio.gather(watch, *candidates, return_exceptions=True)
        if cleanup is None:
            await retire_standby(voice, backup, ())


@asynccontextmanager
async def delivery(voice, text, *, enabled, eligible, current, claim, live, launch, confirmation):
    if not enabled:
        # Interest can change while the socket is opening or another
        # request holds the writer lock, even without a backup.
        options = {"live": live} if isinstance(voice, Flash) else {}
        async with aclosing(voice.chunks(text, **options)) as stream:
            yield stream
        return
    submitted = asyncio.Event()
    stream = voice.chunks(text, submitted=submitted, live=live)
    async with (
        aclosing(stream),
        aclosing(
            competition(voice, text, stream, eligible, current, claim, launch, submitted, confirmation)
        ) as race,
    ):
        yield race
