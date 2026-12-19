"""Keep generated benchmark files in private, fresh directories outside the checkout."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def output_dir(path: str | Path) -> Path:
    destination = Path(path).expanduser().resolve()
    if destination.is_relative_to(ROOT):
        raise ValueError("Choose an output directory outside the FlowGuard checkout")
    if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
        raise ValueError("Output directory must be new or empty")
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    return destination
