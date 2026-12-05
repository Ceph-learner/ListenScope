"""Registry of optional deep backends refused for Issue #89 (no third-party deps)."""

from __future__ import annotations

from typing import Any

_PROVENANCE_REF = "docs/PROVENANCE.md"

_OPTIONAL_DEEP_BACKENDS: dict[str, dict[str, str]] = {
    "madmom": {
        "status": "refused",
        "reason": (
            "madmom pretrained weights cannot ship with this MIT app: "
            f"{_PROVENANCE_REF} records the code as BSD-2-Clause while the "
            "weights are reported as CC BY-NC-SA. They are not enabled."
        ),
    },
    "crepe": {
        "status": "refused",
        "reason": (
            "CREPE needs TensorFlow and is not enabled. "
            "Issue #89 does not add a deep-model dependency to Core."
        ),
    },
    "beatnet": {
        "status": "refused",
        "reason": (
            "BeatNet needs PyTorch and is not enabled. "
            "Issue #89 does not add a deep-model dependency to Core."
        ),
    },
}

_REFUSED_MODEL_IDS = frozenset(_OPTIONAL_DEEP_BACKENDS)


def describe_optional_backend(name: str) -> dict[str, Any]:
    """Return status and reason for a known optional backend name."""
    key = (name or "").strip().lower()
    entry = _OPTIONAL_DEEP_BACKENDS.get(key)
    if entry is None:
        return {"status": "unknown", "reason": ""}
    return {"status": entry["status"], "reason": entry["reason"]}


def refuse_if_optional_deep_model(model_id: str) -> str | None:
    """If model_id names a refused optional deep backend, return the refusal reason."""
    key = (model_id or "").strip().lower()
    if key not in _REFUSED_MODEL_IDS:
        return None
    return _OPTIONAL_DEEP_BACKENDS[key]["reason"]