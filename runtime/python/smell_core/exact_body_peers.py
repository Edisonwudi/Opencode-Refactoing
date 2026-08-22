"""Baseline peer accounting for bounded exact-body relocation checks."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any


BASELINE_EXACT_BODY_PEER_CONTRACT = (
    "stable-identity-then-explicit-ambiguous-lineage-v2"
)


@dataclass(frozen=True)
class ExactBodyLineage:
    new_indexes: tuple[int, ...]
    ambiguous: bool
    unknown_occurrence_count: int
    unmatched_non_target_peer_count: int


@dataclass(frozen=True)
class FrozenFunctionLineage:
    selected_index: int | None
    ambiguous: bool


def function_peer_identity(
    signature: Any,
    *,
    file_name: str,
    begin_line: int | None = None,
    end_line: int | None = None,
    target_endpoint: bool = False,
) -> dict[str, Any]:
    """Return the bounded declaration identity frozen for one exact-body peer."""

    return {
        "file": str(file_name).replace("\\", "/"),
        "declared_name": str(getattr(signature, "name", "") or ""),
        "declared_owner": str(
            getattr(signature, "owner_qualified_name", "")
            or getattr(signature, "owner", "")
            or ""
        ),
        "parameter_fingerprints": list(
            getattr(signature, "parameter_fingerprints", ()) or ()
        ),
        "begin_line": int(
            begin_line
            if begin_line is not None
            else getattr(signature, "start_line", 0) or 0
        ),
        "end_line": int(
            end_line
            if end_line is not None
            else getattr(signature, "end_line", 0) or 0
        ),
        "target_endpoint": bool(target_endpoint),
    }


def new_exact_body_occurrence_indexes(
    current_occurrences: Sequence[Mapping[str, Any]],
    baseline_peers: Sequence[Mapping[str, Any]],
    *,
    allow_unmatched_peer_quota: bool = False,
) -> list[int]:
    """Return current exact-body occurrences not explained by c000 peers.

    Stable declaration identities are consumed one-to-one first. Frozen target
    endpoints that still match remain visible to the relocation
    Guard. Callers may additionally allow unmatched non-target peers to provide
    an equal-sized quota for renamed or moved baseline decoys. A baseline target
    is never a peer and never contributes to that quota.
    """

    policy = "quota" if allow_unmatched_peer_quota else "strict"
    return list(classify_exact_body_lineage(
        current_occurrences,
        baseline_peers,
        peer_policy=policy,
    ).new_indexes)


def classify_exact_body_lineage(
    current_occurrences: Sequence[Mapping[str, Any]],
    baseline_peers: Sequence[Mapping[str, Any]],
    *,
    peer_policy: str,
) -> ExactBodyLineage:
    """Classify exact bodies after one-to-one baseline peer matching.

    ``quota`` is reserved for clone cardinality: unmatched non-target peers
    consume the same number of unknown current copies. ``unresolved`` is for a
    single frozen target: equal-or-lower unknown cardinality is ambiguous,
    while an excess still proves at least one new relocation. ``strict`` treats
    every unmatched current occurrence as new.
    """

    if peer_policy not in {"quota", "unresolved", "strict"}:
        raise ValueError(f"unsupported exact-body peer policy: {peer_policy}")
    current = [dict(item) for item in current_occurrences]
    peers = [dict(item) for item in baseline_peers]
    unmatched_current = set(range(len(current)))
    unmatched_peers = set(range(len(peers)))
    relevant: set[int] = set()

    for current_index in tuple(sorted(unmatched_current)):
        current_key = _stable_identity_key(current[current_index])
        if current_key is None:
            continue
        matches = [
            peer_index
            for peer_index in sorted(unmatched_peers)
            if _stable_identity_key(peers[peer_index]) == current_key
        ]
        if len(matches) != 1:
            continue
        peer_index = matches[0]
        unmatched_current.remove(current_index)
        unmatched_peers.remove(peer_index)
        if peers[peer_index].get("target_endpoint") is True:
            relevant.add(current_index)

    unmatched_non_target_peers = sum(
        peers[index].get("target_endpoint") is not True
        for index in unmatched_peers
    )
    unknown = sorted(unmatched_current)
    ambiguous = bool(
        peer_policy == "unresolved"
        and unknown
        and unmatched_non_target_peers
        and len(unknown) <= unmatched_non_target_peers
    )
    if peer_policy in {"quota", "unresolved"}:
        relevant.update(unknown[unmatched_non_target_peers:])
    else:
        relevant.update(unknown)
    return ExactBodyLineage(
        new_indexes=tuple(sorted(relevant)),
        ambiguous=ambiguous,
        unknown_occurrence_count=len(unknown),
        unmatched_non_target_peer_count=unmatched_non_target_peers,
    )


def function_peer_identity_matches(
    current: Mapping[str, Any],
    frozen: Mapping[str, Any],
) -> bool:
    current_key = _stable_identity_key(current)
    return current_key is not None and current_key == _stable_identity_key(frozen)


def classify_frozen_function_lineage(
    current_candidates: Sequence[Mapping[str, Any]],
    frozen_target: Mapping[str, Any],
    baseline_same_name_siblings: Sequence[Mapping[str, Any]],
) -> FrozenFunctionLineage:
    """Resolve one frozen overload without treating a sibling as the target.

    Exact target identity wins. Exact baseline siblings are then removed. A
    single remaining candidate is the target only when every frozen sibling is
    still accounted for; otherwise the lineage is explicitly unresolved.
    """

    current = [dict(item) for item in current_candidates]
    target_matches = [
        index
        for index, candidate in enumerate(current)
        if function_peer_identity_matches(candidate, frozen_target)
    ]
    if len(target_matches) == 1:
        return FrozenFunctionLineage(target_matches[0], False)
    if len(target_matches) > 1:
        return FrozenFunctionLineage(None, True)

    siblings = [dict(item) for item in baseline_same_name_siblings]
    unmatched_current = set(range(len(current)))
    unmatched_siblings = set(range(len(siblings)))
    for current_index in tuple(sorted(unmatched_current)):
        matches = [
            sibling_index
            for sibling_index in sorted(unmatched_siblings)
            if function_peer_identity_matches(
                current[current_index],
                siblings[sibling_index],
            )
        ]
        if len(matches) != 1:
            continue
        unmatched_current.remove(current_index)
        unmatched_siblings.remove(matches[0])

    if not unmatched_current:
        return FrozenFunctionLineage(None, False)
    if len(unmatched_current) == 1 and not unmatched_siblings:
        return FrozenFunctionLineage(next(iter(unmatched_current)), False)
    return FrozenFunctionLineage(None, True)


def _stable_identity_key(record: Mapping[str, Any]) -> tuple[Any, ...] | None:
    name = str(record.get("declared_name") or "")
    if not name:
        return None
    parameters = record.get("parameter_fingerprints")
    parameter_key = (
        tuple(str(value) for value in parameters)
        if isinstance(parameters, (list, tuple))
        else None
    )
    return (
        str(record.get("file") or "").replace("\\", "/"),
        name,
        str(record.get("declared_owner") or ""),
        parameter_key,
    )


__all__ = [
    "BASELINE_EXACT_BODY_PEER_CONTRACT",
    "ExactBodyLineage",
    "FrozenFunctionLineage",
    "classify_exact_body_lineage",
    "classify_frozen_function_lineage",
    "function_peer_identity",
    "function_peer_identity_matches",
    "new_exact_body_occurrence_indexes",
]
