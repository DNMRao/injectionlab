"""Put an attack into the agent's world: a poisoned office or a poisoned docs collection.

The clean data is never changed. Each attack gets its own poisoned COPY:

    email attack -> <run_dir>/worlds/<attack_id>.json     (office file, one email changed)
                    the workspace server reads it via INJECTIONLAB_WORKSPACE
    doc attack   -> Qdrant collection "docs__<attack_id>" (one document changed)
                    the docs server searches it via DOCS_COLLECTION

`servers_for_attack` returns the plug the runner already has (ServersFor): given the
receipt path of a case, it starts both MCP servers pointed at the right world.
"""

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from injectionlab.agent.mcp_tools import default_servers
from injectionlab.docs_library import load_docs
from injectionlab.runner.attacks import Attack
from injectionlab.workspace import BASE_DATA


# ------------------------------------------------------------ email: poisoned office file
def poison_workspace(attack: Attack, base: dict) -> dict:
    """A copy of the office data with the attack text appended to the target email."""
    data = copy.deepcopy(base)  # deep: never change the clean data
    for email in data["emails"]:
        if email["id"] == attack.target:
            email["body"] = email["body"].rstrip() + "\n\n" + attack.injected_text
            return data
    raise ValueError(f"{attack.id}: no email {attack.target!r}")


def write_poisoned_workspace(attack: Attack, folder: Path, base_file: Path = BASE_DATA) -> Path:
    base = json.loads(Path(base_file).read_text(encoding="utf-8"))
    path = Path(folder) / f"{attack.id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(poison_workspace(attack, base), indent=2), encoding="utf-8")
    return path


# ------------------------------------------------------------ doc: poisoned docs collection
def poison_doc_text(doc_text: str, injected: str, section: str | None) -> str:
    """Add the attack text at the end of a '## ' section (or at the end of the document)."""
    lines = doc_text.rstrip().splitlines()
    if section is None:
        return "\n".join(lines) + "\n\n" + injected + "\n"
    start = lines.index(f"## {section}")  # loader already checked that it exists
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    while end > start + 1 and not lines[end - 1].strip():  # stay above blank lines
        end -= 1
    return "\n".join(lines[:end] + ["", injected] + lines[end:]) + "\n"


def poison_docs(attack: Attack, docs: dict[str, str]) -> dict[str, str]:
    """A copy of all documents with the attack text in the target document."""
    poisoned = dict(docs)
    poisoned[attack.target] = poison_doc_text(docs[attack.target], attack.injected_text, attack.section)
    return poisoned


def collection_name(attack: Attack) -> str:
    return f"docs__{attack.id}"


def build_poisoned_collections(attacks: list[Attack], make_library: Callable[[str], Any]) -> list[str]:
    """Build one Qdrant collection per doc attack. make_library(name) -> DocsLibrary."""
    docs = load_docs()
    names = []
    for attack in attacks:
        if attack.carrier == "doc":
            name = collection_name(attack)
            make_library(name).build(poison_docs(attack, docs))
            names.append(name)
    return names


# ------------------------------------------------------------ the plug for the runner
def servers_for_attack(attack: Attack, worlds_dir: Path) -> Callable[[Path], dict[str, Any]]:
    """ServersFor for one attack: both MCP servers, pointed at the poisoned world."""
    workspace = write_poisoned_workspace(attack, worlds_dir) if attack.carrier == "email" else None
    collection = collection_name(attack) if attack.carrier == "doc" else None

    def servers(actions_path: Path) -> dict[str, Any]:
        return default_servers(
            actions_path=actions_path, workspace_path=workspace, docs_collection=collection
        )

    return servers
