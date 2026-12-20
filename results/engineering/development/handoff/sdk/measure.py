"""Export only the synthetic adapter probe results during the installed SDK tests.

Use the project interpreter at the root with MEDIA_TEST=1. The worker process
runs offline, in isolation. Test failures still stop the command with a nonzero
exit status. Keep the unredacted pytest log and failure traces local.
"""

import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path.cwd()))
from tests import test_voice_sdk  # noqa: E402

TESTS = [
    "tests/test_terminal_sdk.py",
    "tests/test_output_sdk.py",
    "tests/test_voice_sdk.py",
]
FILES = [
    *TESTS,
    "tests/terminal_sdk_probe.py",
    "tests/output_sdk_probe.py",
    "workers/assisted.py",
    "workers/adaptive.py",
    "workers/playout.py",
    "workers/voice_input.py",
    "workers/voice_streams.py",
    "workers/common.py",
    "workers/livekit/agent.py",
    "workers/pipecat/agent.py",
    "workers/livekit/local.py",
    "workers/pipecat/local.py",
    "workers/livekit/requirements.lock",
    "workers/pipecat/requirements.lock",
]


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main(path, args):
    old = test_voice_sdk.probe
    outcomes = {}
    probes = {}
    before = {file: digest(file) for file in FILES}

    def capture(tmp_path, worker, name):
        key = f"{worker}/{name}"
        if key in probes:
            raise AssertionError("repeating an adapter probe")
        record = probes[key] = {"returned": False}
        result = old(tmp_path, worker, name)
        record["returned"] = True
        if name in {"terminal_sdk", "output_sdk"}:
            record["rows"] = [
                json.loads(line) for line in result.splitlines() if line.startswith("{")
            ]
        return result

    class Observe:
        def pytest_runtest_logreport(self, report):
            if report.when == "call" or not report.passed:
                outcomes[report.nodeid] = report.outcome

    try:
        test_voice_sdk.probe = capture
        status = pytest.main(args, plugins=[Observe()])
    finally:
        test_voice_sdk.probe = old
    if before != {file: digest(file) for file in FILES}:
        raise RuntimeError("adapter source changed during test")
    payload = dict(status=int(status), outcomes=outcomes, probes=probes, sources=before)
    with Path(path).open("x") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return int(status)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], sys.argv[2:]))
