#!/usr/bin/env python3
"""Rebuild Pico baseline analysis from existing immutable trial artifacts."""

import argparse
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pico.evaluation import write_analysis_artifacts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("experiment", help="Experiment directory containing trials/")
    args = parser.parse_args()
    experiment = Path(args.experiment).resolve()
    summary = write_analysis_artifacts(experiment)
    print(f"Report: {experiment / 'report.html'}")
    print(f"Valid trials: {summary['valid_trials']}/{summary['total_trials']}")
    print(f"Trial success: {summary['trial_success_rate']:.2f}%")
    print(f"Reliable task pass: {summary['reliable_pass_rate']:.2f}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
