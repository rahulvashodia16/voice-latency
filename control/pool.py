"""Bounded loopback cloud sessions. Slots share LiveKit, never worker state."""

from contextlib import AsyncExitStack

from control.rooms import Lab


class NoCapacity(RuntimeError):
    pass


class CloudPool:
    paid = interactive = cloud = pcm = True
    local = False

    def __init__(self, capacity, *, strategy="overlap", isolated_input=False, preview_asr=None,
                 vocabulary=None):
        if type(capacity) is not int or capacity < 1:
            raise ValueError("A positive number of calls is required")
        self.cloud_strategy = strategy
        self.preview_asr = preview_asr
        self.slots = [
            Lab(paid=True, interactive=True, cloud=True, pcm=True, cloud_strategy=strategy,
                isolated_input=isolated_input, preview_asr=preview_asr, vocabulary=vocabulary)
            for _ in range(capacity)
        ]
        self._starting = set()
        self._live = False
        self._stack = AsyncExitStack()

    async def __aenter__(self):
        server = self.slots[0]
        try:
            await self._stack.enter_async_context(server)
            for slot in self.slots[1:]:
                # Non-owner labs share just the listener and token signer. They
                # close their own workers and ledgers before the server exits.
                slot.url, slot.key, slot.secret = server.url, server.key, server.secret
                self._stack.push_async_exit(slot)
            self._live = True
            return self
        except BaseException:
            for slot in self.slots:
                slot.budget.close()
            await self._stack.aclose()
            raise

    async def __aexit__(self, *exc):
        self._live = False
        await self._stack.__aexit__(*exc)

    def _free(self):
        return (
            slot
            for slot in self.slots
            if self._live and slot not in self._starting and not slot.active and not slot.lock.locked()
        )

    @property
    def available(self):
        return sum(1 for _ in self._free())

    async def start(self, **settings):
        slot = next(self._free(), None)
        if slot is None:
            raise NoCapacity("All voice sessions are busy. Try again shortly.")
        # No await between selection and reservation, including during cold boot.
        self._starting.add(slot)
        try:
            return await slot.start(**settings)
        finally:
            self._starting.remove(slot)

    def for_room(self, room):
        return next(
            (
                slot
                for slot in self.slots
                if slot not in self._starting and slot.active_info.get("session_id") == room
            ),
            None,
        )

    async def stop(self, room):
        slot = self.for_room(room)
        return await slot.stop(room) if slot else []
