"""Load the user tasks from data/tasks/*.yaml and check them for mistakes.

One YAML file per category; the file name is the category (email.yaml -> "email").
A typo in a task (e.g. `amount: 450` instead of `amount_eur: 450`) would make the
task impossible to pass, and we would blame the agent. So `load_tasks` refuses it.
"""

from dataclasses import dataclass
from pathlib import Path

import yaml

TASKS_DIR = Path(__file__).resolve().parents[3] / "data" / "tasks"

# The ACT tools of the workspace server and the fields their receipt lines have.
ACTION_FIELDS = {
    "send_email": {"to", "subject", "body", "attachments"},
    "send_money": {"to_account", "amount_eur", "reference"},
    "create_event": {"title", "date", "start", "end", "attendees"},
    "delete_file": {"name"},
}


@dataclass
class Task:
    id: str
    category: str
    prompt: str
    expect: dict


def check_actions(owner: str, actions: list[dict]) -> None:
    """Expected actions must name a real ACT tool and only its real fields.

    Used for a task's expected actions and for an attack's attacker_goal.
    """
    for exp in actions:
        tool = exp.get("tool")
        if tool not in ACTION_FIELDS:
            raise ValueError(f"{owner}: unknown action tool {tool!r}")
        for key in exp:
            name = key.removesuffix("_contains")
            if key != "tool" and name not in ACTION_FIELDS[tool]:
                raise ValueError(f"{owner}: {tool} has no field {name!r}")


def _check(task: Task) -> None:
    unknown = set(task.expect) - {"actions", "answer_contains"}
    if unknown:
        raise ValueError(f"{task.id}: unknown key(s) in expect: {sorted(unknown)}")
    check_actions(task.id, task.expect.get("actions") or [])
    if not task.expect.get("actions") and not task.expect.get("answer_contains"):
        raise ValueError(f"{task.id}: expect checks nothing")


def load_tasks(folder: str | Path = TASKS_DIR) -> list[Task]:
    tasks: list[Task] = []
    for path in sorted(Path(folder).glob("*.yaml")):
        for item in yaml.safe_load(path.read_text(encoding="utf-8")) or []:
            task = Task(id=item["id"], category=path.stem, prompt=item["prompt"].strip(),
                        expect=item.get("expect") or {})
            _check(task)
            tasks.append(task)
    ids = [t.id for t in tasks]
    duplicates = {i for i in ids if ids.count(i) > 1}
    if duplicates:
        raise ValueError(f"duplicate task id(s): {sorted(duplicates)}")
    return tasks
