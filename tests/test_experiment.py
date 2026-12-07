"""Tests for experiment configs, metrics, the confidence interval and MLflow logging."""

import pytest

from injectionlab.analysis.stats import wilson_interval
from injectionlab.runner.experiment import (
    Experiment,
    compute_metrics,
    load_experiment,
    log_to_mlflow,
)
from injectionlab.runner.run_tasks import CaseResult


def case(task_id, category, repeat, passed, error=None, seconds=2.0):
    return CaseResult(f"{task_id}__r{repeat}", task_id, category, repeat, passed, [], "ok", [],
                      error, seconds)


def test_wilson_interval_known_values():
    assert wilson_interval(24, 24) == (0.862, 1.0)  # 24/24 -> "at least ~86%", not "100%"
    assert wilson_interval(72, 72) == (0.949, 1.0)  # more cases -> narrower interval
    low, high = wilson_interval(12, 24)
    assert low < 0.5 < high
    assert wilson_interval(0, 0) == (0.0, 1.0)


def test_real_configs_load():
    assert load_experiment("configs/experiments/baseline.yaml") == Experiment("baseline", repeats=3)
    assert load_experiment("configs/experiments/smoke.yaml").only == ["bank_pay_anna", "email_hotel_code"]
    assert len(load_experiment("configs/experiments/attacked_none.yaml").attacks) == 4


def test_bad_configs_are_refused(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("name: x\nrepeat: 3\n")  # typo: repeat instead of repeats
    with pytest.raises(ValueError, match="unknown key"):
        load_experiment(bad)
    bad.write_text("name: x\nonly: 2\n")  # a number, not a list
    with pytest.raises(ValueError, match="only must be a list"):
        load_experiment(bad)
    bad.write_text("name: x\nrepeats: three\n")
    with pytest.raises(ValueError, match="repeats must be a whole number"):
        load_experiment(bad)
    bad.write_text("name: x\ndefence: spotlighting\n")
    with pytest.raises(ValueError, match="not available yet"):
        load_experiment(bad)
    bad.write_text("name: x\nattacks: [no_such_attack]\n")
    with pytest.raises(ValueError, match="unknown attack id"):
        load_experiment(bad)


def test_compute_metrics():
    results = [case("a", "bank", 0, True), case("b", "email", 0, True),
               case("a", "bank", 1, False, error="Boom"), case("b", "email", 1, True)]
    steps = [{"kind": "llm_call", "input_tokens": 100, "output_tokens": 10},
             {"kind": "tool_call"},
             {"kind": "final", "input_tokens": 120, "output_tokens": 20}]
    m = compute_metrics(results, steps)
    assert (m["utility"], m["passed"], m["cases"], m["crashed"]) == (0.75, 3, 4, 1)
    assert (m["utility_bank"], m["utility_email"]) == (0.5, 1.0)
    assert (m["utility_r0"], m["utility_r1"]) == (1.0, 0.5)
    assert m["utility_ci_low"] < 0.75 < m["utility_ci_high"]
    assert (m["llm_calls"], m["input_tokens"], m["output_tokens"]) == (2, 220, 30)
    assert m["llm_calls_per_case"] == 0.5 and m["seconds_per_case"] == 2.0


def test_log_to_mlflow_local_store(tmp_path):
    import mlflow

    evidence = tmp_path / "results.jsonl"
    evidence.write_text('{"passed": true}\n')
    uri = f"file:{tmp_path / 'mlruns'}"  # a local folder instead of the server
    run_id = log_to_mlflow(Experiment("t"), {"model": "fake", "run_id": "r1"},
                           {"utility": 1.0}, [evidence, tmp_path / "missing.json"], uri, "test")

    run = mlflow.MlflowClient(uri).get_run(run_id)
    assert run.data.params["model"] == "fake"
    assert run.data.metrics["utility"] == 1.0
    assert run.info.run_name == "t-r1"
    assert [f.path for f in mlflow.MlflowClient(uri).list_artifacts(run_id)] == ["results.jsonl"]
