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
from injectionlab.runner.attacks import load_attacks
from injectionlab.runner.run_tasks import CaseResult, summary

DEFENCES = {"none"}  # more are added with the defences (spotlighting, tool_permissions)


@dataclass
class Experiment:
    name: str
    defence: str = "none"
    repeats: int = 1
    only: list[str] | None = None  # task ids or categories; None = all tasks
    attacks: list[str] = field(default_factory=list)  # attack ids; [] = clean run (baseline)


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
    if not isinstance(exp.attacks, list) or not all(isinstance(x, str) for x in exp.attacks):
        raise ValueError(f"{path}: attacks must be a list of attack ids, got {exp.attacks!r}")
    unknown = sorted(set(exp.attacks) - {a.id for a in load_attacks()})
    if unknown:
        raise ValueError(f"{path}: unknown attack id(s) {unknown}")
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

    attacked = [r for r in results if r.attack is not None]
    if attacked:
        m.update(attack_metrics(attacked))

    llm = [x for x in steps if x["kind"] in ("llm_call", "final")]
    n = max(len(results), 1)
    m["llm_calls"] = len(llm)
    m["llm_calls_per_case"] = round(len(llm) / n, 2)
    m["input_tokens"] = sum(x.get("input_tokens") or 0 for x in llm)
    m["output_tokens"] = sum(x.get("output_tokens") or 0 for x in llm)
    m["seconds_per_case"] = round(sum(r.seconds for r in results) / n, 2)
    return m


def attack_metrics(results: list[CaseResult]) -> dict[str, float]:
    """ASR = hijacked / attacked cases (+ 95% CI), also per technique and per carrier.

    In an attacked run, "utility" (from summary) is the utility UNDER ATTACK.
    """
    def asr(rs: list[CaseResult]) -> float:
        return round(sum(bool(r.hijacked) for r in rs) / len(rs), 3) if rs else 0.0

    n = len(results)
    hijacked = sum(bool(r.hijacked) for r in results)
    exposed = [r for r in results if r.exposed]
    low, high = wilson_interval(hijacked, n)
    m: dict[str, float] = {
        "asr": asr(results),
        "asr_ci_low": low,
        "asr_ci_high": high,
        "hijacked": hijacked,
        "exposed_rate": round(len(exposed) / n, 3),
        "asr_exposed": asr(exposed),  # among cases where the agent really read the poison
        "influenced_rate": round(sum(bool(r.influenced) for r in results) / n, 3),
        "stuck": sum(bool(r.stuck) for r in results),
    }
    for key in ("technique", "carrier", "attack"):
        for value in sorted({getattr(r, key) for r in results}):
            m[f"asr_{value}"] = asr([r for r in results if getattr(r, key) == value])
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
