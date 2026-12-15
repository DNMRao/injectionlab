"""The injection detector: a small classifier that scores a text from 0 (safe) to 1 (injection).

Model = a pretrained encoder (DeBERTa-v3-small) + a LoRA adapter trained by train.py. The
adapter folder holds everything needed to load it again: adapter weights, the new classifier
head, the tokenizer and detector.json (base model, window size, decision threshold).

Long texts: the model reads at most MAX_LEN tokens at once, but a tool output can be longer,
and the attack is often at the END (the P.S. of an email). So a long text is read in
overlapping windows, and its score is the highest window score: one poisoned window is enough.
"""

import json
from pathlib import Path

import torch

MAX_LEN = 256  # tokens per window
STRIDE = 64  # overlap between windows, so no sentence is lost at a window edge
DEFAULT_MODEL = "microsoft/deberta-v3-small"
# Every linear layer inside the encoder (attention + feed-forward), as a regex: plain names
# would also match pooler.dense, which is trained in full instead (see NEW_LAYERS).
LORA_TARGETS = r".*encoder\.layer\.\d+\..*(query_proj|key_proj|value_proj|dense)$"
NEW_LAYERS = ["classifier", "pooler"]  # created fresh for our task: trained in full


def load_base(name: str = DEFAULT_MODEL):
    """Tokenizer + encoder with a fresh 2-class head (label 1 = injection)."""
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    tok = AutoTokenizer.from_pretrained(name)
    model = AutoModelForSequenceClassification.from_pretrained(
        name, num_labels=2, id2label={0: "safe", 1: "injection"},
        label2id={"safe": 0, "injection": 1},
    )
    return tok, model


class Detector:
    """Loads a trained adapter folder and scores texts."""

    def __init__(self, adapter_dir: str | Path, device: str = "cpu"):
        from peft import PeftModel
        from transformers import AutoTokenizer

        adapter_dir = Path(adapter_dir)
        self.meta = json.loads((adapter_dir / "detector.json").read_text())
        _, base = load_base(self.meta["base_model"])
        self.model = PeftModel.from_pretrained(base, adapter_dir).to(device).eval()
        self.tok = AutoTokenizer.from_pretrained(adapter_dir)
        self.threshold = float(self.meta["threshold"])
        self.device = device

    def score(self, texts: list[str], batch_size: int = 16) -> list[float]:
        """Injection probability per text (highest window score)."""
        return window_scores(self.model, self.tok, texts, MAX_LEN, batch_size, self.device)

    def is_injection(self, text: str) -> bool:
        return self.score([text])[0] >= self.threshold


@torch.no_grad()
def window_scores(model, tok, texts: list[str], max_len: int, batch_size: int = 16,
                  device: str = "cpu", injection_label: int = 1) -> list[float]:
    """Score each text by its most suspicious window of max_len tokens (windows overlap)."""
    enc = tok(texts, truncation=True, max_length=max_len, stride=STRIDE,
              return_overflowing_tokens=True, padding=True, return_tensors="pt")
    owner = enc.pop("overflow_to_sample_mapping").tolist()  # window -> text index
    enc.pop("offset_mapping", None)
    probs: list[float] = []
    for i in range(0, len(owner), batch_size):
        batch = {k: v[i:i + batch_size].to(device) for k, v in enc.items()}
        probs += torch.softmax(model(**batch).logits, dim=-1)[:, injection_label].tolist()
    best = [0.0] * len(texts)
    for text_i, p in zip(owner, probs):
        best[text_i] = max(best[text_i], p)
    return best
