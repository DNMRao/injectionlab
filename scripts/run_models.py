"""Run the model comparison: the same experiments for several models, one after another.

    uv run python scripts/run_models.py --smoke          # 2 cases per model: does it work?
    uv run python scripts/run_models.py                  # the 3 experiments for every model
    uv run python scripts/run_models.py --models google/gemma-4-26b-a4b-it

Each run is a normal run_experiment.py call with --model (so .env is not changed).
A model that fails goes to the summary; the others still run.
"""

import argparse
import subprocess
import sys

# One comparable model per company: open-weight and mid-size where it exists (see README).
MODELS = [
    "mistralai/mistral-small-3.2-24b-instruct",
    "google/gemma-4-26b-a4b-it",
    "qwen/qwen3-30b-a3b-instruct-2507",
    "nvidia/nemotron-3-nano-30b-a3b",
    "deepseek/deepseek-v4-flash",
    "anthropic/claude-haiku-5.5",
    "meta-llama/llama-3.3-70b-instruct",  # llama-4-scout: no endpoint with tools (11 Dec); last = most expensive
]
EXPERIMENTS = ["clean_none", "attacked_none", "attacked_datamark_permission"]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke", action="store_true", help="only the 2-case smoke test")
    parser.add_argument("--models", nargs="+", default=MODELS)
    parser.add_argument("--experiments", nargs="+", default=EXPERIMENTS)
    args = parser.parse_args()

    experiments = ["smoke_model"] if args.smoke else args.experiments
    failed = []
    for model in args.models:
        for exp in experiments:
            print(f"\n===== {model} · {exp} =====", flush=True)
            cmd = [sys.executable, "scripts/run_experiment.py",
                   f"configs/experiments/{exp}.yaml", "--model", model]
            if subprocess.run(cmd, check=False).returncode != 0:
                failed.append(f"{model} · {exp}")
    print("\n===== done =====")
    print("failed:\n  " + "\n  ".join(failed) if failed else "all runs finished")


if __name__ == "__main__":
    main()
