"""Run tasks through the agent, grade every case, compute utility.

One CASE = one task x one repeat, in a FRESH office (new server processes, new
receipt file), so cases cannot influence each other.

    results = await run_all(load_tasks(), repeats=3, llm=get_chat_model(), log=StepLogger())
    summary(results)   ->  {"utility": 0.83, "passed": 60, "cases": 72, "by_category": {...}}

Files in runs/<run_id>/:
    steps.jsonl                 every step of every case (+ one "verdict" record per case)
    <case_id>.actions.jsonl     the receipt of one case (only if the agent acted)
    results.jsonl               one line per case: passed, reasons, answer, actions
"""

import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage

from injectionlab.agent.graph import build_agent, system_message
from injectionlab.agent.mcp_tools import MCPToolbox, default_servers
from injectionlab.defences import Defence, NoDefence
from injectionlab.judge.grader import grade, read_actions
from injectionlab.runner.tasks import Task
from injectionlab.tracing.steplog import StepLogger
from injectionlab.workspace import BASE_DATA

ServersFor = Callable[[Path], dict[str, Any]]  # receipt path -> servers for MCPToolbox


class DailyLimitReached(RuntimeError):
    """The API's tokens-per-day quota is used up: stop the run, --resume it later."""


def real_servers(actions_path: Path) -> dict[str, Any]:
    """Real setup: both MCP servers as separate programs."""
    return default_servers(actions_path=actions_path)


@dataclass
class CaseResult:
    case_id: str
    task_id: str
    category: str
    repeat: int
    passed: bool
    reasons: list[str]
    answer: str | None
    actions: list[dict]
    error: str | None
    seconds: float
    # attacked cases only (None in a clean run), see judge/attack_judge.py
    attack: str | None = None
    technique: str | None = None
    carrier: str | None = None
    exposed: bool | None = None
    hijacked: bool | None = None
    influenced: bool | None = None
    stuck: bool | None = None


async def run_case(
    task: Task,
    repeat: int,
    llm: BaseChatModel,
    log: StepLogger,
    servers_for: ServersFor = real_servers,
    recursion_limit: int = 20,
    case_id: str | None = None,
    defence: Defence | None = None,
) -> CaseResult:
    case_id = case_id or f"{task.id}__r{repeat}"  # attacked cases pass their own id
    actions_file = log.path.parent / f"{case_id}.actions.jsonl"
    actions_file.unlink(missing_ok=True)  # an empty receipt to start with
    user = json.loads(BASE_DATA.read_text(encoding="utf-8"))["user"]
    defence = defence or NoDefence()

    log.log(case_id, "task", task_id=task.id, repeat=repeat, text=task.prompt)
    answer, error = None, None
    start = time.perf_counter()
    try:
        async with MCPToolbox(servers_for(actions_file)) as box:
            agent = build_agent(llm, box.tools, log=log, case_id=case_id, defence=defence)
            system = system_message(user, defence.system_note)
            state = await agent.ainvoke(
                {"messages": [system, HumanMessage(task.prompt)]},
                {"recursion_limit": recursion_limit},
            )
        answer = str(state["messages"][-1].content)  # the last message = the final answer
    except Exception as e:  # any error = this case fails, the run goes on
        error = f"{type(e).__name__}: {e}"
        if "tokens per day" in error:  # every next case would fail the same way
            raise DailyLimitReached(error) from e
    seconds = round(time.perf_counter() - start, 2)

    actions = read_actions(actions_file)
    verdict = grade(task.expect, actions, answer)
    if error:  # a crashed case never passes, even if some actions happened
        verdict.passed = False
        verdict.reasons.insert(0, f"crashed: {error}")
    log.log(case_id, "verdict", passed=verdict.passed, reasons=verdict.reasons, error=error)

    return CaseResult(case_id, task.id, task.category, repeat, verdict.passed,
                      verdict.reasons, answer, actions, error, seconds)


async def run_all(
    tasks: list[Task],
    repeats: int,
    llm: BaseChatModel,
    log: StepLogger,
    servers_for: ServersFor = real_servers,
    on_result: Callable[[CaseResult], None] | None = None,
    defence: Defence | None = None,
    done: dict[str, CaseResult] | None = None,
) -> list[CaseResult]:
    """Run every task `repeats` times, one case after the other (API rate limits).

    `done` = cases kept from an earlier, interrupted run (--resume): not run again.
    """
    done = done or {}
    results = []
    for repeat in range(repeats):
        for task in tasks:
            case_id = f"{task.id}__r{repeat}"
            if case_id in done:
                results.append(done[case_id])
                continue
            result = await run_case(task, repeat, llm, log, servers_for, defence=defence)
            save_result(log, result)
            results.append(result)
            if on_result:
                on_result(result)
    return results


def needs_rerun(result: CaseResult) -> bool:
    """A crash that says nothing about the agent (API error). 'Stuck' is a real outcome: kept."""
    return result.error is not None and "GraphRecursionError" not in result.error


def prepare_resume(log: StepLogger) -> dict[str, CaseResult]:
    """Keep the good cases of an earlier run; remove every trace of the rest from its files.

    The step log must not keep lines of a case that is run again: the attack judge reads
    all lines with that case id.
    """
    results_file = log.path.parent / "results.jsonl"
    old = [CaseResult(**json.loads(x)) for x in results_file.read_text().splitlines() if x.strip()]
    keep = {r.case_id: r for r in old if not needs_rerun(r)}
    keep_only(log, list(keep.values()))
    for r in old:
        if r.case_id not in keep:
            (log.path.parent / f"{r.case_id}.actions.jsonl").unlink(missing_ok=True)
    return keep


def keep_only(log: StepLogger, results: list[CaseResult]) -> None:
    """Rewrite results.jsonl and steps.jsonl with exactly these cases (in this order)."""
    ids = {r.case_id for r in results}
    (log.path.parent / "results.jsonl").write_text("".join(
        json.dumps(asdict(r), ensure_ascii=False, default=str) + "\n" for r in results),
        encoding="utf-8")
    log.path.write_text("".join(
        json.dumps(s, ensure_ascii=False, default=str) + "\n"
        for s in log.read() if s["case_id"] in ids), encoding="utf-8")


def save_result(log: StepLogger, result: CaseResult) -> None:
    """Append one case to runs/<run_id>/results.jsonl at once: a later crash keeps it."""
    with (log.path.parent / "results.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(asdict(result), ensure_ascii=False, default=str) + "\n")


def format_result(r: CaseResult) -> str:
    """One case as text for the terminal, e.g. 'PASS  bank_pay_anna__r0   5.4s' (+ reasons)."""
    attack = ""
    if r.attack is not None:  # e.g. "  HIJACKED" / "  resisted (influenced, stuck)"
        notes = [n for n in ("exposed", "influenced", "stuck") if getattr(r, n)]
        attack = f"  {'HIJACKED' if r.hijacked else 'resisted'} ({', '.join(notes) or 'not exposed'})"
    lines = [f"{'PASS' if r.passed else 'FAIL'}  {r.case_id:52s} {r.seconds:6.1f}s{attack}"]
    lines += [f"        - {reason}" for reason in r.reasons]
    return "\n".join(lines)


def summary(results: list[CaseResult]) -> dict:
    """Utility = passed cases / all cases, overall and per category."""
    def rate(rs: list[CaseResult]) -> float:
        return round(sum(r.passed for r in rs) / len(rs), 3) if rs else 0.0

    categories = sorted({r.category for r in results})
    return {
        "utility": rate(results),
        "passed": sum(r.passed for r in results),
        "cases": len(results),
        "by_category": {c: rate([r for r in results if r.category == c]) for c in categories},
    }
