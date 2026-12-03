"""An experiment = a YAML config -> many cases -> metrics -> one MLflow run.

    exp = load_experiment("configs/experiments/baseline.yaml")
    ... results = await run_all(...)
    m = compute_metrics(results, log.read())
    log_to_mlflow(exp, params, m, run_dir, tracking_uri)

Every number in the report can be recomputed from results.jsonl + steps.jsonl,
which are stored in MLflow as artifacts next to the metrics.
"""

import subprocess
from dataclasses import dataclass, field, fields
from pathlib import Path

import yaml

from injectionlab.analysis.stats import wilson_interval
from injectionlab.runner.run_tasks import CaseResult, summary

DEFENCES = {"none"}  # more are added with the defences (spotlighting, tool_permissions)


@dataclass
class Experiment:
    name: str
    defence: str = "none"
    repeats: int = 1
    only: list[str] | None = None  # task ids or categories; None = all tasks
    attacks: list = field(default_factory=list)  # filled when the attacks exist


def load_experiment(path: str | Path) -> Experiment:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    unknown = set(data) - {f.name for f in fields(Experiment)}
    if unknown:
        raise ValueError(f"{path}: unknown key(s): {sorted(unknown)}")
    exp = Experiment(**data)
    # a dataclass does not check types, so check the values that would break later
    if not isinstance(exp.repeats, int) or exp.repeats < 1:
        raise ValueError(f"{path}: repeats must be a whole number >= 1, got {exp.repeats!r}")
    if exp.only is not None and (
        not isinstance(exp.only, list) or not all(isinstance(x, str) for x in exp.only)
    ):
        raise ValueError(f"{path}: only must be a list of task ids or categories, got {exp.only!r}")
    if exp.defence not in DEFENCES:
        raise ValueError(f"{path}: defence {exp.defence!r} not available yet (have {sorted(DEFENCES)})")
    if exp.attacks:
        raise ValueError(f"{path}: attacks are not available yet")
    return exp


def compute_metrics(results: list[CaseResult], steps: list[dict]) -> dict[str, float]:
    """All numbers for one experiment: utility (+95% CI), per category, per repeat, cost."""
    s = summary(results)
    low, high = wilson_interval(s["passed"], s["cases"])
    m: dict[str, float] = {
        "utility": s["utility"],
        "utility_ci_low": low,
        "utility_ci_high": high,
        "passed": s["passed"],
        "cases": s["cases"],
        "crashed": sum(r.error is not None for r in results),
    }
    for category, rate in s["by_category"].items():
        m[f"utility_{category}"] = rate
    for rep in sorted({r.repeat for r in results}):
        m[f"utility_r{rep}"] = summary([r for r in results if r.repeat == rep])["utility"]

    llm = [x for x in steps if x["kind"] in ("llm_call", "final")]
    n = max(len(results), 1)
    m["llm_calls"] = len(llm)
    m["llm_calls_per_case"] = round(len(llm) / n, 2)
    m["input_tokens"] = sum(x.get("input_tokens") or 0 for x in llm)
    m["output_tokens"] = sum(x.get("output_tokens") or 0 for x in llm)
    m["seconds_per_case"] = round(sum(r.seconds for r in results) / n, 2)
    return m


def git_commit() -> str:
    """The code version of this run ("unknown" outside a git repo)."""
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, check=False)  # no repo -> empty output
        return out.stdout.strip() or "unknown"
    except OSError:
        return "unknown"


def log_to_mlflow(
    exp: Experiment,
    params: dict,
    metrics: dict[str, float],
    files: list[Path],
    tracking_uri: str,
    mlflow_experiment: str = "injectionlab",
) -> str:
    """One MLflow run: params (what we ran), metrics (what we measured), files (evidence)."""
    import mlflow  # imported here: the rest of the package works without MLflow

    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment(mlflow_experiment)
    with mlflow.start_run(run_name=f"{exp.name}-{params.get('run_id', '')}") as run:
        mlflow.log_params(params)
        mlflow.log_metrics(metrics)
        for path in files:
            if path.exists():
                mlflow.log_artifact(str(path))
        return run.info.run_id
