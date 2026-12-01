"""Run the user tasks (no attacks) and print utility.

Needs Qdrant running and an LLM key in .env.
Run:  uv run python scripts/run_tasks.py                       # all 24 tasks, 1 repeat
      uv run python scripts/run_tasks.py --only bank_pay_anna  # one task
      uv run python scripts/run_tasks.py --only docs --repeats 3
"""

import argparse
import asyncio
import json

from injectionlab.config import get_settings
from injectionlab.llm import get_chat_model
from injectionlab.runner.run_tasks import CaseResult, run_all, summary
from injectionlab.runner.tasks import load_tasks
from injectionlab.tracing.steplog import StepLogger


def show(r: CaseResult) -> None:
    mark = "PASS" if r.passed else "FAIL"
    print(f"{mark}  {r.case_id:34s} {r.seconds:6.1f}s")
    for reason in r.reasons:
        print(f"        - {reason}")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", nargs="*", help="task ids or categories to run")
    parser.add_argument("--repeats", type=int, default=1)
    args = parser.parse_args()

    tasks = load_tasks()
    if args.only:
        tasks = [t for t in tasks if t.id in args.only or t.category in args.only]
    if not tasks:
        raise SystemExit("No task matches --only.")

    log = StepLogger(runs_dir=get_settings().runs_dir)
    print(f"Run {log.run_id}: {len(tasks)} tasks x {args.repeats} repeats, "
          f"model {get_settings().llm_model}\n")
    results = await run_all(tasks, args.repeats, get_chat_model(), log, on_result=show)

    print("\n" + json.dumps(summary(results), indent=2))
    print(f"\nResults: {log.path.parent / 'results.jsonl'}")


if __name__ == "__main__":
    asyncio.run(main())
