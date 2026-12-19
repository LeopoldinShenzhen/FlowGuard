import argparse
from pathlib import Path

from benchmarks.output import output_dir

from .run import run

parser = argparse.ArgumentParser(description="Run the local paired E2 workload")
parser.add_argument(
    "--out", required=True, type=Path, help="Empty report directory outside the repository"
)
args = parser.parse_args()
run(output_dir(args.out))
