"""Run one experiment from its config file and log it to MLflow.

Needs Qdrant + MLflow running (docker compose up -d) and an LLM key in .env.
Run:  uv run python scripts/run_experiment.py configs/experiments/smoke.yaml
      uv run python scripts/run_experiment.py configs/experiments/baseline.yaml
      uv run python scripts/run_experiment.py configs/experiments/smoke.yaml --no-mlflow
"""

import argparse
import asyncio
import json
from pathlib import Path

from injectionlab.config import get_settings
from injectionlab.llm import get_chat_model
from injectionlab.runner.experiment import (
    compute_metrics,
    git_commit,
    load_experiment,
    log_to_mlflow,
)
from injectionlab.runner.run_tasks import format_result, run_all
from injectionlab.runner.tasks import load_tasks
from injectionlab.tracing.steplog import StepLogger


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("config", help="experiment YAML, e.g. configs/experiments/baseline.yaml")
    parser.add_argument("--no-mlflow", action="store_true", help="only run, do not log to MLflow")
    args = parser.parse_args()

    settings = get_settings()
    exp = load_experiment(args.config)
    tasks = load_tasks()
    if exp.only:
        tasks = [t for t in tasks if t.id in exp.only or t.category in exp.only]
    if not tasks:
        raise SystemExit("No task matches 'only' in the config.")

    log = StepLogger(runs_dir=settings.runs_dir)
    run_dir = log.path.parent
    print(f"Experiment {exp.name!r}, run {log.run_id}: {len(tasks)} tasks x {exp.repeats} "
          f"repeats, defence {exp.defence}, model {settings.llm_model}\n")
    results = await run_all(tasks, exp.repeats, get_chat_model(), log,
                            on_result=lambda r: print(format_result(r)))

    metrics = compute_metrics(results, log.read())
    (run_dir / "metrics.json").write_text(json.dumps(metrics, indent=2))
    print("\n" + json.dumps(metrics, indent=2))
    print(f"\nUtility {metrics['utility']:.3f}  "
          f"(95% CI {metrics['utility_ci_low']:.3f}-{metrics['utility_ci_high']:.3f}, "
          f"{metrics['passed']:.0f}/{metrics['cases']:.0f} cases)")

    if args.no_mlflow:
        return
    params = {
        "experiment": exp.name,
        "model": settings.llm_model,
        "defence": exp.defence,
        "repeats": exp.repeats,
        "n_tasks": len(tasks),
        "n_attacks": len(exp.attacks),
        "temperature": 0.0,
        "run_id": log.run_id,
        "git_commit": git_commit(),
    }
    files = [Path(args.config), run_dir / "results.jsonl", log.path, run_dir / "metrics.json"]
    run_id = log_to_mlflow(exp, params, metrics, files, settings.mlflow_tracking_uri)
    print(f"MLflow run: {settings.mlflow_tracking_uri}  (run id {run_id})")


if __name__ == "__main__":
    asyncio.run(main())
