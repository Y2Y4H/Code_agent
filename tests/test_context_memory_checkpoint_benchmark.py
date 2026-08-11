from pico.evaluation.context_memory_checkpoint import (
    BENCHMARK_VERSION,
    run_context_memory_checkpoint_benchmark,
)


def test_context_memory_checkpoint_benchmark_passes_all_contracts():
    payload = run_context_memory_checkpoint_benchmark()

    assert payload["benchmark_version"] == BENCHMARK_VERSION
    assert payload["summary"]["total"] == 6
    assert payload["summary"]["failed"] == 0
    assert payload["summary"]["pass_rate"] == 1.0
