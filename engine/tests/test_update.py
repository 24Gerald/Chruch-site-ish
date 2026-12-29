import hashlib
import json
import subprocess
import zipfile

import pytest

from projector import update as up


def _install(root, version="0.0.1", extra=""):
    (root / "engine/projector").mkdir(parents=True)
    (root / "engine/projector/__init__.py").write_text(f'__version__ = "{version}"\n{extra}')
    (root / "engine/projector/old_only.py").write_text("gone in the new version")
    (root / "engine/pyproject.toml").write_text('[project]\nname="x"\ndependencies=["numpy"]\n')
    (root / "display").mkdir()
    (root / "display/display.js").write_text("old display")
    (root / "scripts/windows").mkdir(parents=True)
    (root / "scripts/windows/settings.bat").write_text("set DEVICE=X32")
    (root / "data/bibles").mkdir(parents=True)
    (root / "data/bibles/KJV.txt").write_text("the church's data")


def _release_zip(path, version="0.2.0", evil=False):
    with zipfile.ZipFile(path, "w") as z:
        top = f"projector-{version}/"
        z.writestr(top + "engine/projector/__init__.py", f'__version__ = "{version}"\n')
        z.writestr(top + "engine/pyproject.toml", '[project]\nname="x"\ndependencies=["numpy"]\n')
        z.writestr(top + "display/display.js", "new display")
        z.writestr(top + "scripts/windows/settings.bat", "set DEVICE=")  # must not replace the church's
        z.writestr(top + "data/bibles/KJV.txt", "overwritten!")  # must not replace data
        if evil:
            z.writestr(top + "../../outside.txt", "escape")
    return path


def _fake_server(tmp_path, version="0.2.0", tamper=False, evil=False):
    archive = _release_zip(tmp_path / "server.zip", version, evil)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if tamper:
        digest = "0" * 64
    info = {"tag_name": f"v{version}", "body": "notes", "assets": [
        {"name": f"projector-{version}.zip", "browser_download_url": "zip"},
        {"name": f"projector-{version}.zip.sha256", "browser_download_url": "sha"}]}

    def fetch(url, dest=None, timeout=30):
        if url == up.API:
            return json.dumps(info).encode()
        if url == "sha":
            return f"{digest}  projector-{version}.zip\n".encode()
        dest.write_bytes(archive.read_bytes())
        return dest

    return fetch


def test_release_update_backup_and_rollback(tmp_path):
    root = tmp_path / "app"
    _install(root)
    state = root / "data/updates"
    msg = up.release_update(root, state, fetch=_fake_server(tmp_path), deps=False, current="0.0.1")
    assert "0.0.1 -> 0.2.0" in msg
    assert (root / "display/display.js").read_text() == "new display"
    assert not (root / "engine/projector/old_only.py").exists()
    assert (root / "scripts/windows/settings.bat").read_text() == "set DEVICE=X32"
    assert (root / "data/bibles/KJV.txt").read_text() == "the church's data"
    # same version again: nothing to do
    assert "already up to date" in up.release_update(root, state, fetch=_fake_server(tmp_path), deps=False, current="0.2.0")
    assert "back at version 0.0.1" in up.rollback(root, state)
    assert (root / "display/display.js").read_text() == "old display"
    assert (root / "engine/projector/old_only.py").exists()
    assert (root / "data/bibles/KJV.txt").read_text() == "the church's data"
    with pytest.raises(up.UpdateError):
        up.rollback(root, state)


def test_damaged_or_unsafe_download_changes_nothing(tmp_path):
    root = tmp_path / "app"
    _install(root)
    with pytest.raises(up.UpdateError, match="damaged"):
        up.release_update(root, root / "data/updates", fetch=_fake_server(tmp_path, tamper=True), deps=False, current="0.0.1")
    assert (root / "display/display.js").read_text() == "old display"
    with pytest.raises(up.UpdateError, match="unsafe"):
        up.release_update(root, root / "data/updates", fetch=_fake_server(tmp_path, evil=True), deps=False, current="0.0.1")
    assert (root / "display/display.js").read_text() == "old display"
    assert not (tmp_path / "outside.txt").exists()


def test_versions_compare_as_numbers():
    assert up._ver("v0.10.0") > up._ver("0.9.3") and up._ver("1.0.0rc1") == (1, 0, 1)


def test_refuses_during_a_service(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(up, "service_running", lambda port: True)
    assert up.main(root=tmp_path) == 2
    assert "after the service" in capsys.readouterr().err


def _git(cwd, *a):
    subprocess.run(["git", "-C", str(cwd), *a], check=True, capture_output=True)


def test_git_checkout_update(tmp_path):
    origin, work, clone = tmp_path / "origin.git", tmp_path / "work", tmp_path / "church"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "init", "-q", "-b", "main", str(work))
    for k, v in {"user.email": "t@example.invalid", "user.name": "t"}.items():
        _git(work, "config", k, v)
    (work / "engine").mkdir()
    (work / "engine/pyproject.toml").write_text("[project]\nname='x'\n")
    (work / "a.txt").write_text("1")
    _git(work, "add", ".")
    _git(work, "commit", "-qm", "one")
    _git(work, "push", "-q", str(origin), "main")
    _git(tmp_path, "clone", "-q", str(origin), str(clone))
    state = clone / "data/updates"
    assert "already up to date" in up.git_update(clone, state)
    (work / "a.txt").write_text("2")
    _git(work, "commit", "-qam", "two")
    _git(work, "push", "-q", str(origin), "main")
    assert len(up.git_check(clone)) == 1
    (clone / "a.txt").write_text("edited here")
    with pytest.raises(up.UpdateError, match="edited"):
        up.git_update(clone, state)
    _git(clone, "checkout", "a.txt")
    assert "1 change" in up.git_update(clone, state)
    assert (clone / "a.txt").read_text() == "2"
    assert "back at" in up.rollback(clone, state)
    assert (clone / "a.txt").read_text() == "1"
