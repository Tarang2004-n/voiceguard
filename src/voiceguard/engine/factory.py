"""Dependency wiring for the evaluation engine."""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache

from voiceguard.config import Settings, get_settings
from voiceguard.detectors.llm import LLMVerifier, build_verifier
from voiceguard.detectors.ml import MLDetector
from voiceguard.detectors.pii import PiiDetector, build_pii_engine
from voiceguard.detectors.rules import RuleDetector
from voiceguard.engine.context import Thresholds
from voiceguard.engine.evaluator import Evaluator
from voiceguard.engine.policy_loader import latest_versions, load_policy_dir
from voiceguard.models.policy import PolicyDefinition


@lru_cache(maxsize=4)
def _ml(model_dir: str) -> MLDetector:
    from pathlib import Path

    return MLDetector(Path(model_dir))


def build_detectors(settings: Settings | None = None, ml: bool = True) -> list:
    s = settings or get_settings()
    dets: list = [RuleDetector(), PiiDetector(build_pii_engine(s.pii_engine))]
    if ml:
        dets.append(_ml(str(s.model_dir)))
    return dets


def build_evaluator(
    policies: Sequence[PolicyDefinition] | None = None,
    settings: Settings | None = None,
    verifier: LLMVerifier | None | str = "default",
    ml: bool = True,
) -> Evaluator:
    s = settings or get_settings()
    pols = list(policies) if policies is not None else latest_versions(load_policy_dir(s.policies_dir))
    ver = build_verifier(s) if verifier == "default" else verifier
    return Evaluator(
        pols,
        build_detectors(s, ml=ml),
        ver,  # type: ignore[arg-type]
        Thresholds(ml_review=s.ml_review_threshold, ml_uncertain_low=s.ml_uncertain_low),
    )
