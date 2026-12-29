"""Build the release zip (for ``projector update``) and the Windows installer.

    python installer/build.py zip        # dist/projector-<version>.zip + .sha256 (any OS)
    python installer/build.py windows    # dist/windows/ ready for Inno Setup (Windows only):
                                         # embeddable Python + dependencies + speech models +
                                         # suggestion index, then a smoke test
    iscc installer/projector.iss         # dist/ChurchProjector-Setup-<version>.exe

The GitHub workflow ``build-windows.yml`` runs all three on a Windows runner.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
from projector import __version__  # noqa: E402
from projector.update import EXTRAS, PROGRAM, dependencies  # noqa: E402

DIST = ROOT / "dist"
PY_VERSION = "3.12.8"
PY_EMBED = f"https://www.python.org/ftp/python/{PY_VERSION}/python-{PY_VERSION}-embed-amd64.zip"
GET_PIP = "https://bootstrap.pypa.io/get-pip.py"
# shipped data (licence-free Bibles, public-domain hymns, themes, the speech sample)
DATA = ["data/README.md", "data/bibles", "data/songs", "data/themes", "data/samples"]
BUNDLED_MODELS = ["tiny.en", "base.en"]  # small.en is downloaded later by setup if wanted


def release_files() -> list[str]:
    """Tracked files only (nothing local: no recordings, logs, licensed packs)."""
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True, check=True).stdout.decode()
    files = [f for f in out.split("\0") if f]
    keep = PROGRAM + DATA
    files = [f for f in files if any(f == k or f.startswith(k + "/") for k in keep)]
    return [f for f in files if (ROOT / f).is_file()]


def build_zip() -> Path:
    DIST.mkdir(exist_ok=True)
    path = DIST / f"projector-{__version__}.zip"
    top = f"projector-{__version__}/"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in release_files():
            z.write(ROOT / f, top + f)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    (DIST / (path.name + ".sha256")).write_text(f"{digest}  {path.name}\n")
    print(f"{path} ({path.stat().st_size / 1e6:.1f} MB) sha256 {digest}")
    return path


def _download(url: str, dest: Path) -> Path:
    print(f"downloading {url}")
    with urllib.request.urlopen(url, timeout=120) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f)
    return dest


def _run(*cmd, cwd=None, check=True):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], check=check, cwd=cwd)


def build_windows() -> Path:
    if os.name != "nt":
        sys.exit("the Windows bundle has to be built on Windows (it installs Windows wheels)")
    stage = DIST / "windows"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    for f in release_files():
        (stage / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / f, stage / f)

    # embeddable Python: a private copy that nothing else on the PC uses or changes
    py_dir = stage / "python"
    py_zip = _download(PY_EMBED, DIST / "python-embed.zip")
    with zipfile.ZipFile(py_zip) as z:
        z.extractall(py_dir)
    pth = next(py_dir.glob("python*._pth"))
    lines = [ln for ln in pth.read_text().splitlines() if ln.strip() and not ln.startswith("#")]
    pth.write_text("\n".join(lines + [r"..\engine", "import site"]) + "\n")
    py = py_dir / "python.exe"
    _run(py, _download(GET_PIP, DIST / "get-pip.py"), "--no-warn-script-location")
    _run(py, "-m", "pip", "install", "--no-warn-script-location", *dependencies(ROOT / "engine" / "pyproject.toml", EXTRAS))

    # offline from the first service: speech models and the suggestion index
    _run(py, "-m", "projector.asr", "download", *BUNDLED_MODELS, cwd=stage / "engine")
    _run(py, "-m", "projector.suggest", "build", cwd=stage / "engine")

    # smoke test: the bundled Python runs a whole service from the speech sample
    _run(py, "-m", "projector", "doctor", "--quick", cwd=stage / "engine", check=False)  # a build server has no sound card
    _run(py, "-m", "projector", "live", "--file", stage / "data" / "samples" / "speech-check.wav", "--model", "tiny.en", "--port", "8799", cwd=stage / "engine")
    for junk in ("state.json", "logs"):
        p = stage / "data" / junk
        if p.is_dir():
            shutil.rmtree(p)
        elif p.exists():
            p.unlink()
    size = sum(f.stat().st_size for f in stage.rglob("*") if f.is_file())
    print(f"{stage} ready ({size / 1e6:.0f} MB); next: iscc installer\\projector.iss")
    return stage


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "zip"
    {"zip": build_zip, "windows": build_windows}[what]()
