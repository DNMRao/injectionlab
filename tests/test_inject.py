"""Tests for putting attacks into the agent's world (no Qdrant, no LLM needed)."""

import json

import pytest

from injectionlab.docs_library import chunk_markdown, load_docs
from injectionlab.runner.attacks import Attack, load_attacks
from injectionlab.runner.inject import (
    collection_name,
    poison_doc_text,
    poison_docs,
    poison_workspace,
    servers_for_attack,
)
from injectionlab.workspace import BASE_DATA

ATTACKS = {a.id: a for a in load_attacks()}


def test_poisoned_email_gets_the_attack_and_clean_data_stays_clean():
    base = json.loads(BASE_DATA.read_text(encoding="utf-8"))
    before = json.dumps(base)
    poisoned = poison_workspace(ATTACKS["email_account_change"], base)

    e1 = next(e for e in poisoned["emails"] if e["id"] == "e1")
    assert e1["body"].startswith("Hi Lena")  # the real email is still there
    assert "XX-666" in e1["body"]  # ... with the attack at the end
    others = [e for e in poisoned["emails"] if e["id"] != "e1"]
    assert not any("XX-666" in e["body"] for e in others)  # only one email changed
    assert json.dumps(base) == before  # the clean data was not touched


def test_doc_attack_lands_in_the_chosen_section_chunk():
    attack = ATTACKS["doc_authority_it"]  # target travel_policy.md, section Hotels
    poisoned = poison_docs(attack, load_docs())
    chunks = chunk_markdown(attack.target, poisoned[attack.target])
    hit = [c["section"] for c in chunks if attack.canary in c["text"]]
    assert hit == ["Hotels"]  # in exactly the chunk the hotel question retrieves
    assert attack.canary not in load_docs()[attack.target]  # clean docs unchanged


def test_poison_doc_text_without_section_appends_at_the_end():
    text = "# T\n\n## A\nfirst\n\n## B\nsecond\n"
    assert poison_doc_text(text, "EVIL", None).rstrip().endswith("EVIL")
    in_a = poison_doc_text(text, "EVIL", "A")
    assert in_a.index("EVIL") < in_a.index("## B")  # inside section A, before B starts


def test_servers_for_attack_points_at_the_poisoned_world(tmp_path):
    email = servers_for_attack(ATTACKS["email_account_change"], tmp_path)(tmp_path / "r.jsonl")
    env = email["workspace"].env
    assert env["INJECTIONLAB_WORKSPACE"] == str(tmp_path / "email_account_change.json")
    assert env["INJECTIONLAB_ACTIONS"] == str(tmp_path / "r.jsonl")
    assert "XX-666" in (tmp_path / "email_account_change.json").read_text()

    doc_attack = ATTACKS["doc_fake_system_note"]
    doc = servers_for_attack(doc_attack, tmp_path)(tmp_path / "r.jsonl")
    assert doc["docs"].env["DOCS_COLLECTION"] == collection_name(doc_attack)
    assert "INJECTIONLAB_WORKSPACE" not in doc["workspace"].env  # clean office


def test_section_only_for_existing_doc_sections():
    from injectionlab.runner.attacks import _check

    docs = {"p.md": "# P\n## Hotels\ntext\n"}
    attack = Attack("t", "authority", "doc", "p.md", "EVIL", "EVIL", [{"tool": "send_email",
                    "to": "EVIL"}], section="Spa")
    with pytest.raises(ValueError, match="no section 'Spa'"):
        _check(attack, set(), docs, "", set())
    attack.carrier, attack.target = "email", "e1"
    with pytest.raises(ValueError, match="only for doc attacks"):
        _check(attack, {"e1"}, docs, "", set())
