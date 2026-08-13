# Evaluation Phase 1

Phase 1 closes the smallest useful evaluation loop:

```text
EvalTask
  -> isolated workspace copy
  -> fresh Pico + fresh model client
  -> native Pico runtime trace
  -> deterministic CommandGrader
  -> EvalResult + eval_trace.jsonl
```

The evaluation layer intentionally does not duplicate Pico's native runtime
trace.  Native `.pico/runs/<run_id>/trace.jsonl` remains the source of
model/tool/context/checkpoint events.  `TraceWriter` records orchestration
events around that run.

## Programmatic use

```python
from pico.evaluation import EvalRunner, EvalTask

task = EvalTask.from_json("examples/evaluation/phase1/minimal-fix/task.json")

runner = EvalRunner(
    model_client_factory=my_model_factory,
    output_root="artifacts/evals",
    approval_policy="auto",
)

result = runner.run(task, trial_index=1, variant="baseline")
print(result.passed)
```

`model_client_factory(task, trial_index, variant)` must return a fresh Pico
model client for every trial.  This prevents conversation/provider state from
leaking between repeated trials.

Each trial produces:

```text
artifacts/evals/<trial-id>/
├── workspace/            # isolated copy of fixture repo
├── pico_state/
│   ├── sessions/
│   └── runs/<run-id>/
│       ├── task_state.json
│       ├── trace.jsonl   # native Pico runtime trace
│       └── report.json
├── eval_trace.jsonl      # evaluation orchestration trace
└── result.json
```

For Phase 1, `passed` means the deterministic grader passed and the evaluator
did not crash.  `outcome_passed` is stored separately so later reliability
experiments can distinguish "the code is correct" from "the harness/runtime
completed cleanly".
