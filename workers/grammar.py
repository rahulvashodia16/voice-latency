"""Small optional English syntax check for the on-device end detector."""

import os
import select
import subprocess
from pathlib import Path

BINARY = Path(__file__).resolve().parents[1] / ".local/bin/voice-turn-tags"


def available():
    return BINARY.is_file() and os.access(BINARY, os.X_OK)


def looks_direct(tags):
    """A leading action with an object. Be conservative with auxiliaries and bare fragments."""
    if tags[:1] in (["Adverb"], ["Interjection"]):
        tags = tags[1:]
    return (len(tags) >= 3 and tags[0] == "Verb" and tags[1:3] != ["Pronoun", "Verb"])


class DirectRequest:
    """Use one local process per call. Drop back to the longer pause if it stops responding."""

    def __init__(self):
        self.child = None

    def __enter__(self):
        self.child = subprocess.Popen(
            [str(BINARY)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, bufsize=0,
        )
        try:
            if not self.tag("Ready.", 4):
                raise RuntimeError("The optional English tagger did not start.")
        except BaseException:
            self.close()
            raise
        return self

    def close(self):
        child, self.child = self.child, None
        if child:
            child.stdin.close()
            child.stdout.close()
            if child.poll() is None:
                child.terminate()
            try:
                child.wait(timeout=0.2)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()

    def __exit__(self, *_):
        self.close()

    def tag(self, text, timeout=0.035):
        if not self.child:
            return []
        try:
            # Bound the write well below a pipe buffer, including multi-byte characters.
            message = " ".join(text[:800].split()).encode() + b"\n"
            if self.child.stdin.write(message)==len(message) and select.select([self.child.stdout], [], [], timeout)[0]:
                result = self.child.stdout.readline(128)
                if result.endswith(b"\n"):
                    return result.decode("ascii").split()
        except (OSError, ValueError):
            pass
        # Close the pipe on timeout so an older reply can never match a later question.
        self.close()
        return []

    def __call__(self, text):
        return looks_direct(self.tag(text))
