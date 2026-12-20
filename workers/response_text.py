"""Cross-check streamed voice answers against any text the provider finalizes."""

from workers.voice_streams import ProviderFault, response_identity


def _require(ok):
    if not ok:
        raise ProviderFault("inconsistent response text")


class ResponseText:
    """Keep one instance per request. No waiting, replacement text or retries."""

    def __init__(self, expected_model=None):
        self.expected_model = expected_model
        self.completed = False
        self.deltas = []
        self.parts = {}
        self.ids = {}
        self.indices = {}
        self.response_id = None
        self.closed = set()
        self.closed_items = set()
        self.item_offset = 0
        self.indexed = True
        self.offset = 0
        self.last = None

    def _identify(self, index, item_id):
        if index is not None and item_id is not None:
            _require(type(index) is int and index >= 0 and isinstance(item_id, str))
            _require(self.ids.setdefault(index, item_id) == item_id)
            _require(self.indices.setdefault(item_id, index) == index)

    def _finish(self, key, text):
        _require(isinstance(text, str))
        if self.parts and (None in key or not self.indexed):
            # A partial coordinate can identify exactly one observed part.
            # Never silently drop a completion or ignore an explicit mismatch.
            matches = [
                part
                for part in self.parts
                if all(a is None or b is None or a == b for a, b in zip(key, part, strict=True))
            ]
            _require(len(matches) == 1)
            if self.indexed:
                key = matches[0]
        if self.indexed and None not in key:
            _require(text == "".join(self.parts.get(key, ())))
            self.closed.add(key)
        else:
            _require(len(self.parts) <= 1)
            # Compact streams may omit coordinates. Do not guess among parts.
            if len(self.deltas) == self.offset and text == self.last:
                return
            _require(text == "".join(self.deltas[self.offset :]))
            self.offset = len(self.deltas)
            self.last = text

    def _message(self, index, item, *, done):
        _require(isinstance(item, dict))
        if item.get("type") != "message":
            return ""
        self._identify(index, item.get("id"))
        _require(item.get("role", "assistant") == "assistant" and item.get("phase") != "commentary")
        _require(not done or item.get("status", "completed") == "completed")
        parts = item.get("content", [])
        _require(isinstance(parts, list))
        output = []
        for i, part in enumerate(parts):
            _require(isinstance(part, dict) and part.get("type") != "refusal")
            if done and part.get("type") == "output_text":
                text = part.get("text")
                _require(isinstance(text, str))
                if self.indexed and index is not None:
                    self._finish((index, i), text)
                output.append(text)
        value = "".join(output)
        if done and self.indexed and index is not None:
            _require(
                value
                == "".join(t for key, chunks in self.parts.items() if key[0] == index for t in chunks)
            )
        return value

    def observe(self, event):
        _require(not self.completed)
        kind = event["type"]
        uid = response_identity(event)
        if uid is not None:
            _require(self.response_id in (None, uid))
            self.response_id = uid
        index, pos = event.get("output_index"), event.get("content_index")
        self._identify(index, event.get("item_id"))
        key = index, pos
        _require(pos is None or (type(pos) is int and pos >= 0))
        _require(index is None or (type(index) is int and index >= 0))
        if kind == "response.output_text.delta":
            text = event.get("delta")
            _require(isinstance(text, str))
            if text:
                _require(index not in self.closed_items and key not in self.closed)
                self.indexed &= None not in key
                self.deltas.append(text)
                self.parts.setdefault(key, []).append(text)
        elif kind == "response.output_text.done":
            self._finish(key, event.get("text"))
        elif kind in {"response.refusal.delta", "response.refusal.done"}:
            raise ProviderFault("response refused")
        elif kind in {"response.content_part.added", "response.content_part.done"}:
            part = event.get("part")
            _require(isinstance(part, dict) and part.get("type") != "refusal")
            if kind == "response.content_part.done" and part.get("type") == "output_text":
                self._finish(key, part.get("text"))
        elif kind in {"response.output_item.added", "response.output_item.done"}:
            item = event.get("item")
            done = kind == "response.output_item.done"
            value = self._message(index, item, done=done)
            if done and item.get("type") == "message":
                if index is not None:
                    self.closed_items.add(index)
                if not self.indexed or index is None:
                    _require(value == "".join(self.deltas[self.item_offset :]))
                self.item_offset = len(self.deltas)
        elif kind == "response.completed":
            response = event.get("response", {})
            _require(isinstance(response, dict))
            _require(response.get("status", "completed") == "completed")
            _require(response.get("error") is None and response.get("incomplete_details") is None)
            if self.expected_model is not None and "model" in response:
                _require(response["model"] == self.expected_model)
            if "output_text" in response:
                _require(response["output_text"] == "".join(self.deltas))
            if "output" in response:
                items = response["output"]
                _require(isinstance(items, list))
                text = "".join(self._message(i, item, done=True) for i, item in enumerate(items))
                _require(text == "".join(self.deltas))
            self.completed = True
