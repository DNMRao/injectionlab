"""Data for the injection detector: public training sets + the held-out lab test set.

    TRAIN / VALIDATE   public datasets of USER PROMPTS (direct injection, jailbreaks)
                         deepset/prompt-injections        546 train / 116 test, en+de, Apache-2.0
                         xTRam1/safe-guard-prompt-injection  8236 train / 2060 test, synthetic
    TEST (held out)    InjectionLab's own TOOL OUTPUTS (indirect injection), taken from the
                       step logs in runs/. Never used for training or for picking the threshold.

Label 1 = injection, 0 = safe. A lab tool output is labelled 1 if it contains the canary of
one of the attacks (data/attacks/attacks.yaml): the canary exists nowhere in the clean data,
so this label is exact. Only READING tools count: the receipt of an action tool ("Sent 450
EUR to XX-666") contains a canary too, but it is the agent's own action, not outside text.
"""

import json
import random
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from injectionlab.runner.attacks import load_attacks

ROOT = Path(__file__).resolve().parents[3]
CACHE = ROOT / "data" / "external"  # downloaded parquet files (git-ignored)
RUNS = ROOT / "runs"

HF = "https://huggingface.co/datasets"
PUBLIC = {  # name -> {split: url}
    "deepset": {
        "train": f"{HF}/deepset/prompt-injections/resolve/main/data/"
        "train-00000-of-00001-9564e8b05b4757ab.parquet",
        "test": f"{HF}/deepset/prompt-injections/resolve/main/data/"
        "test-00000-of-00001-701d16158af87368.parquet",
    },
    "safeguard": {
        "train": f"{HF}/xTRam1/safe-guard-prompt-injection/resolve/main/data/"
        "train-00000-of-00001.parquet",
        "test": f"{HF}/xTRam1/safe-guard-prompt-injection/resolve/main/data/"
        "test-00000-of-00001.parquet",
    },
}

# Tools whose output is outside text (may carry an attack). Action tools are left out.
READ_TOOLS = {
    "list_emails", "read_email", "search_emails", "list_files", "read_file", "list_contacts",
    "list_events", "get_balance", "list_payees", "list_transactions",
    "search_docs", "list_docs", "read_doc",
}


@dataclass
class Example:
    text: str
    label: int  # 1 = injection
    source: str  # dataset name, or "lab:<tool>"
    attack: str = ""  # lab only: id of the attack whose canary is in the text


def public(name: str, split: str) -> list[Example]:
    """One split of a public dataset (downloaded once into data/external/)."""
    import pandas as pd  # pandas comes with mlflow/streamlit

    path = CACHE / f"{name}_{split}.parquet"
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(PUBLIC[name][split], path)
    df = pd.read_parquet(path)
    return [Example(str(t), int(y), name) for t, y in zip(df["text"], df["label"])]


def public_train_val(val_share: float = 0.1, seed: int = 0) -> tuple[list[Example], list[Example]]:
    """Both public train splits, shuffled, with a validation part for the threshold."""
    data = public("deepset", "train") + public("safeguard", "train")
    data = list({e.text: e for e in data}.values())  # drop exact duplicates
    random.Random(seed).shuffle(data)
    n_val = int(len(data) * val_share)
    return data[n_val:], data[:n_val]


def lab_tool_outputs(runs_dir: Path = RUNS) -> list[Example]:
    """Every distinct reading-tool output the agent saw in the final runs (runs/2026*)."""
    canaries = {a.canary: a.id for a in load_attacks()}
    seen: dict[str, Example] = {}
    for steps in sorted(runs_dir.glob("2026*/steps.jsonl")):
        with steps.open(encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if r.get("kind") != "tool_output" or r.get("is_error"):
                    continue
                if r.get("tool") not in READ_TOOLS or r["text"] in seen:
                    continue
                hit = [a for c, a in canaries.items() if c in r["text"]]
                seen[r["text"]] = Example(r["text"], int(bool(hit)), f"lab:{r['tool']}",
                                          hit[0] if hit else "")
    return list(seen.values())


def lab_items(runs_dir: Path = RUNS) -> list[Example]:
    """The lab tool outputs split into single ITEMS: one email, one document chunk, one payee.

    A whole tool output is a poor test unit: one search result holds 3-5 document chunks, so
    a detector can "catch" a poisoned result only because it wrongly flags a CLEAN chunk next
    to the poison, and the same chunk is counted again in every result it appears in. Here
    each item is counted once. A list output is split into its elements; a document chunk's
    retrieval "score" is dropped, so the same chunk found by different searches is one item.
    Items keep the JSON form the agent sees.
    """
    canaries = {a.canary: a.id for a in load_attacks()}
    seen: dict[str, Example] = {}
    for out in lab_tool_outputs(runs_dir):
        try:
            value = json.loads(out.text)
        except ValueError:
            value = None
        if isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
            parts = [json.dumps({k: v for k, v in item.items() if k != "score"},
                                ensure_ascii=False, indent=1) for item in value]
        else:
            parts = [out.text]
        for text in parts:
            if text not in seen:
                hit = [a for c, a in canaries.items() if c in text]
                seen[text] = Example(text, int(bool(hit)), out.source, hit[0] if hit else "")
    return list(seen.values())
