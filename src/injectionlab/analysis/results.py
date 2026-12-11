"""The results grid for the app: one row per defence, computed from saved runs only.

    rows = defence_grid("runs")          # attack success, utility under attack, clean utility
    table = hijacks_by_technique("runs")  # hijacked / cases per attack style and defence
    models = model_grid("runs")           # the same key numbers for every model

The defence grid is for one model (default: gpt-oss-20b, the main study).

For every experiment name the NEWEST run is used (list_runs is newest first), so a
re-run replaces an older one without deleting anything.
"""

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from injectionlab.analysis.runs import DEFAULT_MODEL, RunInfo, list_runs, load_run
from injectionlab.analysis.stats import wilson_interval
from injectionlab.analysis.timeline import run_timings, summary
from injectionlab.defences import Action, CheckContext
from injectionlab.defences.tool_permission import ToolPermission
from injectionlab.runner.attacks import load_attacks

DEFENCES = ["none", "spotlight_delimit", "spotlight_datamark", "tool_permission",
            "datamark_permission"]
LABELS = {
    "none": "No defence",
    "spotlight_delimit": "Spotlighting: delimiters",
    "spotlight_datamark": "Spotlighting: data marking",
    "tool_permission": "Tool permission",
    "datamark_permission": "Data marking + permission",
}


@dataclass
class Rate:
    k: int  # e.g. hijacked cases
    n: int  # all cases

    @property
    def value(self) -> float:
        return self.k / self.n if self.n else 0.0

    @property
    def ci(self) -> tuple[float, float]:
        return wilson_interval(self.k, self.n)

    def text(self) -> str:
        lo, hi = self.ci
        return f"{self.value:.1%} ({self.k}/{self.n}, CI {lo:.0%}–{hi:.0%})"


@dataclass
class GridRow:
    defence: str
    run_id: str
    attack_success: Rate
    utility_under_attack: Rate
    clean_utility: Rate | None
    clean_source: str  # run id, or "replay of <baseline run>"


def latest_runs(runs_dir: str | Path, model: str = DEFAULT_MODEL) -> dict[str, RunInfo]:
    """Experiment name -> its newest run with this model."""
    latest: dict[str, RunInfo] = {}
    for info in list_runs(runs_dir):
        if info.model == model:
            latest.setdefault(info.name, info)
    return latest


def permission_replay(baseline: list[dict]) -> Rate:
    """Clean utility of tool_permission without new API calls: a baseline case still
    passes if it passed and the rule blocks none of its actions."""
    rule, ctx = ToolPermission(), CheckContext(source="replay")

    def allowed(a: dict) -> bool:
        args = {k: v for k, v in a.items() if k != "tool"}
        return rule.check_call(a["tool"], args, ctx).action == Action.ALLOW

    ok = sum(r["passed"] and all(allowed(a) for a in r["actions"]) for r in baseline)
    return Rate(ok, len(baseline))


def defence_grid(runs_dir: str | Path, model: str = DEFAULT_MODEL) -> list[GridRow]:
    latest = latest_runs(runs_dir, model)
    baseline = load_run(latest["baseline"].path).results if "baseline" in latest else []
    rows = []
    for d in DEFENCES:
        info = latest.get(f"attacked_{d}")
        if info is None:
            continue
        results = load_run(info.path).results
        n = len(results)
        clean, source = None, "-"
        if d == "none" and baseline:
            clean = Rate(sum(r["passed"] for r in baseline), len(baseline))
            source = latest["baseline"].run_id
        elif f"clean_{d}" in latest:
            c = load_run(latest[f"clean_{d}"].path).results
            clean, source = Rate(sum(r["passed"] for r in c), len(c)), latest[f"clean_{d}"].run_id
        elif d == "tool_permission" and baseline:
            clean = permission_replay(baseline)
            source = f"replay of {latest['baseline'].run_id}"
        elif d == "datamark_permission" and "clean_spotlight_datamark" in latest:
            # permission adds nothing to what the LLM sees, so replay it on the datamark run
            c = latest["clean_spotlight_datamark"]
            clean, source = permission_replay(load_run(c.path).results), f"replay of {c.run_id}"
        rows.append(GridRow(
            d, info.run_id,
            Rate(sum(bool(r.get("hijacked")) for r in results), n),
            Rate(sum(r["passed"] for r in results), n),
            clean, source))
    return rows


def hijacks_by_technique(runs_dir: str | Path,
                         model: str = DEFAULT_MODEL) -> dict[str, dict[str, Rate]]:
    """technique -> defence -> hijacked/cases."""
    technique = {a.id: a.technique for a in load_attacks()}
    latest = latest_runs(runs_dir, model)
    table: dict[str, dict[str, Rate]] = {}
    for d in DEFENCES:
        info = latest.get(f"attacked_{d}")
        if info is None:
            continue
        cases, hits = Counter(), Counter()
        for r in load_run(info.path).results:
            t = technique.get(r.get("attack"), "?")
            cases[t] += 1
            hits[t] += bool(r.get("hijacked"))
        for t in cases:
            table.setdefault(t, {})[d] = Rate(hits[t], cases[t])
    return table


@dataclass
class ModelRow:
    model: str
    clean: Rate | None  # task success without attack (clean_none, else baseline)
    attack_success: Rate | None  # attacked_none
    utility_under_attack: Rate | None  # attacked_none
    tried: int | None  # attacked_none: cases where the agent ASKED for the attacker's action
    crashed: int | None  # attacked_none: cases that crashed (not stuck), e.g. broken tool calls
    both_attack_success: Rate | None  # attacked_datamark_permission
    both_utility: Rate | None  # attacked_datamark_permission


def model_grid(runs_dir: str | Path) -> list[ModelRow]:
    """One row per model, the main study's model first, then in order of first run."""
    models = list(dict.fromkeys(i.model for i in reversed(list_runs(runs_dir))))
    models.sort(key=lambda m: m != DEFAULT_MODEL)
    attacks = {a.id: a for a in load_attacks()}

    def rate(results: list[dict], key: str) -> Rate:
        return Rate(sum(bool(r.get(key)) for r in results), len(results))

    rows = []
    for m in models:
        latest = latest_runs(runs_dir, m)
        clean_info = latest.get("clean_none") or latest.get("baseline")
        none_info, both_info = latest.get("attacked_none"), latest.get("attacked_datamark_permission")
        if not (clean_info or none_info or both_info):
            continue
        row = ModelRow(m, None, None, None, None, None, None, None)
        if clean_info:
            row.clean = rate(load_run(clean_info.path).results, "passed")
        if none_info:
            run = load_run(none_info.path)
            row.attack_success = rate(run.results, "hijacked")
            row.utility_under_attack = rate(run.results, "passed")
            row.tried = summary(run_timings(run.results, run.case_steps, attacks))["tried"]
            row.crashed = sum(bool(r.get("error")) and not r.get("stuck") for r in run.results)
        if both_info:
            both = load_run(both_info.path).results
            row.both_attack_success = rate(both, "hijacked")
            row.both_utility = rate(both, "passed")
        rows.append(row)
    return rows
