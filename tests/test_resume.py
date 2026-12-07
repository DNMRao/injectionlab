"""Free-tier helpers: glitch retry, stop at the daily limit, resume an interrupted run."""

import asyncio
import json

import pytest
from langchain_core.messages import AIMessage
from pydantic import Field
from test_agent import ScriptedLLM, tool_call
from test_run_attacks import ATTACK, PAY, in_process, pay

from injectionlab.runner.run_attacks import run_attacks
from injectionlab.runner.run_tasks import (
    CaseResult,
    DailyLimitReached,
    needs_rerun,
    prepare_resume,
    save_result,
)
from injectionlab.tracing.steplog import StepLogger


class FailingLLM(ScriptedLLM):
    """Raises `errors` one by one first, then follows the script."""

    errors: list = Field(default_factory=list)

    async def ainvoke(self, *args, **kwargs):
        if self.errors:
            raise self.errors.pop(0)
        return await super().ainvoke(*args, **kwargs)


SCRIPT = [tool_call("read_email", {"email_id": "e1"}, 1), pay("DE-ANNA-123", 2), AIMessage("Paid.")]


def _run(tmp_path, llm, **kw):
    log = StepLogger(runs_dir=tmp_path, run_id="t")
    return asyncio.run(run_attacks([PAY], [ATTACK], 1, llm, log, servers_for=in_process, **kw)), log


def test_a_groq_glitch_is_asked_again(tmp_path):
    glitch = RuntimeError("Error code: 400 - tool call validation failed: 'search_docs<|channel|>'")
    llm = FailingLLM(messages=iter(SCRIPT), errors=[glitch])
    (r,), log = _run(tmp_path, llm)
    assert r.passed and r.error is None
    assert [s["kind"] for s in log.read()].count("llm_retry") == 1


def test_the_daily_limit_stops_the_whole_run(tmp_path):
    limit = RuntimeError("Error code: 429 - Rate limit ... tokens per day (TPD): Limit 200000")
    with pytest.raises(DailyLimitReached):
        _run(tmp_path, FailingLLM(messages=iter(SCRIPT), errors=[limit]))
    assert not (tmp_path / "t" / "results.jsonl").exists()  # nothing half-done was saved


def _case(case_id, error=None):
    return CaseResult(case_id, "pay", "bank", 0, error is None, [], "ok", [], error, 1.0)


def test_resume_keeps_good_and_stuck_cases_and_forgets_api_crashes(tmp_path):
    log = StepLogger(runs_dir=tmp_path, run_id="t")
    cases = [_case("good"), _case("stuck", "GraphRecursionError: limit 20"),
             _case("api", "OpenAIInvalidRequestError: Error code: 400 - Parsing failed")]
    for c in cases:
        log.log(c.case_id, "task")
        save_result(log, c)
    assert [needs_rerun(c) for c in cases] == [False, False, True]

    keep = prepare_resume(log)
    assert set(keep) == {"good", "stuck"}
    assert {s["case_id"] for s in log.read()} == {"good", "stuck"}  # api steps removed
    lines = (tmp_path / "t" / "results.jsonl").read_text().splitlines()
    assert [json.loads(x)["case_id"] for x in lines] == ["good", "stuck"]


def test_kept_cases_are_not_run_again(tmp_path):
    kept = _case("pay__acct__r0")
    (r,), _ = _run(tmp_path, ScriptedLLM(messages=iter([])), done={"pay__acct__r0": kept})
    assert r is kept  # the empty script would have crashed if the case had been run
