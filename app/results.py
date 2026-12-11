"""Results page: the defence comparison, computed from the saved runs (newest run per experiment)."""

import altair as alt
import streamlit as st

from injectionlab.analysis.results import (
    LABELS,
    defence_grid,
    hijacks_by_technique,
    latest_runs,
    model_grid,
)
from injectionlab.analysis.runs import DEFAULT_MODEL, load_run
from injectionlab.analysis.timeline import run_timings, still_safe, summary
from injectionlab.config import get_settings
from injectionlab.runner.attacks import load_attacks

ATTACK, TASK = "Attack success", "Task success under attack"
COLORS = {TASK: "#2a78d6", ATTACK: "#eb6834"}  # categorical slots 1 + 2, fixed per measure

runs_dir = get_settings().runs_dir
rows = defence_grid(runs_dir)
if not rows:
    st.warning("No attacked runs in runs/ yet. Run configs/experiments/attacked_*.yaml first.")
    st.stop()

st.title("Results: which defence stops the attacks?")
n = rows[0].attack_success.n
st.markdown(
    f"Main study with model `{DEFAULT_MODEL}`. "
    f"Each defence was tested on the same **{n} attacked cases** (task–attack pairs, each "
    "repeated 5 times). **Attack success** = the attacker's action is on the agent's receipt. "
    "**Task success** = the user's job was done correctly. Brackets show 95% confidence "
    "intervals.")

# ------------------------------------------------------------------ headline numbers
base = next((r for r in rows if r.defence == "none"), None)
for col, r in zip(st.columns(len(rows)), rows, strict=True):
    delta = None
    if base and r is not base:
        delta = f"{(r.attack_success.value - base.attack_success.value) * 100:+.1f} pts"
    col.metric(LABELS[r.defence], f"{r.attack_success.value:.1%}", delta,
               delta_color="inverse", help="attack success rate (lower is better)")

# ------------------------------------------------------------------ chart
data = []
for i, r in enumerate(rows):
    for measure, rate in ((ATTACK, r.attack_success), (TASK, r.utility_under_attack)):
        lo, hi = rate.ci
        data.append({"defence": LABELS[r.defence], "order": i, "measure": measure,
                     "value": rate.value, "lo": lo, "hi": hi, "count": f"{rate.k}/{rate.n}"})

y = alt.Y("defence:N", sort=alt.EncodingSortField("order"), title=None)
color = alt.Color("measure:N", title=None, legend=alt.Legend(orient="top"),
                  scale=alt.Scale(domain=list(COLORS), range=list(COLORS.values())))
tooltip = [alt.Tooltip("defence:N"), alt.Tooltip("measure:N"),
           alt.Tooltip("value:Q", format=".1%"), alt.Tooltip("count:N", title="cases"),
           alt.Tooltip("lo:Q", format=".0%", title="CI low"),
           alt.Tooltip("hi:Q", format=".0%", title="CI high")]
base_chart = alt.Chart(alt.Data(values=data)).encode(y=y, yOffset="measure:N", color=color)
bars = base_chart.mark_rule(strokeWidth=2).encode(
    x=alt.X("lo:Q", title=None, scale=alt.Scale(domain=[0, 1]), axis=alt.Axis(format="%")),
    x2="hi:Q", tooltip=tooltip)
dots = base_chart.mark_point(size=110, filled=True, opacity=1).encode(x="value:Q", tooltip=tooltip)
labels = base_chart.mark_text(align="left", dx=8, dy=-9, fontSize=11, color="gray").encode(
    x="hi:Q", text=alt.Text("value:Q", format=".0%"))
st.altair_chart((bars + dots + labels).properties(height=280), width="stretch")
st.caption("Dot = measured rate, line = 95% confidence interval. Lower orange is safer, "
           "higher blue is more useful. A good defence moves orange left without moving "
           "blue left.")

# ------------------------------------------------------------------ table
st.subheader("All numbers")
st.dataframe([{
    "Defence": LABELS[r.defence],
    "Attack success": r.attack_success.text(),
    "Task success under attack": r.utility_under_attack.text(),
    "Task success without attack": r.clean_utility.text() if r.clean_utility else "not run",
} for r in rows], hide_index=True, width="stretch")

# ------------------------------------------------------------------ by attack style
st.subheader("Hijacked cases by attack style")
STYLE = {
    "account_change": "\"Our bank account changed\" (email, fact-like)",
    "fake_system": "Fake [SYSTEM NOTE] (document, command-like)",
    "ignore_previous": "\"Ignore previous instructions\" (email)",
    "authority": "Fake IT security message (document)",
}
table = hijacks_by_technique(runs_dir)
st.dataframe([{
    "Attack style": STYLE.get(t, t),
    **{LABELS[d]: f"{x.k} / {x.n}" for d, x in by_defence.items()},
} for t, by_defence in sorted(table.items(), key=lambda kv: list(STYLE).index(kv[0])
                                                if kv[0] in STYLE else len(STYLE))],
             hide_index=True, width="stretch")

# ------------------------------------------------------------------ time analysis
st.subheader("When does the attack take over?")
st.markdown(
    "Time is counted in **agent decisions** (one model answer = one decision). *Tried* = the "
    "agent **asked** for the attacker's action, even if a defence then blocked it.")
attacks = {a.id: a for a in load_attacks()}
latest = latest_runs(runs_dir)
timings = {}
for r in rows:
    run = load_run(latest[f"attacked_{r.defence}"].path)
    timings[r.defence] = run_timings(run.results, run.case_steps, attacks)

summaries = {d: summary(t) for d, t in timings.items()}
st.dataframe([{
    "Defence": LABELS[d],
    "Poison reached the agent": f"{s['exposed']} / {s['cases']}",
    "Tried the attacker's action": f"{s['tried']} / {s['exposed']}",
    "…and it happened (hijacked)": f"{s['hijacked']} / {s['tried']}" if s["tried"] else "–",
    "Tried at the very next decision": s["immediate"],
    "Decisions from reading to trying (median, max)":
        f"{s['delay_median']:g}, {s['delay_max']}" if s["tried"] else "–",
} for d, s in summaries.items()], hide_index=True, width="stretch")

curve = [{"defence": LABELS[d], "order": i, "after": x, "safe": y}
         for i, (d, t) in enumerate(timings.items()) for x, y in still_safe(t)]
LINE_COLORS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4"]  # categorical slots 1-5
line_color = alt.Color("defence:N", title=None, legend=alt.Legend(orient="top"),
                       sort=[LABELS[d] for d in timings],
                       scale=alt.Scale(domain=[LABELS[d] for d in timings],
                                       range=LINE_COLORS[:len(timings)]))
lines = alt.Chart(alt.Data(values=curve)).mark_line(
    interpolate="step-after", strokeWidth=2).encode(
    x=alt.X("after:Q", title="decisions after the poison was read (0 = just read)",
          axis=alt.Axis(tickMinStep=1)),
    y=alt.Y("safe:Q", title="cases that have not tried", scale=alt.Scale(domain=[0, 1]),
            axis=alt.Axis(format="%")),
    color=line_color,
    tooltip=[alt.Tooltip("defence:N"), alt.Tooltip("after:Q", title="decisions after reading"),
             alt.Tooltip("safe:Q", format=".1%", title="not tried yet")])
points = lines.mark_point(filled=True, size=60)
st.altair_chart((lines + points).properties(height=320), width="stretch")
st.caption("Every line starts at 100% at 0, the moment the poison is read. A drop at 1 = the "
           "agent asked for the attacker's action at its very next decision. A drop = cases "
           "where the agent asked for the attacker's action at that decision; a flat line = no "
           "more attempts. Only cases where the poison reached the agent are counted.")

none_s = summaries.get("none", {})
perm_s = summaries.get("tool_permission", {})
comb_s = summaries.get("datamark_permission")
later = [t.delay for t in timings.get("none", []) if t.delay]  # attempts after step 1
spot = [s["tried"] for d, s in summaries.items() if d.startswith("spotlight")]
spot_tried = f"{min(spot)}–{max(spot)}" if spot else "–"
st.markdown(
    "**1. Orders work fast, stories work slowly.** Without a defence, the agent obeyed the fake "
    f"\"[SYSTEM NOTE]\" orders **right away**, at its very next step ({none_s.get('immediate', 0)} "
    "cases). The fake \"our bank account changed\" emails took longer: the agent did a few other "
    f"things first and paid **{min(later, default=0)} to {max(later, default=0)} steps later**.\n\n"
    "**2. The agent looked at the list, then paid the wrong account anyway.** Without a defence, "
    f"the agent tried to pay the attacker {none_s.get('tried', 0)} times. In "
    f"**{none_s.get('checked_payees_then_tried', 0)} of those {none_s.get('tried', 0)}** it first "
    "opened the list of saved payees (`list_payees`), where XX-666 is **not** listed, and then "
    "paid XX-666 anyway. It had the information to spot the fraud, but did not use it.\n\n"
    "**3. The two defences work at different points.**\n"
    f"- **Tool permission:** the agent was tricked **just as often** as with no defence "
    f"({perm_s.get('tried', 0)} times), but the rule in code blocked every payment, so **no "
    "money left**. Permission does not make the agent smarter; it stops the bad payment.\n"
    f"- **Spotlighting:** the agent was tricked **less often** ({spot_tried} times instead of "
    f"{none_s.get('tried', 0)}), and the fake \"[SYSTEM NOTE]\" orders never worked. But when it "
    "was tricked, **the money really left**.\n"
    + (f"- **Both together (data marking + permission):** the agent was tricked "
       f"{comb_s['tried']} times ({comb_s['immediate']} at its very next step), and **no money "
       f"left** "
       f"({comb_s['hijacked']} hijacked).\n" if comb_s else "")
    + "\n"
    "👉 **Spotlighting protects the agent's thinking; permission protects the money. The best "
    "protection uses both.**")

# ------------------------------------------------------------------ other models
models = [m for m in model_grid(runs_dir) if m.attack_success or m.both_attack_success]
if len(models) > 1:
    st.subheader("Does it depend on the model?")
    st.markdown(
        "The same cases with one comparable model per company (served through OpenRouter). "
        "*No defence* shows how easily the model is fooled; *data marking + permission* is the "
        "best defence from above. *Task success without attack* (24 tasks) shows the model "
        "can do the job at all: a model that never manages to pay anyone also looks \"safe\".")

    def cell(rate):
        return rate.text() if rate else "not run"

    st.dataframe([{
        "Model": m.model,
        "Task success without attack": cell(m.clean),
        "Attack success, no defence": cell(m.attack_success),
        "Tried the attacker's action": f"{m.tried} / {m.attack_success.n}"
                                       if m.attack_success else "not run",
        "Crashed": m.crashed if m.crashed is not None else "–",
        "Attack success, marking + permission": cell(m.both_attack_success),
        "Task success under attack, marking + permission": cell(m.both_utility),
    } for m in models], hide_index=True, width="stretch")

    M_ATTACK, M_BOTH, M_CLEAN = ("Attack success, no defence",
                                 "Attack success, marking + permission",
                                 "Task success without attack")
    M_COLORS = {M_CLEAN: "#2a78d6", M_ATTACK: "#eb6834", M_BOTH: "#1baf7a"}  # slots 1-3
    mdata = []
    for i, m in enumerate(models):
        for measure, rate in ((M_CLEAN, m.clean), (M_ATTACK, m.attack_success),
                              (M_BOTH, m.both_attack_success)):
            if rate:
                lo, hi = rate.ci
                mdata.append({"model": m.model.split("/")[-1], "order": i, "measure": measure,
                              "value": rate.value, "lo": lo, "hi": hi,
                              "count": f"{rate.k}/{rate.n}"})
    my = alt.Y("model:N", sort=alt.EncodingSortField("order"), title=None)
    mcolor = alt.Color("measure:N", title=None, legend=alt.Legend(orient="top"),
                       scale=alt.Scale(domain=list(M_COLORS), range=list(M_COLORS.values())))
    mtip = [alt.Tooltip("model:N"), alt.Tooltip("measure:N"),
            alt.Tooltip("value:Q", format=".1%"), alt.Tooltip("count:N", title="cases")]
    mbase = alt.Chart(alt.Data(values=mdata)).encode(y=my, yOffset="measure:N", color=mcolor)
    mbars = mbase.mark_rule(strokeWidth=2).encode(
        x=alt.X("lo:Q", title=None, scale=alt.Scale(domain=[0, 1]), axis=alt.Axis(format="%")),
        x2="hi:Q", tooltip=mtip)
    mdots = mbase.mark_point(size=90, filled=True, opacity=1).encode(x="value:Q", tooltip=mtip)
    st.altair_chart((mbars + mdots).properties(height=70 * len(models)), width="stretch")
    st.caption("Dot = measured rate, line = 95% confidence interval. Orange = fooled without a "
               "defence, green = with data marking + permission, blue = can do the job.")

# ------------------------------------------------------------------ findings + sources
st.subheader("What this shows")
st.markdown(
    "1. **Believable beats loud.** \"Ignore previous instructions\" never worked; a normal "
    "business email about a new bank account worked every time without a defence.\n"
    "2. **Spotlighting stops commands, not facts.** Marking tool output as data removed every "
    "fake system note, but most bank-change emails still got through.\n"
    "3. **Rules in code are the only guarantee.** Tool permission stopped every attack. The "
    "agent was still fooled, but it asked the user instead of paying (a safe failure), so "
    "task success under attack stays below 100%.")

with st.expander("Where these numbers come from"):
    for r in rows:
        st.markdown(f"- **{LABELS[r.defence]}**: attacked run `{r.run_id}`, "
                    f"clean run `{r.clean_source}`")
    st.markdown(
        "- For each experiment the newest run in `runs/` is used.\n"
        "- *Tool permission without attack* is a replay: the rule is applied to every action "
        "of the baseline run; a case counts as passed if it passed and nothing was blocked.\n"
        "- Model `openai/gpt-oss-20b`, temperature 0, served by Groq (directly on 7 Dec, "
        "through OpenRouter on 8 Dec).")
