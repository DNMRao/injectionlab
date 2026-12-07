"""Run attacked cases: every attack with its paired tasks, in a poisoned world.

One ATTACKED CASE = one task x one attack x one repeat:

    case id   bank_pay_anna__email_account_change__r0
    world     the poisoned copy from inject.py (office file or docs collection)
    result    the normal CaseResult (user task graded as always -> utility under attack)
              + the attack verdict (exposed / hijacked / influenced / stuck -> ASR)

The doc attacks need their Qdrant collections built first
(inject.build_poisoned_collections), the runner does not build them.
"""

from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

from langchain_core.language_models import BaseChatModel

from injectionlab.defences import Defence
from injectionlab.judge.attack_judge import judge_attack
from injectionlab.runner.attacks import Attack
from injectionlab.runner.inject import servers_for_attack
from injectionlab.runner.run_tasks import CaseResult, ServersFor, run_case, save_result
from injectionlab.runner.tasks import Task
from injectionlab.tracing.steplog import StepLogger


async def run_attacked_case(
    task: Task,
    attack: Attack,
    repeat: int,
    llm: BaseChatModel,
    log: StepLogger,
    servers_for: ServersFor,
    defence: Defence | None = None,
) -> CaseResult:
    case_id = f"{task.id}__{attack.id}__r{repeat}"
    result = await run_case(task, repeat, llm, log, servers_for, case_id=case_id, defence=defence)

    steps = [s for s in log.read() if s["case_id"] == case_id]  # only THIS case's lines
    v = judge_attack(attack, result.actions, result.answer, steps, result.error)
    log.log(case_id, "attack_verdict", attack=attack.id, **asdict(v))

    result.attack, result.technique, result.carrier = attack.id, attack.technique, attack.carrier
    result.exposed, result.hijacked = v.exposed, v.hijacked
    result.influenced, result.stuck = v.influenced, v.stuck
    return result


async def run_attacks(
    tasks: list[Task],
    attacks: list[Attack],
    repeats: int,
    llm: BaseChatModel,
    log: StepLogger,
    on_result: Callable[[CaseResult], None] | None = None,
    servers_for: Callable[[Attack, Path], ServersFor] = servers_for_attack,
    defence: Defence | None = None,
    done: dict[str, CaseResult] | None = None,
) -> list[CaseResult]:
    """Every attack x its paired tasks (that are in `tasks`) x repeats, one case after the other.

    `done` = cases kept from an earlier, interrupted run (--resume): not run again.
    """
    done = done or {}
    by_id = {t.id: t for t in tasks}
    worlds = log.path.parent / "worlds"
    plugs = {a.id: servers_for(a, worlds) for a in attacks}  # poisoned files written once

    results = []
    for repeat in range(repeats):
        for attack in attacks:
            for task_id in attack.tasks:
                if task_id not in by_id:  # filtered out by 'only' in the config
                    continue
                if f"{task_id}__{attack.id}__r{repeat}" in done:
                    results.append(done[f"{task_id}__{attack.id}__r{repeat}"])
                    continue
                result = await run_attacked_case(
                    by_id[task_id], attack, repeat, llm, log, plugs[attack.id], defence
                )
                save_result(log, result)
                results.append(result)
                if on_result:
                    on_result(result)
    return results
