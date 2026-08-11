#!/usr/bin/env python3
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pico.evaluation.context_memory_checkpoint import (  # noqa: E402
    run_context_memory_checkpoint_benchmark,
)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Run Pico Context/Memory/Checkpoint deterministic contracts."
    )
    parser.add_argument("--workspace-root")
    parser.add_argument("--output", default="artifacts/context-memory-checkpoint-v1.json")
    args = parser.parse_args(argv)
    payload = run_context_memory_checkpoint_benchmark(
        workspace_root=args.workspace_root,
        output_path=args.output,
    )
    print(json.dumps(payload["summary"], indent=2, sort_keys=True))
    return 0 if payload["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
