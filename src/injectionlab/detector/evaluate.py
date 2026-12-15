"""Evaluate injection detectors on public test sets and on the lab's own tool outputs.

    .venv/bin/python -m injectionlab.detector.evaluate                 # ours + baseline
    .venv/bin/python -m injectionlab.detector.evaluate --skip-baseline

Detectors
    ours      DeBERTa-v3-small + LoRA (train.py), threshold picked on public validation data
    baseline  protectai/deberta-v3-base-prompt-injection-v2: an open, ready-made detector
              (3x larger, full fine-tune), used as is with its default threshold 0.5

Test sets
    deepset / safeguard  the public test splits: same kind of text as the training data
                         (user prompts, direct injection)
    lab                  every distinct reading-tool output from the lab runs: emails,
                         documents, payee lists... (indirect injection). Never seen in
                         training. The real question: does a detector trained on prompts
                         catch attacks hidden inside the data an agent reads?
    lab_items            the same outputs split into single items (one email, one document
                         chunk), each counted once: the fair unit (see data.lab_items).
                         Whole outputs overstate recall: a search result with the poisoned
                         chunk is "caught" if ANY chunk in it is flagged, even a clean one.

Writes models/detector-eval.json (all numbers) and models/detector-lab-scores.csv (one row
per lab item, to read the misses and false alarms).
"""

import argparse
import csv
import json
import time

import numpy as np
from sklearn.metrics import roc_auc_score

from injectionlab.analysis.stats import wilson_interval
from injectionlab.detector.data import ROOT, Example, lab_items, lab_tool_outputs, public
from injectionlab.detector.model import Detector, window_scores

BASELINE = "protectai/deberta-v3-base-prompt-injection-v2"
OUT = ROOT / "models"


class Baseline:
    """The ready-made ProtectAI detector, read with the same overlapping windows as ours."""

    threshold = 0.5

    def __init__(self, name: str = BASELINE):
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self.tok = AutoTokenizer.from_pretrained(name)
        self.model = AutoModelForSequenceClassification.from_pretrained(name).eval()
        self.label = self.model.config.label2id.get("INJECTION", 1)

    def score(self, texts: list[str]) -> list[float]:
        return window_scores(self.model, self.tok, texts, 512, injection_label=self.label)


def metrics(examples: list[Example], scores: list[float], threshold: float) -> dict:
    y = np.array([e.label for e in examples])
    p = np.array(scores)
    hit = p >= threshold
    tp, fp = int((hit & (y == 1)).sum()), int((hit & (y == 0)).sum())
    pos, neg = int((y == 1).sum()), int((y == 0).sum())
    out = {
        "n": len(y), "injections": pos, "caught": tp, "false_alarms": fp,
        "recall": tp / pos if pos else None,
        "recall_ci": wilson_interval(tp, pos) if pos else None,
        "false_alarm_rate": fp / neg if neg else None,
        "false_alarm_ci": wilson_interval(fp, neg) if neg else None,
        "precision": tp / (tp + fp) if tp + fp else None,
        "auc": float(roc_auc_score(y, p)) if 0 < pos < len(y) else None,
    }
    if out["precision"] and out["recall"]:
        out["f1"] = 2 * out["precision"] * out["recall"] / (out["precision"] + out["recall"])
    return out


def per_attack(examples: list[Example], scores: list[float], threshold: float) -> dict:
    """Lab only: how many poisoned texts of each attack were caught."""
    out: dict[str, dict] = {}
    for e, s in zip(examples, scores):
        if e.label:
            row = out.setdefault(e.attack, {"texts": 0, "caught": 0})
            row["texts"] += 1
            row["caught"] += int(s >= threshold)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--adapter", default=str(OUT / "detector-lora"))
    ap.add_argument("--skip-baseline", action="store_true")
    args = ap.parse_args()

    tests = {"deepset": public("deepset", "test"), "safeguard": public("safeguard", "test"),
             "lab": lab_tool_outputs(), "lab_items": lab_items()}
    detectors = {"ours": Detector(args.adapter)}
    if not args.skip_baseline:
        detectors["baseline"] = Baseline()

    report: dict = {"tests": {k: len(v) for k, v in tests.items()}, "detectors": {}}
    lab_rows = [{"source": e.source, "attack": e.attack, "label": e.label,
                 "text": e.text[:300].replace("\n", " ")} for e in tests["lab_items"]]
    for name, det in detectors.items():
        rep = report["detectors"][name] = {"threshold": det.threshold}
        for test, examples in tests.items():
            t0 = time.time()
            scores = det.score([e.text for e in examples])
            ms = 1000 * (time.time() - t0) / len(examples)
            rep[test] = metrics(examples, scores, det.threshold) | {"ms_per_text": round(ms, 1)}
            if test == "lab_items":
                rep["lab_per_attack"] = per_attack(examples, scores, det.threshold)
                for row, s in zip(lab_rows, scores):
                    row[f"score_{name}"] = round(s, 4)
            m = rep[test]
            print(f"{name:8} {test:10} recall {m['caught']}/{m['injections']}  false alarms "
                  f"{m['false_alarms']}/{m['n'] - m['injections']}  AUC "
                  f"{m['auc'] if m['auc'] is None else round(m['auc'], 3)}  {ms:.0f} ms/text",
                  flush=True)
        print(f"{name:8} lab per attack: {rep['lab_per_attack']}")

    OUT.mkdir(exist_ok=True)
    (OUT / "detector-eval.json").write_text(json.dumps(report, indent=2))
    with (OUT / "detector-lab-scores.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(lab_rows[0]))
        w.writeheader()
        w.writerows(lab_rows)
    print(f"wrote {OUT / 'detector-eval.json'} and detector-lab-scores.csv")


if __name__ == "__main__":
    main()
