"""Materialize the exact public benchmark in a temporary import directory."""

from __future__ import annotations

import hashlib
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.request
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

REVISION = "22e2b3f18810ba74510e77fd57e8f80ad0593e6d"
REPOSITORY = 627024850
HARNESS = "benchmark/effect_e2e/"
HASHES = {
    "LICENSE": "4293dac082cb1db38467bc51333229167661390e0879bff2e63d6bc90a0d8500",
    "pyproject.toml": "53b99e7595f5a7395e5b61de92c65553bbd7a0df5f0d08f998f19ccbd146481e",
    HARNESS + "run.py": "dc77c0ca8a6bc574525a3d13868367f8b03fcc79fe03c8df9559692590c897da",
    HARNESS + "ground_truth.py": "c837b2ab30216aafcd9262883605733377a1a6411b6eda5787f0fb07241a40e6",
    HARNESS
    + "record_service.py": "d5d9b20973bd83ad09c60fd06c98b69ff87f0b1a5c2b03e5e2056810afa7db6a",
    HARNESS + "verifiers.py": "d019970e9981f31293cc8a528d58a027e2abf1c1fa804efc0c53f31a5aef918d",
}


def fetch(relative: str, source: Path | None) -> bytes:
    if source:
        return (source / relative).read_bytes()
    url = f"https://api.github.com/repositories/{REPOSITORY}/contents/packages/flow/{relative}?ref={REVISION}"
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github.raw+json"})
    for delay in (1, 2, 0):
        try:
            with urllib.request.urlopen(req, timeout=40) as response:
                return response.read()
        except (urllib.error.URLError, TimeoutError):
            if not delay:
                raise
            time.sleep(delay)
    raise AssertionError


def load(root: Path, source: Path | None, *, prepare: bool) -> str:
    for relative, checksum in HASHES.items():
        content = fetch(relative, source)
        if hashlib.sha256(content).hexdigest() != checksum:
            raise ValueError(f"Source digest mismatch for {relative}")
        out = root / relative
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(content)
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    runtime, pinned = project["name"], project["version"]
    if prepare:
        if sys.prefix == sys.base_prefix:
            raise RuntimeError("Use a dedicated virtual environment with --prepare")
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                f"{runtime}=={pinned}",
                "requests==2.34.2",
                "pillow>=10",
                "numpy>=1.26,<3",
                "opencv-python>=4.9,<5.1",
            ],
            check=True,
        )
    try:
        installed = version(runtime)
    except PackageNotFoundError as exc:
        raise RuntimeError("Use --prepare to install the fixture runtime") from exc
    if installed != pinned:
        raise RuntimeError(f"Expected fixture runtime {pinned}. Use --prepare.")
    # Limit fixture imports to these verified files, independent of local packages.
    for name in ("benchmark", "benchmark/effect_e2e"):
        (root / name / "__init__.py").touch()
    sys.path.insert(0, str(root))
    return pinned
