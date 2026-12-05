"""ML utterance classifier detector (TF-IDF + Logistic Regression)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import joblib

from voiceguard.ml.train import METRICS_FILE, MODEL_FILE, train
from voiceguard.models.events import CallEvent, EventType
from voiceguard.models.findings import Signal
from voiceguard.observability import get_logger

log = get_logger(__name__)


class MLDetector:
    name = "ml"

    def __init__(self, model_dir: Path, auto_train: bool = True) -> None:
        path = model_dir / MODEL_FILE
        if not path.exists():
            if not auto_train:
                raise FileNotFoundError(path)
            log.warning("model artifact missing; training deterministic baseline (seed=42)")
            train(model_dir)
        self.model = joblib.load(path)
        self.labels: list[str] = list(self.model.classes_)
        self.version = json.loads((model_dir / METRICS_FILE).read_text())["model_version"]

    def predict_proba(self, texts: list[str]) -> list[dict[str, float]]:
        if not texts:
            return []
        probs = self.model.predict_proba(texts)
        return [{lbl: float(p) for lbl, p in zip(self.labels, row, strict=True)} for row in probs]

    def detect(self, events: Sequence[CallEvent]) -> list[Signal]:
        utts = [e for e in events if e.event_type == EventType.UTTERANCE and e.text]
        out: list[Signal] = []
        for e, probs in zip(utts, self.predict_proba([e.text or "" for e in utts]), strict=True):
            label = max(probs, key=lambda k: probs[k])
            out.append(
                Signal(
                    detector=self.name,
                    detector_version=self.version,
                    label=label,
                    confidence=round(probs[label], 6),
                    event_id=e.event_id,
                    sequence=e.sequence,
                    details={"probs": {k: round(v, 6) for k, v in probs.items()}, "speaker": e.speaker},
                )
            )
        return out
