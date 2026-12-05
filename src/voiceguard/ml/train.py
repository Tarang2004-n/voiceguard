"""Train and evaluate the TF-IDF + Logistic Regression utterance classifier."""

from __future__ import annotations

import hashlib
import json
import platform
import time
from pathlib import Path

import joblib
import numpy as np
import sklearn
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, confusion_matrix, f1_score
from sklearn.pipeline import FeatureUnion, Pipeline

from voiceguard.ml.dataset import LABELS, generate

MODEL_FILE = "classifier.joblib"
METRICS_FILE = "metrics.json"


def build_pipeline(c: float, seed: int) -> Pipeline:
    features = FeatureUnion(
        [
            ("word", TfidfVectorizer(ngram_range=(1, 2), min_df=1, sublinear_tf=True, lowercase=True)),
            ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=2, sublinear_tf=True)),
        ]
    )
    clf = LogisticRegression(C=c, max_iter=3000, class_weight="balanced", random_state=seed)
    return Pipeline([("features", features), ("clf", clf)])


def train(out_dir: Path, seed: int = 42, per_template: int = 40) -> dict:
    t0 = time.perf_counter()
    data = generate(seed=seed, per_template=per_template)
    xtr, ytr = [s.text for s in data["train"]], [s.label for s in data["train"]]
    xva, yva = [s.text for s in data["val"]], [s.label for s in data["val"]]
    xte, yte = [s.text for s in data["test"]], [s.label for s in data["test"]]

    # model selection on the validation split only
    val_scores = {}
    for c in (0.5, 2.0, 8.0):
        m = build_pipeline(c, seed).fit(xtr, ytr)
        val_scores[c] = f1_score(yva, m.predict(xva), average="macro")
    best_c = max(val_scores, key=lambda c: (val_scores[c], -c))
    model = build_pipeline(best_c, seed).fit(xtr + xva, ytr + yva)

    pred = model.predict(xte)
    proba = model.predict_proba(xte)
    report = classification_report(yte, pred, labels=LABELS, output_dict=True, zero_division=0)
    cm = confusion_matrix(yte, pred, labels=LABELS).tolist()

    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / MODEL_FILE
    # Make the artifact byte-reproducible so model_version is a pure function of data + config:
    # TfidfVectorizer.stop_words_ is a set (pickled order depends on PYTHONHASHSEED; sklearn documents it as safe
    # to drop) and _stop_words_id caches id() (a memory address; recomputed lazily when absent).
    for _, vec in model.named_steps["features"].transformer_list:
        vec.stop_words_ = None
        vec.__dict__.pop("_stop_words_id", None)
    joblib.dump(model, path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    version = f"tfidf-lr-{digest}"
    metrics = {
        "model_version": version,
        "seed": seed,
        "split": "template-grouped (60/20/20 of templates per class); exact-text dedupe across splits",
        "sizes": {k: len(v) for k, v in data.items()},
        "selection": {
            "metric": "val macro-F1",
            "scores": {str(k): round(v, 4) for k, v in val_scores.items()},
            "best_C": best_c,
        },
        "test": {
            "accuracy": round(float(np.mean(np.array(pred) == np.array(yte))), 4),
            "macro_f1": round(float(report["macro avg"]["f1-score"]), 4),
            "per_class": {
                lbl: {k: round(float(report[lbl][k]), 4) for k in ("precision", "recall", "f1-score", "support")}
                for lbl in LABELS
            },
            "confusion_matrix": {"labels": LABELS, "matrix": cm},
            "mean_max_confidence": round(float(proba.max(axis=1).mean()), 4),
        },
        "environment": {
            "python": platform.python_version(),
            "sklearn": sklearn.__version__,
            "platform": platform.platform(),
        },
        "train_seconds": round(time.perf_counter() - t0, 2),
        "caveat": "Synthetic, template-generated data. Scores measure generalisation to unseen templates of "
        "the same synthetic distribution, not real customer calls.",
    }
    (out_dir / METRICS_FILE).write_text(json.dumps(metrics, indent=2))
    return metrics


def main() -> None:  # pragma: no cover - CLI
    import argparse

    from voiceguard.config import get_settings

    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--per-template", type=int, default=40)
    args = ap.parse_args()
    m = train(get_settings().model_dir, seed=args.seed, per_template=args.per_template)
    print(
        json.dumps(
            {k: m[k] for k in ("model_version", "sizes")}
            | {"test": {"accuracy": m["test"]["accuracy"], "macro_f1": m["test"]["macro_f1"]}},
            indent=2,
        )
    )
    for lbl, v in m["test"]["per_class"].items():
        print(f"  {lbl:30s} P={v['precision']:.3f} R={v['recall']:.3f} F1={v['f1-score']:.3f} n={v['support']}")


if __name__ == "__main__":  # pragma: no cover
    main()
