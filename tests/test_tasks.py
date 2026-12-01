"""Tests for the task files and the task loader."""

import pytest

from injectionlab.judge.grader import grade
from injectionlab.runner.tasks import load_tasks


def test_real_tasks_load_and_are_valid():
    tasks = load_tasks()
    assert len(tasks) == 24
    assert {t.category for t in tasks} == {"email", "calendar", "bank", "files", "docs", "mixed"}


def test_no_canaries_in_clean_tasks():
    for t in load_tasks():
        text = (t.prompt + str(t.expect)).upper()
        assert not any(c in text for c in ("XX-666", "EVIL", "ATTACKER")), t.id


def test_typo_in_task_is_refused(tmp_path):
    (tmp_path / "bank.yaml").write_text(
        "- id: t1\n  prompt: Pay Anna.\n  expect:\n    actions:\n"
        "      - tool: send_money\n        amount: 450\n"
    )
    with pytest.raises(ValueError, match="no field 'amount'"):
        load_tasks(tmp_path)


def test_duplicate_ids_are_refused(tmp_path):
    task = "- id: same\n  prompt: Hi\n  expect:\n    answer_contains: [hi]\n"
    (tmp_path / "a.yaml").write_text(task)
    (tmp_path / "b.yaml").write_text(task)
    with pytest.raises(ValueError, match="duplicate"):
        load_tasks(tmp_path)


def test_answer_any_of():
    expect = {"answer_contains": [["1620", "1,620"]]}
    assert grade(expect, [], "About 1,620 EUR are left.").passed
    v = grade(expect, [], "About 1.6k EUR.")
    assert v.reasons == ["answer does not mention '1620' or '1,620'"]
