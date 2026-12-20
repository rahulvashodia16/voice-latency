"""Exercise simultaneous isolated calls through the loopback browser interface.

Caller input supplies one context-dependent question. Assign distinct street
names as ordinary call notes. Nothing in the controller knows the question,
expected text, challenge order or the caller's clock. Review the returned
audio separately. A recovery call follows a deliberate page loss.
"""

import argparse
import asyncio
import base64
import json
import os
import random
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import soundfile as sf
from playwright.async_api import async_playwright

from bench.device import MIC, RATE, HostSampler, read_inputs, score
from bench.trial import Journal, freeze, sha
from control.app import configure
from control.pool import CloudPool
from control.rooms import HEARTBEAT_SECONDS, child_env
from control.site import Site
from workers.common import PREVIEW_ASR


def switches(arm):
    if arm not in ("text", "combined"):
        raise ValueError("Choose a paired intervention")
    return dict(native_end=arm == "text", text_only=arm == "text", confirmed_only=False, max_drafts=None)


def shared_pool(args):
    preview = getattr(args, "preview_asr", None)
    if preview and args.strategy not in {"assisted", "local-voice"}:
        raise ValueError("Choose an assisted recognizer")
    options = switches(getattr(args, "arm", "combined"))
    pool = CloudPool(2, strategy=args.strategy, preview_asr=preview)
    for lab in pool.slots:
        lab.experiment = options.copy()
    return pool


def scenarios(args):
    scenario, clips = read_inputs(args.input, RATE)
    if len(clips) != 1 or scenario.get("notes") or scenario["turns"][0].get("notes"):
        raise ValueError("Supply one isolated microphone recording without call notes")
    street = random.Random(args.seed).sample(
        ["Orchard", "Hawthorn", "Victoria", "Lake", "Water", "Sunset", "Green", "Walnut"], 3
    )
    for label, worker, name in zip(
        ("first", "second", "reused"), ("livekit", "pipecat", "livekit"), street, strict=True
    ):
        root = args.out / label
        root.mkdir()
        body = dict(scenario, notes=f"The caller's meeting is on {name} Street.")
        turn = body["turns"][0].copy()
        item = args.input.parent / turn["file"]
        (root / item.name).write_bytes(item.read_bytes())
        manifest = root / "input.json"
        manifest.write_text(json.dumps(body, indent=2) + "\n")
        config = argparse.Namespace(
            out=root,
            input=manifest,
            strategy=args.strategy,
            worker=[worker],
            eagerness="high",
            pcm=True,
            sip=False,
            separate=False,
            only=None,
            resume=False,
            short_buffer=False,
            seed=args.seed,
            preview_asr=getattr(args, "preview_asr", None),
            **switches(getattr(args, "arm", "combined")),
        )
        yield Attempt(config, turn, body["notes"], clips[0], Journal(config, body))


@dataclass
class Attempt:
    config: argparse.Namespace
    turn: dict
    notes: str
    clip: object
    journal: Journal | None
    page: object = None
    room: str = ""

    @property
    def worker(self):
        return self.config.worker[0]

    async def start(self, browser, site, pool):
        if self.journal:
            self.journal.begin(self.worker)
        self.page = page = await browser.new_page()
        await page.goto(site.url)
        await page.select_option("#worker", self.worker)
        await page.select_option("#setting", self.config.eagerness)
        await page.fill("#notes", self.notes)
        await page.evaluate(MIC)
        async with page.expect_response(site.url + "/api/start", timeout=90000) as pending:
            await page.click("#call")
        response = await pending.value
        if response.status != 200:
            raise RuntimeError(f"Start failed ({response.status})")
        self.room = (await response.json())["room"]
        self.lab = pool.for_room(self.room)
        self.events = self.lab.active.events
        await page.wait_for_function(
            "document.querySelector('#phase').textContent==='Listening'", timeout=60000
        )

    async def inject(self):
        payload = base64.b64encode(self.clip.astype("<f4").tobytes()).decode()
        self.turn["ns"] = time.monotonic_ns()
        return await self.page.evaluate("x=>ask(x)", payload)

    async def record(self, browser):
        page = self.page
        before = await page.evaluate("inboundStats()")
        start = await self.inject()
        end = start + len(self.clip)
        await page.wait_for_function(
            """end => framesSeen>end && (last>end ? framesSeen-last>72000 : framesSeen-end>576000)
               || document.querySelector('#call').textContent==='Start call'""",
            arg=end,
            timeout=90000,
        )
        if await page.inner_text("#call") == "Start call":
            self.journal.mark(
                "lost_connection",
                tail=[
                    {
                        k: e[k]
                        for k in (
                            "event",
                            "kind",
                            "detail",
                            "ns",
                            "quiet_ms",
                            "location",
                            "expected",
                            "actual",
                        )
                        if k in e
                    }
                    for e in self.events[-35:]
                ],
            )
            raise RuntimeError("Lost connection")
        after = await page.evaluate("inboundStats()")
        await page.click("#call")
        await page.wait_for_function("document.querySelector('#call').textContent==='Start call'")
        with tempfile.TemporaryDirectory() as tmp:
            async with page.expect_download() as saved:
                await page.click("#save")
            file = Path(tmp) / "recording.wav"
            await (await saved.value).save_as(file)
            data, rate = sf.read(file, dtype="int16")
        if rate != RATE or len(data) != await page.evaluate("framesSeen"):
            raise ValueError("Recorder length mismatch")
        gaps = await page.evaluate("gaps")
        score(data, rate, [self.turn], [self.clip], [start], gaps)
        variant = dict(
            cloud=True,
            strategy=self.config.strategy,
            pcm=True,
            answer_profile=self.lab.answer_profile,
            preview_asr=self.lab.preview_asr,
            experiment=self.lab.experiment,
        )
        stats = dict(
            gaps=gaps,
            chromium=browser.version,
            inbound=[before, after],
            callback_delays=await page.evaluate("callbackDelays"),
        )
        output = self.config.out / f"{self.worker}.json"
        sf.write(output.with_suffix(".flac"), data, rate, subtype="PCM_16")
        call = dict(
            worker=self.worker,
            rate=rate,
            eagerness=self.config.eagerness,
            variant=variant,
            notes=self.notes,
            network=stats,
            turns=[self.turn],
            offsets=[start],
            events=self.events,
            recording_sha256=sha(output.with_suffix(".flac")),
        )
        output.write_text(json.dumps(call, indent=2) + "\n")
        self.journal.saved(output)
        if freeze(self.config, json.loads(self.config.input.read_text())) != json.loads(
            (self.journal.path / "plan.json").read_text()
        ):
            self.journal.mark("inputs_changed")
            raise RuntimeError("Source changed during isolation check")
        self.journal.mark("finished")
        return self.turn["ms"]


async def post(page, endpoint, body):
    return await page.evaluate(
        """async ([endpoint,body]) => {
          const r=await fetch(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},
            body:JSON.stringify(body)})
          return {status:r.status, retry:r.headers.get('retry-after')}
        }""",
        [endpoint, body],
    )


async def both(*tasks):
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            raise result
    return results


def pending_sends(events):
    """Only acknowledge post-write requests whose permits have not ended."""
    live = {}
    for event in events:
        if event["event"] == "provider_sent" and event["provider"] == "openai":
            live[event["permit"]] = event["ns"]
        elif event["event"] == "permit_end":
            live.pop(event["permit"], None)
    return live


async def exercise(args, results, attempts):
    first, second, reused = attempts
    site = Site()
    pool = shared_pool(args)
    configure(site, pool)
    async with pool, site, async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM_PATH"),
            env=child_env(),
            args=[
                "--mute-audio",
                "--use-fake-device-for-media-stream",
                "--autoplay-policy=no-user-gesture-required",
            ],
        )
        try:
            await both(*(a.start(browser, site, pool) for a in attempts[:2]))
            if first.lab is second.lab or first.room == second.room or pool.available:
                raise RuntimeError("Call isolation failed")
            results["overflow"] = await post(
                first.page,
                "/api/start",
                dict(worker="livekit", condition="live", eagerness="high", clip="mic"),
            )
            if results["overflow"] != {"status": 429, "retry": "2"}:
                raise RuntimeError("Overflow was not refused")
            await asyncio.sleep(0.8)
            with HostSampler() as monitor:
                results["pair_ms"] = await both(first.record(browser), second.record(browser))
            results["pair_controller"] = monitor
            results["launch_skew_ms"] = abs(first.turn["ns"] - second.turn["ns"]) / 1e6
            results["free_after_pair"] = pool.available
            if pool.available != 2:
                raise RuntimeError("Sessions not reclaimed")

            # Intentional disconnect during a separate in-flight request.
            # A page close may send a stop beacon. The heartbeat watchdog
            # remains responsible for loss without a beacon.
            extra = Attempt(first.config, first.turn.copy(), first.notes, first.clip, None)
            results["drop_started"] = dict(worker=extra.worker, stamp_ns=time.time_ns())
            await extra.start(browser, site, pool)
            await asyncio.sleep(0.7)
            await extra.inject()
            async with asyncio.timeout(20):
                while not (submitted := pending_sends(extra.events)):
                    await asyncio.sleep(0.002)
            drop = time.monotonic()
            results["in_flight"] = [{"permit": slot, "sent_ns": ns} for slot, ns in submitted.items()]
            results["drop_ns"] = time.monotonic_ns()
            results["at_drop"] = [e["event"] for e in extra.events[-4:]]
            await extra.page.close()
            async with asyncio.timeout(HEARTBEAT_SECONDS + 15):
                while pool.available < 2:
                    await asyncio.sleep(0.1)
            results["release_ms"] = round((time.monotonic() - drop) * 1000, 1)
            results["released_by"] = extra.lab.active_info.get("reason", "stop")
            results["cleanup"] = [
                {k: e[k] for k in ("event", "ns", "permit", "provider", "certain", "micros") if k in e}
                for e in extra.events
                if e["event"]
                in {"reservations", "permit_end", "settlement_failed", "done", "error", "failure"}
            ]
            ended = {e["permit"] for e in results["cleanup"] if e["event"] == "permit_end"}
            results["pending_closed"] = set(submitted).issubset(ended)
            if not results["pending_closed"] or not any(
                e["event"] == "done" for e in results["cleanup"]
            ):
                raise RuntimeError("Slot released before submitted work was retired")
            await reused.start(browser, site, pool)
            if reused.lab is not extra.lab or reused.room == extra.room:
                raise RuntimeError("Did not exercise fresh session on same slot")
            results["stale_stop"] = await post(
                reused.page, "/api/session", dict(action="stop", room=extra.room)
            )
            if results["stale_stop"]["status"] != 410 or not reused.lab.active:
                raise RuntimeError("A previous session still had control")
            await asyncio.sleep(0.7)
            results["reused_ms"] = await reused.record(browser)
            results["free_final"] = pool.available
            if pool.available != 2:
                raise RuntimeError("Recovery session was not reclaimed")
        finally:
            await browser.close()


async def main(args):
    if not args.paid:
        raise ValueError("This probe makes four metered calls. Use --paid")
    args.out.mkdir(parents=True)
    attempts = list(scenarios(args))
    results = dict(
        start=time.time_ns(),
        seed=args.seed,
        strategy=args.strategy,
        arm=args.arm,
        preview_asr=args.preview_asr,
        experiment=switches(args.arm),
        load=os.getloadavg(),
        capacity=2,
        offers=["first", "second", "reused"],
        faults=["page_loss"],
        concurrent=2,
        driver_sha=sha(Path(__file__)),
    )
    summary = args.out / "result.json"
    summary.write_text(json.dumps(results, indent=2))
    try:
        await exercise(args, results, attempts)
    except BaseException as exc:
        for attempt in attempts:
            if attempt.journal.label:
                attempt.journal.failed(exc)
        results["failure"] = type(exc).__name__
        raise
    finally:
        results["stop"] = time.time_ns()
        results["load_after"] = os.getloadavg()
        summary.write_text(json.dumps(results, indent=2) + "\n")
        print(results, flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("input", type=Path)
    cli.add_argument("out", type=Path)
    cli.add_argument(
        "--strategy", choices=["adaptive", "assisted", "local-voice", "hybrid"], default="adaptive"
    )
    cli.add_argument("--arm", choices=("text", "combined"), default="combined")
    cli.add_argument("--preview-asr", choices=PREVIEW_ASR)
    cli.add_argument("--seed", type=int, default=28636)
    cli.add_argument("--paid", action="store_true")
    asyncio.run(main(cli.parse_args()))
