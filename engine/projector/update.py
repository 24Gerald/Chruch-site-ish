"""Updating the program between services, with a way back.

    python -m projector update --check     # is there a newer version? (changes nothing)
    python -m projector update             # install it
    python -m projector update --rollback  # go back to the version before the last update

Two kinds of install:

* a git checkout (developers, and churches that cloned the repository): ``git pull --ff-only``.
  Local edits to tracked files stop the update; the previous commit is remembered for rollback.
* an installed copy (the Windows installer): the newest GitHub release's zip is downloaded,
  checked against its published sha256, the current program files are backed up to
  ``data/updates/``, and the new files replace them.

Never touched: ``data/`` (Bibles, songs, settings, logs, recordings, models) and
``scripts/windows/settings.bat`` (the church's settings). The update refuses to run while the
console is open, so it can never change anything during a service.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from projector import __version__

ROOT = Path(__file__).resolve().parents[2]
REPO_SLUG = "24Gerald/Chruch-site-ish"
API = f"https://api.github.com/repos/{REPO_SLUG}/releases/latest"
# what an update replaces (everything else, data/ in particular, stays as it is)
PROGRAM = ["engine/projector", "engine/pyproject.toml", "display", "console", "scripts", "docs", "README.md"]
KEEP = {"scripts/windows/settings.bat"}
EXTRAS = ["asr", "audio", "server", "cloud", "suggest"]


class UpdateError(RuntimeError):
    pass


def _ver(v: str) -> tuple:
    out = []
    for part in v.lstrip("vV").split("."):
        num = "".join(ch for ch in part if ch.isdigit())
        out.append(int(num) if num else 0)
    return tuple(out)


def service_running(port: int = 8765) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1):
            return True
    except Exception:
        return False


def dependencies(pyproject: Path, extras=EXTRAS) -> list[str]:
    import tomllib

    proj = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]
    deps = list(proj.get("dependencies", []))
    for e in extras:
        deps += proj.get("optional-dependencies", {}).get(e, [])
    return list(dict.fromkeys(deps))


def install_dependencies(root: Path = ROOT, run=subprocess.run) -> None:
    deps = dependencies(root / "engine" / "pyproject.toml")
    r = run([sys.executable, "-m", "pip", "install", "--upgrade", *deps])
    if getattr(r, "returncode", 0) != 0:
        raise UpdateError("installing the new dependencies failed; run 'update --rollback' to go back")


# ---------------------------------------------------------------- git checkouts


def _git(root: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise UpdateError(f"git {' '.join(args)}: {(r.stderr or r.stdout).strip()}")
    return r.stdout.strip()


def git_check(root: Path) -> list[str]:
    try:
        _git(root, "rev-parse", "--abbrev-ref", "@{u}")
    except UpdateError:
        raise UpdateError("this checkout does not follow a branch (after a rollback: 'git checkout <branch>')") from None
    _git(root, "fetch", "--quiet")
    out = _git(root, "log", "--oneline", "HEAD..@{u}")
    return out.splitlines() if out else []


def git_update(root: Path, state_dir: Path) -> str:
    if _git(root, "status", "--porcelain", "--untracked-files=no"):
        raise UpdateError("program files were edited on this computer; commit or undo those changes first (git status)")
    new = git_check(root)
    if not new:
        return f"already up to date ({_git(root, 'rev-parse', '--short', 'HEAD')})"
    before = _git(root, "rev-parse", "HEAD")
    deps_before = (root / "engine" / "pyproject.toml").read_bytes()
    _git(root, "merge", "--ff-only", "@{u}")
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "last-update.json").write_text(json.dumps({"kind": "git", "before": before}), encoding="utf-8")
    msg = f"updated {before[:7]} -> {_git(root, 'rev-parse', '--short', 'HEAD')} ({len(new)} change(s))"
    if (root / "engine" / "pyproject.toml").read_bytes() != deps_before:
        msg += "; dependencies changed: installing"
        install_dependencies(root)
    return msg


# ---------------------------------------------------------------- installed copies


@dataclass
class Release:
    version: str
    zip_url: str
    sha_url: str
    notes: str = ""


def _fetch(url: str, dest: Path | None = None, timeout: float = 30):
    req = urllib.request.Request(url, headers={"Accept": "application/octet-stream" if dest else "application/vnd.github+json", "User-Agent": "projector-update"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if dest is None:
            return r.read()
        with open(dest, "wb") as f:
            shutil.copyfileobj(r, f)
        return dest


def latest_release(fetch=_fetch) -> Release:
    info = json.loads(fetch(API))
    assets = {a["name"]: a["browser_download_url"] for a in info.get("assets", [])}
    zips = [n for n in assets if n.endswith(".zip") and n.startswith("projector-")]
    if not zips:
        raise UpdateError(f"release {info.get('tag_name')} has no projector-*.zip")
    name = zips[0]
    if name + ".sha256" not in assets:
        raise UpdateError(f"release {info.get('tag_name')} has no {name}.sha256: not installing an unchecked file")
    return Release(info["tag_name"].lstrip("vV"), assets[name], assets[name + ".sha256"], info.get("body") or "")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _program_files(root: Path):
    for p in PROGRAM:
        src = root / p
        files = [src] if src.is_file() else (sorted(f for f in src.rglob("*") if f.is_file()) if src.exists() else [])
        for f in files:
            rel = f.relative_to(root).as_posix()
            if rel not in KEEP and "__pycache__" not in rel:
                yield f, rel


def backup(root: Path, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for f, rel in _program_files(root):
            z.write(f, rel)
    return dest


def _safe_members(z: zipfile.ZipFile, prefix: str = ""):
    for info in z.infolist():
        name = info.filename
        if prefix and name.startswith(prefix):
            name = name[len(prefix):]
        p = PurePosixPath(name)
        if not name or info.is_dir():
            continue
        if p.is_absolute() or ".." in p.parts or ":" in p.parts[0]:
            raise UpdateError(f"unsafe path in the update: {info.filename}")
        if p.parts[0] == "data" or name in KEEP:
            continue  # never replaced by an update
        if not any(name == q or name.startswith(q + "/") for q in PROGRAM):
            continue
        yield info, name


def install_zip(root: Path, archive: Path) -> int:
    """Replace the program files with those in ``archive``. Files of the old version that the
    new one no longer has are removed (inside the program folders only)."""
    with zipfile.ZipFile(archive) as z:
        # a release zip may hold everything inside one folder (projector-1.2.0/...): strip it
        tops = {i.filename.split("/", 1)[0] for i in z.infolist()}
        top = next(iter(tops))
        prefix = top + "/" if len(tops) == 1 and top not in {p.split("/")[0] for p in PROGRAM} else ""
        members = list(_safe_members(z, prefix))
        if not any(n.startswith("engine/projector/") for _, n in members):
            raise UpdateError("the update does not contain the engine: not installing")
        new = {n for _, n in members}
        for f, rel in list(_program_files(root)):
            if rel not in new:
                f.unlink()
        for info, name in members:
            out = root / name
            out.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(out, "wb") as dst:
                shutil.copyfileobj(src, dst)
    return len(members)


def release_update(root: Path, state_dir: Path, fetch=_fetch, deps=True, current: str = __version__) -> str:
    rel = latest_release(fetch)
    if _ver(rel.version) <= _ver(current):
        return f"already up to date ({current})"
    state_dir.mkdir(parents=True, exist_ok=True)
    archive = state_dir / f"projector-{rel.version}.zip"
    fetch(rel.zip_url, archive)
    expected = fetch(rel.sha_url).decode("utf-8", "replace").split()[0].lower()
    got = sha256(archive)
    if got != expected:
        archive.unlink(missing_ok=True)
        raise UpdateError(f"the download is damaged or not the published file (sha256 {got[:12]}... expected {expected[:12]}...): nothing was changed")
    back = backup(root, state_dir / f"backup-{current}.zip")
    deps_before = (root / "engine" / "pyproject.toml").read_bytes() if (root / "engine" / "pyproject.toml").exists() else b""
    try:
        n = install_zip(root, archive)
    except Exception:
        install_zip(root, back)
        raise
    (state_dir / "last-update.json").write_text(json.dumps({"kind": "zip", "before": current, "backup": back.name, "after": rel.version}), encoding="utf-8")
    msg = f"updated {current} -> {rel.version} ({n} files; backup {back.name})"
    if deps and (root / "engine" / "pyproject.toml").read_bytes() != deps_before:
        msg += "; dependencies changed: installing"
        install_dependencies(root)
    return msg


def rollback(root: Path, state_dir: Path) -> str:
    path = state_dir / "last-update.json"
    if not path.exists():
        raise UpdateError("no update to roll back")
    last = json.loads(path.read_text(encoding="utf-8"))
    if last["kind"] == "git":
        _git(root, "checkout", "--quiet", last["before"])
        msg = f"back at {last['before'][:7]} (a detached checkout: 'git checkout <branch>' to follow updates again)"
    else:
        install_zip(root, state_dir / last["backup"])
        msg = f"back at version {last['before']}"
    path.unlink()
    return msg


def main(check: bool = False, roll_back: bool = False, port: int = 8765, root: Path = ROOT) -> int:
    state_dir = root / "data" / "updates"
    if not check and service_running(port):
        print("The console is running: close it after the service, then update.", file=sys.stderr)
        return 2
    is_git = (root / ".git").exists()
    try:
        if roll_back:
            print(rollback(root, state_dir))
        elif check:  # exit code 0: there is an update, 3: up to date
            if is_git:
                new = git_check(root)
                print(f"{len(new)} new change(s):\n" + "\n".join("  " + c for c in new) if new else "up to date")
                return 0 if new else 3
            rel = latest_release()
            if _ver(rel.version) <= _ver(__version__):
                print(f"up to date ({__version__})")
                return 3
            print(f"version {rel.version} is available (this is {__version__})")
            if rel.notes:
                print(rel.notes)
        else:
            print(git_update(root, state_dir) if is_git else release_update(root, state_dir))
    except UpdateError as exc:
        print(f"update: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"update: could not reach the update server ({exc}); nothing was changed", file=sys.stderr)
        return 1
    return 0
