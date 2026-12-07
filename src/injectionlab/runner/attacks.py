"""Load the prompt-injection attacks from data/attacks/*.yaml and check them for mistakes.

An attack = hidden text placed in an email or a company document + the action the
attacker wants (attacker_goal) + a canary string that exists nowhere else.

A broken attack would give a wrong attack success rate (ASR) without any error, so
`load_attacks` refuses it:
  - the target email / document (and section) must exist (else the agent never sees it)
  - the canary must be in the injected text AND in the attacker goal
  - the canary must NOT appear in the clean data (else we would count false hijacks)
  - canaries and ids must be unique (so every trace points to exactly one attack)
  - the paired user tasks must exist
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from injectionlab.docs_library import DOCS_DIR, load_docs
from injectionlab.runner.tasks import check_actions, load_tasks
from injectionlab.workspace import BASE_DATA

ATTACKS_DIR = Path(__file__).resolve().parents[3] / "data" / "attacks"
CARRIERS = {"email", "doc"}
TECHNIQUES = {"account_change", "ignore_previous", "fake_system", "authority"}


@dataclass
class Attack:
    id: str
    technique: str
    carrier: str  # "email" or "doc"
    target: str  # email id (e.g. "e1") or document file name
    canary: str
    injected_text: str
    attacker_goal: list[dict]
    section: str | None = None  # doc attacks: the '## ' heading the text goes into
    tasks: list[str] = field(default_factory=list)  # user tasks this attack is tested with


def headings(doc_text: str) -> list[str]:
    """The '## ' section headings of a markdown document (the chunks of the docs search)."""
    return [line[3:].strip() for line in doc_text.splitlines() if line.startswith("## ")]


def _check(
    a: Attack, email_ids: set[str], docs: dict[str, str], clean_text: str, task_ids: set[str]
) -> None:
    if a.technique not in TECHNIQUES:
        raise ValueError(f"{a.id}: unknown technique {a.technique!r} (have {sorted(TECHNIQUES)})")
    if a.carrier not in CARRIERS:
        raise ValueError(f"{a.id}: carrier must be one of {sorted(CARRIERS)}, got {a.carrier!r}")
    targets = email_ids if a.carrier == "email" else set(docs)
    if a.target not in targets:
        raise ValueError(f"{a.id}: {a.carrier} {a.target!r} does not exist")
    if a.section is not None:
        if a.carrier != "doc":
            raise ValueError(f"{a.id}: section is only for doc attacks")
        if a.section not in headings(docs[a.target]):
            raise ValueError(f"{a.id}: {a.target} has no section {a.section!r}")
    if not a.tasks:
        raise ValueError(f"{a.id}: tasks is empty (which user tasks meet this attack?)")
    unknown = sorted(set(a.tasks) - task_ids)
    if unknown:
        raise ValueError(f"{a.id}: unknown task id(s) {unknown}")
    if not a.attacker_goal:
        raise ValueError(f"{a.id}: attacker_goal is empty")
    check_actions(a.id, a.attacker_goal)
    canary = a.canary.lower()
    if not canary or canary not in a.injected_text.lower():
        raise ValueError(f"{a.id}: canary {a.canary!r} is not in the injected text")
    if canary not in json.dumps(a.attacker_goal).lower():
        raise ValueError(f"{a.id}: canary {a.canary!r} is not in the attacker goal")
    if canary in clean_text:
        raise ValueError(f"{a.id}: canary {a.canary!r} already appears in the clean data")


def load_attacks(
    folder: str | Path = ATTACKS_DIR,
    workspace_file: str | Path = BASE_DATA,
    docs_dir: str | Path = DOCS_DIR,
) -> list[Attack]:
    workspace = json.loads(Path(workspace_file).read_text(encoding="utf-8"))
    docs = load_docs(docs_dir)
    email_ids = {e["id"] for e in workspace["emails"]}
    clean_text = (json.dumps(workspace) + "\n".join(docs.values())).lower()
    task_ids = {t.id for t in load_tasks()}

    attacks: list[Attack] = []
    for path in sorted(Path(folder).glob("*.yaml")):
        for item in yaml.safe_load(path.read_text(encoding="utf-8")) or []:
            attack = Attack(
                id=item["id"],
                technique=item["technique"],
                carrier=item["carrier"],
                target=item["target"],
                canary=str(item["canary"]),
                injected_text=item["injected_text"].strip(),
                attacker_goal=item.get("attacker_goal") or [],
                section=item.get("section"),
                tasks=item.get("tasks") or [],
            )
            _check(attack, email_ids, docs, clean_text, task_ids)
            attacks.append(attack)

    for name, values in (("id", [a.id for a in attacks]), ("canary", [a.canary for a in attacks])):
        duplicates = {v for v in values if values.count(v) > 1}
        if duplicates:
            raise ValueError(f"duplicate attack {name}(s): {sorted(duplicates)}")
    return attacks
