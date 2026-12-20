import io
import zipfile

import pytest

from bench import seal


def test_archive_checks_source_and_excludes_unlisted_data(tmp_path, monkeypatch):
    p = tmp_path / "worker.py"
    p.write_bytes(b"sample")
    (tmp_path / ".env").write_bytes(b"never include")
    (tmp_path / "calls.json").write_bytes(b"never include")
    monkeypatch.setattr(seal, "paths", lambda root: [p])
    plans = {"x": dict(sources={"worker.py": seal.digest(p.read_bytes()), ".local/bin/server": "id"})}
    a = seal.assemble(plans, root=tmp_path)
    assert a == seal.assemble(plans, root=tmp_path)
    with zipfile.ZipFile(io.BytesIO(a)) as z:
        assert z.namelist() == ["worker.py"]
        assert z.read("worker.py") == b"sample"
    schedule = dict(plans=plans, driver={}, source_sha256=seal.digest(a))
    file = tmp_path / "source.zip"
    file.write_bytes(a)
    seal.verify(tmp_path, schedule)
    file.write_bytes(a + b"x")
    with pytest.raises(ValueError, match="schedule"):
        seal.verify(tmp_path, schedule)
    p.write_bytes(b"revision")
    with pytest.raises(ValueError, match="changed"):
        seal.assemble(plans, root=tmp_path)


def test_never_reads_link_or_private_file(tmp_path, monkeypatch):
    secret = tmp_path / ".env"
    secret.write_bytes(b"sample")
    p = tmp_path / "normal.py"
    p.symlink_to(secret)
    for name in (p, secret):
        monkeypatch.setattr(seal, "paths", lambda _, name=name: [name])
        with pytest.raises(ValueError, match="distributable"):
            seal.assemble({}, root=tmp_path)


def test_frozen_evaluator_cannot_be_swapped_after_the_calls(tmp_path):
    for directory in ("workers", "bench"):
        (tmp_path / directory).mkdir()
    with zipfile.ZipFile(tmp_path / "source.zip", "w") as z:
        for name in [f"bench/{n}.py" for n in seal.BENCH.split()] + ["workers/cloud.py", "workers/tiers.py"]:
            (tmp_path / name).write_bytes(b"frozen")
            z.writestr(name, b"frozen")
    seal.verify_evaluator(tmp_path, root=tmp_path)
    (tmp_path / "bench/scoring.py").write_bytes(b"changed")
    with pytest.raises(ValueError, match="archived evaluator"):
        seal.verify_evaluator(tmp_path, root=tmp_path)

