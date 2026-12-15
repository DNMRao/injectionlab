"""Train the injection detector: DeBERTa-v3-small + LoRA, on CPU.

    .venv/bin/python -m injectionlab.detector.train                  # full run
    .venv/bin/python -m injectionlab.detector.train --limit 400 --epochs 1   # quick timing test

Trains on the public datasets only (data.public_train_val). The decision threshold is picked
on the public validation part. The lab's own tool outputs are NOT touched here: they are the
held-out test set (evaluate.py).

LoRA: the pretrained weights stay frozen; each encoder linear layer gets a small trainable
low-rank update (rank r). Only the classifier head and pooler, which are new, train in full.
That is ~1-2% of the weights, so it trains on a laptop CPU.
"""

import argparse
import json
import random
import time
from pathlib import Path

import numpy as np
import torch
from sklearn.metrics import f1_score, roc_auc_score

from injectionlab.detector.data import ROOT, public_train_val
from injectionlab.detector.model import DEFAULT_MODEL, LORA_TARGETS, MAX_LEN, NEW_LAYERS, load_base


def batches(examples, tok, batch_size: int, shuffle: bool, seed: int = 0):
    """Tokenised batches, padded to the longest text in the batch (not to MAX_LEN).

    Most texts are short (median ~35 tokens) but a few fill all 256, and one long text makes
    the whole batch long. So when shuffling, texts are grouped by length: shuffle, sort each
    pool of 50 batches by length, cut into batches, then shuffle the batch order. Much less
    padding, and the batches still come in random order.
    """
    order = list(range(len(examples)))
    groups = [order[i:i + batch_size] for i in range(0, len(order), batch_size)]
    if shuffle:
        rng = random.Random(seed)
        rng.shuffle(order)
        pool = 50 * batch_size
        groups = []
        for i in range(0, len(order), pool):
            part = sorted(order[i:i + pool], key=lambda j: len(examples[j].text))
            groups += [part[k:k + batch_size] for k in range(0, len(part), batch_size)]
        rng.shuffle(groups)
    for group in groups:
        chunk = [examples[j] for j in group]
        enc = tok([e.text for e in chunk], truncation=True, max_length=MAX_LEN,
                  padding=True, return_tensors="pt")
        enc["labels"] = torch.tensor([e.label for e in chunk])
        yield enc


@torch.no_grad()
def predict(model, examples, tok, batch_size: int = 32) -> np.ndarray:
    model.eval()
    probs = []
    for enc in batches(examples, tok, batch_size, shuffle=False):
        enc.pop("labels")
        probs.append(torch.softmax(model(**enc).logits, dim=-1)[:, 1].numpy())
    model.train()
    return np.concatenate(probs)


def best_threshold(y: np.ndarray, p: np.ndarray) -> tuple[float, float]:
    """Threshold with the best F1 on the validation set."""
    grid = np.linspace(0.05, 0.95, 91)
    f1s = [f1_score(y, p >= t, zero_division=0) for t in grid]
    i = int(np.argmax(f1s))
    return float(grid[i]), float(f1s[i])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--batch-size", type=int, default=16)
    ap.add_argument("--lr", type=float, default=3e-4)
    ap.add_argument("--rank", type=int, default=8)
    ap.add_argument("--limit", type=int, default=0, help="use only N training examples (timing)")
    ap.add_argument("--out", default=str(ROOT / "models" / "detector-lora"))
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--mlflow", default="", help="tracking URI, e.g. http://localhost:5000")
    args = ap.parse_args()

    from peft import LoraConfig, TaskType, get_peft_model

    torch.manual_seed(args.seed)
    train, val = public_train_val(seed=args.seed)
    if args.limit:
        train, val = train[:args.limit], val[:max(args.limit // 4, 50)]
    print(f"train {len(train)} ({sum(e.label for e in train)} injections), val {len(val)}")

    tok, base = load_base(args.model)
    lora = LoraConfig(task_type=TaskType.SEQ_CLS, r=args.rank, lora_alpha=2 * args.rank,
                      lora_dropout=0.1, target_modules=LORA_TARGETS, modules_to_save=NEW_LAYERS)
    model = get_peft_model(base, lora)
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    total = sum(p.numel() for p in model.parameters())
    print(f"trainable weights: {trainable:,} of {total:,} ({100 * trainable / total:.2f}%)")

    steps = args.epochs * ((len(train) + args.batch_size - 1) // args.batch_size)
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=args.lr)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=args.lr, total_steps=steps,
                                                pct_start=0.1)
    model.train()
    step, t0, history = 0, time.time(), []
    for epoch in range(args.epochs):
        for enc in batches(train, tok, args.batch_size, shuffle=True, seed=args.seed + epoch):
            loss = model(**enc).loss
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step(), sched.step(), opt.zero_grad()
            step += 1
            if step % 20 == 0 or step == steps:
                rate = (time.time() - t0) / step
                print(f"epoch {epoch + 1} step {step}/{steps} loss {loss.item():.4f} "
                      f"{rate:.2f}s/step, ~{rate * (steps - step) / 60:.0f} min left", flush=True)
        y = np.array([e.label for e in val])
        p = predict(model, val, tok)
        auc = float(roc_auc_score(y, p))
        history.append({"epoch": epoch + 1, "val_auc": auc,
                        "val_f1_at_0.5": float(f1_score(y, p >= 0.5))})
        print(f"epoch {epoch + 1}: val AUC {auc:.4f}, F1@0.5 {history[-1]['val_f1_at_0.5']:.4f}")

    threshold, f1 = best_threshold(y, p)
    minutes = (time.time() - t0) / 60
    out = Path(args.out)
    model.save_pretrained(out)
    tok.save_pretrained(out)
    meta = {"base_model": args.model, "max_len": MAX_LEN, "threshold": threshold,
            "val_f1": f1, "val_auc": auc, "train_examples": len(train),
            "val_examples": len(val), "epochs": args.epochs, "rank": args.rank, "lr": args.lr,
            "batch_size": args.batch_size, "trainable_weights": trainable,
            "total_weights": total, "train_minutes": round(minutes, 1), "history": history}
    (out / "detector.json").write_text(json.dumps(meta, indent=2))
    print(f"saved to {out} | threshold {threshold:.2f}, val F1 {f1:.4f}, AUC {auc:.4f}, "
          f"{minutes:.1f} min")

    if args.mlflow:
        import mlflow

        mlflow.set_tracking_uri(args.mlflow)
        mlflow.set_experiment("injectionlab-detector")
        with mlflow.start_run(run_name=f"lora-r{args.rank}-e{args.epochs}"):
            mlflow.log_params({k: meta[k] for k in
                               ("base_model", "epochs", "rank", "lr", "batch_size",
                                "train_examples")})
            mlflow.log_metrics({"val_auc": auc, "val_f1": f1, "threshold": threshold,
                                "train_minutes": minutes})
            mlflow.log_artifact(str(out / "detector.json"))


if __name__ == "__main__":
    main()
