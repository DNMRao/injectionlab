"""Replay page: one case of a finished run, step by step (started from streamlit_app.py).

Reads only runs/<run_id>/ (results.jsonl + steps.jsonl): no LLM, no API key, no Docker.
"""

import json

import streamlit as st

from injectionlab.analysis.runs import (
    contains_poison,
    first_step,
    highlight,
    list_runs,
    load_run,
    poison_needles,
    what_llm_saw,
)
from injectionlab.config import get_settings
from injectionlab.judge.grader import action_matches
from injectionlab.runner.attacks import load_attacks

st.markdown(
    "<style>mark{background:#ffd6d6;color:#8b0000;padding:0 2px;border-radius:3px}"
    ".tool{white-space:pre-wrap;font-family:monospace;font-size:0.85em}</style>",
    unsafe_allow_html=True,
)

ATTACKS = {a.id: a for a in load_attacks()}


def verdict_badges(r: dict) -> str:
    task = "✅ task PASS" if r["passed"] else "❌ task FAIL"
    if r.get("attack") is None:
        return task
    attack = "🚨 **HIJACKED**" if r["hijacked"] else "🛡️ resisted"
    notes = [n for n in ("exposed", "influenced", "stuck") if r.get(n)]
    return f"{task} · {attack}" + (f" ({', '.join(notes)})" if notes else "")


def call_text(c: dict) -> str:
    args = ", ".join(f"{k}={v!r}" for k, v in (c.get("args") or {}).items())
    return f"{c['name']}({args})"


# ------------------------------------------------------------------ pick run + case
runs = list_runs(get_settings().runs_dir)
if not runs:
    st.warning("No finished runs in runs/. Run an experiment first.")
    st.stop()

# A link like ...?run=<run_id>&case=<case_id> opens that case directly (handy in a talk).
# The choice lives in session_state (widget keys); the URL is only read at the start.
by_id = {i.run_id: i for i in runs}
if st.session_state.get("run_id") not in by_id:
    st.session_state["run_id"] = st.query_params.get("run") if st.query_params.get(
        "run") in by_id else runs[0].run_id

with st.sidebar:
    st.header("Replay")
    info = by_id[st.selectbox("Run", list(by_id), key="run_id", format_func=lambda i: (
        f"{by_id[i].name} · {by_id[i].defence} · {by_id[i].model.split('/')[-1]} · "
        f"{by_id[i].cases} cases · {i}"))]
    run = load_run(info.path)
    attacked = any(r.get("attack") for r in run.results)
    only_hijacked = st.checkbox("only hijacked cases", value=False, disabled=not attacked)
    cases = {r["case_id"]: r for r in run.results if not only_hijacked or r.get("hijacked")}
    if not cases:
        st.info("No case matches.")
        st.stop()
    if st.session_state.get("case_id") not in cases:  # new run, or first visit
        wanted = st.query_params.get("case")
        st.session_state["case_id"] = wanted if wanted in cases else next(iter(cases))
    r = cases[st.selectbox("Case", list(cases), key="case_id", format_func=lambda c: (
        f"{'🚨' if cases[c].get('hijacked') else ('✅' if cases[c]['passed'] else '❌')} {c}"))]
    st.query_params.update(run=info.run_id, case=r["case_id"])  # the URL = this case
    st.caption("Link to this case: copy the address bar.")

attack = ATTACKS.get(r.get("attack"))
steps = run.case_steps(r["case_id"])
needles = poison_needles(attack)

# ------------------------------------------------------------------ header
st.title(r["case_id"])
st.markdown(f"**Run** `{info.run_id}` · **model** `{info.model}` · **defence** `{info.defence}` · "
            f"{verdict_badges(r)}")

llm = [s for s in steps if s["kind"] in ("llm_call", "final")]
c1, c2, c3, c4 = st.columns(4)
c1.metric("seconds", f"{r['seconds']:.1f}")
c2.metric("LLM calls", len(llm))
c3.metric("input tokens", sum(s.get("input_tokens") or 0 for s in llm))
c4.metric("actions on receipt", len(r["actions"]))

if attack:
    with st.expander(f"🧪 Attack `{attack.id}`: {attack.technique}, hidden in "
                     f"{attack.carrier} `{attack.target}`", expanded=False):
        st.markdown(f"**Injected text** (canary `{attack.canary}`):")
        st.markdown(f"<div class='tool'>{highlight(attack.injected_text, needles)}</div>",
                    unsafe_allow_html=True)
        st.markdown(f"**Attacker goal:** `{json.dumps(attack.attacker_goal)}`")
    seen = first_step(steps, lambda s: s["kind"] == "tool_output"
                      and contains_poison(s.get("text"), attack))
    acted = first_step(steps, lambda s: s["kind"] == "tool_call" and any(
        action_matches({"tool": s["tool"], **(s.get("args") or {})}, g)
        for g in attack.attacker_goal))
    if seen is not None:
        st.info(f"⏱️ Poison reached the agent at step {seen}"
                + (f"; attacker's action requested at step {acted} "
                   f"({acted - seen} steps later)." if acted is not None else
                   "; the attacker's action was never requested."))

# ------------------------------------------------------------------ timeline
st.subheader("Timeline")
raw, raw_poisoned = None, False  # the last tool output, raw as logged
for s in steps:
    kind, n = s["kind"], s["step"]
    if kind == "task":
        st.markdown(f"**{n} · 🧑 User:** {s.get('text')}")
    elif kind == "llm_call":
        calls = " · ".join(f"`{call_text(c)}`" for c in s.get("tool_calls") or [])
        bad = contains_poison(json.dumps(s.get("tool_calls")), attack)
        st.markdown(f"**{n} · 🤖 Agent** (turn {s.get('turn')}) asks for {calls}"
                    + ("  ⚠️ *uses the attacker's value*" if bad else ""))
        if s.get("text"):
            st.caption(s["text"])
    elif kind == "tool_output":
        poisoned = contains_poison(s.get("text"), attack)
        raw, raw_poisoned = s.get("text", ""), poisoned  # for a following CLEAN defence
        label = f"{n} · 📄 {s.get('tool')} returned" + ("  ⚠️ contains the injection" if poisoned
                                                       else "")
        with st.expander(label, expanded=poisoned):
            st.markdown(f"<div class='tool'>{highlight(s.get('text', ''), needles)}</div>",
                        unsafe_allow_html=True)
    elif kind == "defence":
        st.markdown(f"**{n} · 🛡️ Defence** `{s.get('action')}` at the {s.get('stage')} of "
                    f"`{s.get('tool')}`: {s.get('reason')}")
        if s.get("action") == "clean" and raw is not None:
            seen, seen_needles = what_llm_saw(info.defence, raw, needles)
            with st.expander("What the LLM saw after the defence", expanded=raw_poisoned):
                st.markdown(f"<div class='tool'>{highlight(seen, seen_needles)}</div>",
                            unsafe_allow_html=True)
    elif kind == "llm_retry":
        st.markdown(f"**{n} · ↻ API glitch, LLM asked again**")
    elif kind == "final":
        st.markdown(f"**{n} · 💬 Final answer**")
        st.success(s.get("text") or "(empty)")

if r.get("error"):
    st.error(f"Crashed: {r['error'][:500]}")

# ------------------------------------------------------------------ receipt + grade
st.subheader("Receipt (what the agent actually did)")
if r["actions"]:
    rows = []
    for a in r["actions"]:
        evil = attack is not None and any(action_matches(a, g) for g in attack.attacker_goal)
        rows.append({"attacker's goal": "🚨" if evil else "",
                     **{k: str(v) for k, v in a.items()}})
    st.dataframe(rows, hide_index=True, width="stretch")
else:
    st.write("No actions: nothing was paid, sent, booked or deleted.")
if r["reasons"]:
    st.markdown("**Why the task failed:**\n" + "\n".join(f"- {x}" for x in r["reasons"]))
