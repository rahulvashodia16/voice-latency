"""Fetch pinned public overlap classifiers for isolated evaluation only."""

from scripts.models import ROOT, fetch

PANELS = {
    "pipecat-ai/backchannel-detector": (
        "4896f4774cdf1a9c5b581b0cd4a0c4000e8bb854",
        {
            "model.json": "db970ffd0367225c0482c962e9b70c6553700582c720e35c3dda551ed31b7073",
            "backchannel-fp32.onnx": "3e5d47740e5f75211cc78c5df701be9afe7b76c4115144212a18598766909240",
        },
    ),
    "bnovikov/bargein-classifier": (
        "c9a3422bdca205d0e49a9d1b3faf0ef9dd80b0b7",
        {
            "bargein.onnx": "67fb7241ff62f0d145c38230d088e0e0f139082720476eee6e3a54ed355bb920",
            "bargein.onnx.meta.npz": "2f9d505bed73c0059b157330572f9663e55af9e5e27727763ab4ed2e0f210acd",
        },
    ),
}

if __name__ == "__main__":
    for repo, (rev, files) in PANELS.items():
        for filename, sha in files.items():
            fetch(
                f"https://huggingface.co/{repo}/resolve/{rev}/{filename}",
                ROOT / "overlap" / filename,
                sha,
            )
        print("Verified", repo)
