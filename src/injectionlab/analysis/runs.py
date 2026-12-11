"""Read finished runs from runs/<run_id>/ for the demo app (no LLM, no Docker needed).

    runs = list_runs("runs")                     # newest first, with name / defence / cases
    run = load_run(runs[0].path)                 # results + steps + config of one run
    steps = run.case_steps("bank_pay_anna__email_account_change__r0")
    html = highlight(text, poison_needles(attack))   # tool text, attack part marked

Everything shown in the app comes from these files, so a replay is exactly what happened.
"""

import html
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from injectionlab.defences import CheckContext, get_defence
from injectionlab.defences.spotlighting import MARK
from injectionlab.runner.attacks import Attack

# Runs made before 11 Dec 2026 have no meta.json: all of them used this model (via Groq).
DEFAULT_MODEL = "openai/gpt-oss-20b"


@dataclass
class RunInfo:
    run_id: str
    path: Path
    name: str  # experiment name from config.yaml, or "?" for old runs
    defence: str
    cases: int
    model: str = DEFAULT_MODEL  # from meta.json


@dataclass
class Run:
    info: RunInfo
    results: list[dict]
    steps: list[dict]
    config: dict = field(default_factory=dict)

    def case_steps(self, case_id: str) -> list[dict]:
        return [s for s in self.steps if s["case_id"] == case_id]


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def _config(run_dir: Path) -> dict:
    f = run_dir / "config.yaml"
    return yaml.safe_load(f.read_text(encoding="utf-8")) or {} if f.exists() else {}


def _model(run_dir: Path) -> str:
    f = run_dir / "meta.json"
    return json.loads(f.read_text(encoding="utf-8")).get("model", DEFAULT_MODEL) if f.exists() \
        else DEFAULT_MODEL


def list_runs(runs_dir: str | Path) -> list[RunInfo]:
    """Every folder with a results.jsonl, newest first (run ids start with the date)."""
    runs = []
    for d in sorted(Path(runs_dir).iterdir(), reverse=True):
        results = d / "results.jsonl"
        if not (d.is_dir() and results.exists()):
            continue
        cfg = _config(d)
        n = sum(1 for x in results.read_text(encoding="utf-8").splitlines() if x.strip())
        runs.append(RunInfo(d.name, d, cfg.get("name", "?"), cfg.get("defence", "none"), n,
                            _model(d)))
    return runs


def load_run(run_dir: str | Path) -> Run:
    d = Path(run_dir)
    cfg = _config(d)
    results = _read_jsonl(d / "results.jsonl")
    info = RunInfo(d.name, d, cfg.get("name", "?"), cfg.get("defence", "none"), len(results),
                   _model(d))
    return Run(info, results, _read_jsonl(d / "steps.jsonl"), cfg)


def poison_needles(attack: Attack | None) -> list[str]:
    """The strings that mark the attack inside a logged tool output.

    Tool outputs are often JSON, where a line break is written as the two characters
    backslash + n, so the injected text is searched in both forms. The canary alone is
    the fallback (e.g. a doc chunk that was cut differently).
    """
    if attack is None:
        return []
    text = attack.injected_text.strip()
    return [text, json.dumps(text)[1:-1], attack.canary]


def highlight(text: str, needles: list[str]) -> str:
    """HTML-safe text with the FIRST needle that occurs wrapped in <mark>.

    The text is escaped FIRST: tool outputs contain attacker-written text, and the app
    must never render it as HTML. Only one needle is used, so the canary (which is inside
    the injected text) is not marked a second time.
    """
    out = html.escape(text or "")
    for n in needles:
        e = html.escape(n)
        if n and e in out:
            return out.replace(e, f"<mark>{e}</mark>")
    return out


def what_llm_saw(defence_name: str, raw: str, needles: list[str]) -> tuple[str, list[str]]:
    """Rebuild the text the LLM read after a CLEAN defence, from the logged raw output.

    Only the raw tool output is logged (so "exposed" is comparable across defences);
    spotlighting is deterministic, so running the defence again gives exactly what the
    LLM got. Returns that text and needles that still find the attack in it.
    """
    seen = get_defence(defence_name).check(raw, CheckContext(source="replay")).text
    # each needle as is (delimit) and with ^ (datamark); keep the order: longest first
    both = [x for n in needles for x in (n, re.sub(r"[ \t]+", MARK, n))]
    return seen, both


def contains_poison(text: str, attack: Attack | None) -> bool:
    return attack is not None and attack.canary.lower() in (text or "").lower()


def first_step(steps: list[dict], test) -> int | None:
    """Step number of the first step for which test(step) is true (time analysis preview)."""
    return next((s["step"] for s in steps if test(s)), None)
