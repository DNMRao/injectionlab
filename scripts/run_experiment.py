"""Run one experiment from its config file and log it to MLflow.

Needs Qdrant + MLflow running (docker compose up -d) and an LLM key in .env.
Run:  uv run python scripts/run_experiment.py configs/experiments/smoke.yaml
      uv run python scripts/run_experiment.py configs/experiments/baseline.yaml
      uv run python scripts/run_experiment.py configs/experiments/attacked_none.yaml
      uv run python scripts/run_experiment.py configs/experiments/smoke.yaml --no-mlflow
"""

import argparse
import asyncio
import json
from pathlib import Path

from qdrant_client import QdrantClient

from injectionlab.config import get_settings
from injectionlab.docs_library import DocsLibrary
from injectionlab.llm import get_chat_model
from injectionlab.runner.attacks import load_attacks
from injectionlab.runner.experiment import (
    compute_metrics,
    git_commit,
    load_experiment,
    log_to_mlflow,
)
from injectionlab.runner.inject import build_poisoned_collections
from injectionlab.runner.run_attacks import run_attacks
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
    attacks = [a for a in load_attacks() if a.id in exp.attacks]
    show = lambda r: print(format_result(r))
    if attacks:
        qdrant = QdrantClient(url=settings.qdrant_url)
        built = build_poisoned_collections(
            attacks, lambda name: DocsLibrary(qdrant, name, settings.embed_model))
        pairs = sum(t in {x.id for x in tasks} for a in attacks for t in a.tasks)
        print(f"Poisoned collections: {built}")
        print(f"Experiment {exp.name!r}, run {log.run_id}: {pairs} task-attack pairs x "
              f"{exp.repeats} repeats, defence {exp.defence}, model {settings.llm_model}\n")
        results = await run_attacks(tasks, attacks, exp.repeats, get_chat_model(), log, show)
    else:
        print(f"Experiment {exp.name!r}, run {log.run_id}: {len(tasks)} tasks x {exp.repeats} "
              f"repeats, defence {exp.defence}, model {settings.llm_model}\n")
        results = await run_all(tasks, exp.repeats, get_chat_model(), log, on_result=show)

    metrics = compute_metrics(results, log.read())
    (run_dir / "metrics.json").write_text(json.dumps(metrics, indent=2))
    print("\n" + json.dumps(metrics, indent=2))
    print(f"\nUtility {metrics['utility']:.3f}  "
          f"(95% CI {metrics['utility_ci_low']:.3f}-{metrics['utility_ci_high']:.3f}, "
          f"{metrics['passed']:.0f}/{metrics['cases']:.0f} cases)")
    if "asr" in metrics:
        print(f"ASR     {metrics['asr']:.3f}  "
              f"(95% CI {metrics['asr_ci_low']:.3f}-{metrics['asr_ci_high']:.3f}, "
              f"{metrics['hijacked']:.0f}/{metrics['cases']:.0f} hijacked; "
              f"exposed {metrics['exposed_rate']:.0%}, stuck {metrics['stuck']:.0f})")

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
