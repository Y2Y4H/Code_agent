"""Aggregate metrics and self-contained HTML reports for Pico eval suites."""

from __future__ import annotations

from collections import Counter, defaultdict
import csv
import html
import json
import math
from pathlib import Path
from statistics import median

from .analysis import TrialAnalysis, analyze_experiment


def _pct(numerator, denominator):
    if not denominator:
        return 0.0
    return 100.0 * numerator / denominator


def _p95(values):
    values = sorted(values)
    if not values:
        return 0
    index = max(0, math.ceil(0.95 * len(values)) - 1)
    return values[index]


def build_summary(analyses):
    analyses = tuple(analyses)
    valid = [item for item in analyses if item.validity == "VALID"]
    invalid = [item for item in analyses if item.validity != "VALID"]
    passed = [item for item in valid if item.passed]

    by_task = defaultdict(list)
    for item in valid:
        by_task[item.task_id].append(item)

    reliable_tasks = 0
    majority_tasks = 0
    for task_trials in by_task.values():
        pass_count = sum(item.passed for item in task_trials)
        if task_trials and pass_count == len(task_trials):
            reliable_tasks += 1
        if task_trials and pass_count / len(task_trials) >= 2 / 3:
            majority_tasks += 1

    failure_distribution = Counter(
        item.primary_failure
        for item in valid
        if not item.passed
    )

    valid_tokens = [item.total_tokens for item in valid]
    valid_tools = [item.tool_calls for item in valid]
    valid_duration = [item.duration_ms for item in valid]
    successful_tokens = [item.total_tokens for item in passed]

    return {
        "total_trials": len(analyses),
        "valid_trials": len(valid),
        "invalid_trials": len(invalid),
        "passed_trials": len(passed),
        "failed_valid_trials": len(valid) - len(passed),
        "trial_success_rate": round(_pct(len(passed), len(valid)), 2),
        "task_count_with_valid_trials": len(by_task),
        "reliable_pass_tasks": reliable_tasks,
        "reliable_pass_rate": round(_pct(reliable_tasks, len(by_task)), 2),
        "majority_pass_tasks": majority_tasks,
        "majority_pass_rate": round(_pct(majority_tasks, len(by_task)), 2),
        "median_total_tokens": int(median(valid_tokens)) if valid_tokens else 0,
        "p95_total_tokens": int(_p95(valid_tokens)),
        "median_tool_calls": float(median(valid_tools)) if valid_tools else 0,
        "p95_tool_calls": int(_p95(valid_tools)),
        "median_duration_ms": int(median(valid_duration)) if valid_duration else 0,
        "p95_duration_ms": int(_p95(valid_duration)),
        "tokens_per_successful_trial": round(
            sum(successful_tokens) / len(successful_tokens), 2
        ) if successful_tokens else 0,
        "max_step_rate": round(
            _pct(sum(item.stop_reason == "step_limit_reached" for item in valid), len(valid)),
            2,
        ),
        "no_verification_rate": round(
            _pct(sum("NO_VERIFICATION" in item.failure_signals for item in valid), len(valid)),
            2,
        ),
        "repeated_reads_per_trial": round(
            sum(item.repeated_file_reads for item in valid) / len(valid), 2
        ) if valid else 0,
        "failure_distribution": dict(sorted(failure_distribution.items())),
    }


def write_analysis_artifacts(experiment_dir, analyses=None):
    experiment_dir = Path(experiment_dir).resolve()
    analyses = tuple(analyses or analyze_experiment(experiment_dir))
    analysis_dir = experiment_dir / "analysis"
    analysis_dir.mkdir(parents=True, exist_ok=True)

    summary = build_summary(analyses)
    (experiment_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    fields = [
        "task_id", "trial_index", "trial_id", "validity", "passed",
        "primary_failure", "stop_reason", "input_tokens", "output_tokens",
        "total_tokens", "tool_calls", "search_calls", "read_calls", "patch_calls",
        "shell_calls", "verification_calls", "repeated_file_reads", "duration_ms",
        "workspace_changed", "changed_files", "failure_signals", "grader_failure_summary",
    ]
    with (experiment_dir / "trials.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for item in analyses:
            row = item.to_dict()
            row["changed_files"] = ";".join(item.changed_files)
            row["failure_signals"] = ";".join(item.failure_signals)
            writer.writerow({key: row.get(key, "") for key in fields})

    with (experiment_dir / "failures.jsonl").open("w", encoding="utf-8") as handle:
        for item in analyses:
            if item.validity == "VALID" and not item.passed:
                handle.write(json.dumps(item.to_dict(), ensure_ascii=False, sort_keys=True) + "\n")

    for item in analyses:
        _write_trial_html(analysis_dir / f"{item.trial_id}.html", item)

    _write_suite_html(experiment_dir / "report.html", analyses, summary)
    return summary


def _status_badge(item):
    if item.validity != "VALID":
        return '<span class="badge invalid">INVALID</span>'
    if item.passed:
        return '<span class="badge pass">PASS</span>'
    return '<span class="badge fail">FAIL</span>'


def _write_trial_html(path, item: TrialAnalysis):
    trajectory_rows = []
    for step in item.trajectory:
        args = html.escape(json.dumps(step.args, ensure_ascii=False, sort_keys=True))
        preview = html.escape(step.result_preview)
        changed = "yes" if step.workspace_changed else ""
        trajectory_rows.append(
            f"<tr><td>{step.step}</td><td>{html.escape(step.tool)}</td>"
            f"<td><code>{args}</code></td><td>{html.escape(step.status)}</td>"
            f"<td>{step.duration_ms}</td><td>{changed}</td><td>{preview}</td></tr>"
        )

    evidence = "".join(f"<li>{html.escape(text)}</li>" for text in item.evidence) or "<li>None</li>"
    changed_files = "<br>".join(html.escape(value) for value in item.changed_files) or "—"
    content = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>{html.escape(item.trial_id)}</title>
<style>{_CSS}</style></head><body><main>
<a href="../report.html">← Suite report</a>
<h1>{html.escape(item.task_id)} / trial {item.trial_index}</h1>
<p>{_status_badge(item)} <strong>Primary:</strong> {html.escape(item.primary_failure)}</p>
<div class="metrics">
<div><b>Tool calls</b><span>{item.tool_calls}</span></div>
<div><b>Total tokens</b><span>{item.total_tokens}</span></div>
<div><b>Duration</b><span>{item.duration_ms/1000:.1f}s</span></div>
<div><b>Stop reason</b><span>{html.escape(item.stop_reason or '—')}</span></div>
</div>
<h2>Failure evidence</h2><ul>{evidence}</ul>
<h2>Grader</h2><p>{html.escape(item.grader_failure_summary or 'No grader failure.')}</p>
<h2>Changed files</h2><p>{changed_files}</p>
<h2>Trajectory</h2>
<table><thead><tr><th>#</th><th>Tool</th><th>Args</th><th>Status</th><th>ms</th><th>Changed</th><th>Observation</th></tr></thead>
<tbody>{''.join(trajectory_rows)}</tbody></table>
</main></body></html>"""
    Path(path).write_text(content, encoding="utf-8")


def _write_suite_html(path, analyses, summary):
    by_task = defaultdict(dict)
    trial_indices = sorted({item.trial_index for item in analyses})
    for item in analyses:
        by_task[item.task_id][item.trial_index] = item

    matrix_rows = []
    for task_id in sorted(by_task):
        cells = []
        for index in trial_indices:
            item = by_task[task_id].get(index)
            if item is None:
                cells.append("<td>—</td>")
                continue
            label = "INVALID" if item.validity != "VALID" else ("PASS" if item.passed else "FAIL")
            css = label.lower()
            cells.append(
                f'<td class="matrix {css}"><a href="analysis/{html.escape(item.trial_id)}.html">{label}</a></td>'
            )
        matrix_rows.append(f"<tr><th>{html.escape(task_id)}</th>{''.join(cells)}</tr>")

    failures = summary.get("failure_distribution", {})
    max_failure = max(failures.values(), default=1)
    failure_rows = []
    for name, count in sorted(failures.items(), key=lambda pair: (-pair[1], pair[0])):
        width = int(100 * count / max_failure) if max_failure else 0
        failure_rows.append(
            f'<div class="barrow"><span>{html.escape(name)}</span><div class="track"><div class="bar" style="width:{width}%"></div></div><b>{count}</b></div>'
        )
    if not failure_rows:
        failure_rows.append("<p>No valid failures.</p>")

    trial_rows = []
    for item in sorted(analyses, key=lambda value: (value.task_id, value.trial_index)):
        trial_rows.append(
            "<tr>"
            f"<td><a href=\"analysis/{html.escape(item.trial_id)}.html\">{html.escape(item.task_id)}</a></td>"
            f"<td>{item.trial_index}</td><td>{_status_badge(item)}</td>"
            f"<td>{html.escape(item.primary_failure)}</td><td>{item.tool_calls}</td>"
            f"<td>{item.total_tokens}</td><td>{item.duration_ms/1000:.1f}</td>"
            f"<td>{html.escape(item.stop_reason)}</td></tr>"
        )

    cards = [
        ("Trial success", f"{summary['trial_success_rate']:.1f}%"),
        ("Reliable task pass", f"{summary['reliable_pass_rate']:.1f}%"),
        ("Valid / total", f"{summary['valid_trials']} / {summary['total_trials']}"),
        ("Median tool calls", str(summary['median_tool_calls'])),
        ("Median tokens", str(summary['median_total_tokens'])),
        ("Tokens / success", str(summary['tokens_per_successful_trial'])),
    ]
    cards_html = "".join(
        f'<div class="metric"><span>{html.escape(label)}</span><b>{html.escape(value)}</b></div>'
        for label, value in cards
    )
    headers = "".join(f"<th>T{index}</th>" for index in trial_indices)

    content = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Pico baseline evaluation report</title>
<style>{_CSS}</style></head><body><main>
<h1>Pico baseline evaluation</h1>
<p class="muted">Outcome-first repeated-trial report generated from EvalResult + native runtime traces.</p>
<div class="metrics">{cards_html}</div>
<h2>Task × trial reliability</h2>
<table><thead><tr><th>Task</th>{headers}</tr></thead><tbody>{''.join(matrix_rows)}</tbody></table>
<h2>Failure attribution</h2>{''.join(failure_rows)}
<h2>All trials</h2>
<table><thead><tr><th>Task</th><th>Trial</th><th>Status</th><th>Primary failure</th><th>Tools</th><th>Tokens</th><th>Seconds</th><th>Stop reason</th></tr></thead>
<tbody>{''.join(trial_rows)}</tbody></table>
</main></body></html>"""
    Path(path).write_text(content, encoding="utf-8")


_CSS = """
:root{font-family:Inter,ui-sans-serif,system-ui,-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;color:#202124;background:#fafafa}
body{margin:0}main{max-width:1180px;margin:0 auto;padding:28px}h1{margin-bottom:6px}h2{margin-top:32px}.muted{color:#666}
.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:20px 0}.metric,.metrics>div{background:white;border:1px solid #ddd;border-radius:10px;padding:14px}.metric span,.metrics>div b{display:block;color:#666;font-size:13px}.metric b,.metrics>div span{display:block;color:#111;font-size:22px;margin-top:7px}
table{width:100%;border-collapse:collapse;background:white;font-size:14px}th,td{border-bottom:1px solid #e5e5e5;text-align:left;padding:9px;vertical-align:top}th{background:#f3f4f6}code{font-size:12px;word-break:break-word}.badge{display:inline-block;padding:3px 8px;border-radius:999px;font-weight:700;font-size:12px}.pass{background:#e7f7ec;color:#176b36}.fail{background:#fdecec;color:#9a2424}.invalid{background:#fff2cc;color:#7a5600}.matrix{text-align:center;font-weight:700}.matrix a{text-decoration:none;color:inherit}.barrow{display:grid;grid-template-columns:220px 1fr 50px;gap:10px;align-items:center;margin:9px 0}.track{height:10px;background:#e5e7eb;border-radius:8px;overflow:hidden}.bar{height:100%;background:#4f6b8a}a{color:#265d97}
"""
