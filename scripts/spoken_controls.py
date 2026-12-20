"""Install only the English streaming keyword model for optional voice controls.

The archive's README attributes this Apache-2.0 model to the GigaSpeech
Zipformer keyword spotting project. No executable files are extracted.
"""

from pathlib import PurePosixPath
from tarfile import open as open_tar

from scripts.models import ROOT, fetch, verified

NAME = "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/{NAME}.tar.bz2"
ARCHIVE_SHA = "f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a"
FILES = {
    "decoder.int8.onnx": "e40ff43297abe815e8898494c17e71bba2152d9d40fa3eb803f75d0f7533329a",
    "encoder.int8.onnx": "1e721676515bcd42a186979733981213c66c80db680e1cc582dfedf3be76e678",
    "joiner.int8.onnx": "eae9da0c7e1e6c6a3f4cc42d167899c388f6c6701b94cb96320e4f55df79624c",
    "tokens.txt": "fd2ded4050a55d2b1578870ba8697d02371980217806b7558bd0a5cc60f3ba53",
}
MODEL = ROOT / "spoken-controls"


def install():
    if all(verified(MODEL / k, v) for k, v in FILES.items()):
        return
    archive = ROOT / f"{NAME}.tar.bz2"
    fetch(URL, archive, ARCHIVE_SHA)
    MODEL.mkdir(exist_ok=True)
    with open_tar(archive, mode="r:bz2") as bundle:
        for name, digest in FILES.items():
            source = name.replace(".int8.", "-epoch-12-avg-2-chunk-16-left-64.int8.")
            member = bundle.getmember(str(PurePosixPath(NAME, source)))
            if not member.isfile():
                raise ValueError("Unexpected keyword model file")
            path = MODEL / name
            tmp = MODEL / (name + ".part")
            with bundle.extractfile(member) as stream:
                tmp.write_bytes(stream.read())
            if not verified(tmp, digest):
                tmp.unlink()
                raise ValueError(f"Unexpected checksum for {name}")
            tmp.replace(path)


if __name__ == "__main__":
    install()
