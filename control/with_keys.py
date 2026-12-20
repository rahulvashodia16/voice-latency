"""Run a repository cloud command with only its three known .env key names.

No shell evaluation, substitutions, credential lookup, profile switching or
logging. The explicit project file takes precedence over inherited variables.
"""

import os
import re
import runpy
import shlex
import sys
from pathlib import Path

KEYS = ("DEEPGRAM_API_KEY", "OPENAI_API_KEY", "ELEVENLABS_API_KEY")
PROJECT = Path(__file__).resolve().parents[1]


def load_keys(path, env):
    if not path.exists():
        return
    seen = set()
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, sep, raw = line.strip().partition("=")
        name = name.removeprefix("export ").strip()
        if name not in KEYS:
            continue
        if name in seen:
            raise ValueError("Duplicate provider variable")
        seen.add(name)
        try:
            tokens = shlex.split(raw, comments=True, posix=True)
        except ValueError:
            raise ValueError("Invalid provider key format") from None
        if (
            not sep
            or len(tokens) != 1
            or not tokens[0]
            or any(c.isspace() or c in "$`\x00" for c in tokens[0])
        ):
            raise ValueError("Invalid provider key format")
        env[name] = tokens[0]


def main():
    if len(sys.argv) < 2 or not re.fullmatch(r"(?:control\.app|bench\.[a-z][a-z_0-9]*)", sys.argv[1]):
        raise SystemExit("Expected control.app or a bench module")
    os.umask(0o077)
    load_keys(PROJECT / ".env", os.environ)
    module = sys.argv[1]
    del sys.argv[1]
    runpy.run_module(module, run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()
