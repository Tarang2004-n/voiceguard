"""Load versioned policy definitions from YAML."""

from __future__ import annotations

from pathlib import Path

import yaml

from voiceguard.models.policy import PolicyDefinition


class PolicyLoadError(ValueError):
    pass


def load_policy_file(path: Path) -> PolicyDefinition:
    data = yaml.safe_load(path.read_text())
    try:
        return PolicyDefinition.model_validate(data)
    except Exception as exc:  # pydantic ValidationError -> clearer message
        raise PolicyLoadError(f"{path.name}: {exc}") from exc


def load_policy_dir(directory: Path) -> list[PolicyDefinition]:
    """All versions in a directory. Duplicate (id, version) pairs with different content are rejected."""
    seen: dict[tuple[str, int], PolicyDefinition] = {}
    for path in sorted(directory.glob("*.yaml")):
        p = load_policy_file(path)
        key = (p.policy_id, p.version)
        if key in seen and seen[key].content_hash() != p.content_hash():
            raise PolicyLoadError(f"conflicting definitions for {p.policy_id} v{p.version}")
        seen[key] = p
    return list(seen.values())


def latest_versions(policies: list[PolicyDefinition]) -> list[PolicyDefinition]:
    latest: dict[str, PolicyDefinition] = {}
    for p in policies:
        if p.policy_id not in latest or p.version > latest[p.policy_id].version:
            latest[p.policy_id] = p
    return sorted(latest.values(), key=lambda p: p.policy_id)
