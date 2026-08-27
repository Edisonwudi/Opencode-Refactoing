"""Shared Java detector normalization utilities."""
from __future__ import annotations

import re
from typing import Mapping

from ..detector_utils import (  # noqa: F401
    normalize_group,
    normalize_qualified_group,
    normalize_method,
    normalize_path,
    normalize_rel_path,
)


def erase_java_type(type_text: str, *, varargs_as_array: bool = True) -> str:
    """Return the Java declaration identity after generic type erasure."""
    text = re.sub(r"@\w+(?:\([^)]*\))?\s*", "", str(type_text or ""))
    text = re.sub(
        r"\b(final|public|protected|private|static|volatile|transient)\b",
        "",
        text,
    )
    if varargs_as_array:
        text = text.replace("...", "[]")
    text = re.sub(r"<.*>", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text.replace(" []", "[]")


def normalize_erased_qualified_group(value: str) -> str:
    """Canonicalize a Java parameter group using erased declared types."""
    members: list[str] = []
    for raw in str(value or "").split("|"):
        item = raw.strip()
        if not item:
            continue
        if ":" not in item:
            members.append(item)
            continue
        type_name, name = item.rsplit(":", 1)
        members.append(f"{erase_java_type(type_name)}:{name}")
    return normalize_qualified_group("|".join(members))


def is_parameter_group_owner_constructor(
    group_key: str,
    *,
    is_constructor: bool,
    parameters: Mapping[str, str],
    fields: Mapping[str, str],
    body_text: str,
) -> bool:
    """Return whether a constructor canonically owns one parameter group.

    A matching signature alone is insufficient: the owner must declare a
    same-name, same-type field for every group member and directly initialize
    each field from its corresponding constructor parameter.
    """
    if not is_constructor or not body_text:
        return False
    group = set(normalize_erased_qualified_group(group_key).split("|"))
    group.discard("")
    if not group:
        return False

    def descriptors(values: Mapping[str, str]) -> dict[str, str]:
        return {
            normalize_erased_qualified_group(
                f"{type_name}:{_stem_java_name(name)}"
            ): name
            for name, type_name in values.items()
        }

    parameter_descriptors = descriptors(parameters)
    field_descriptors = descriptors(fields)
    if not group.issubset(parameter_descriptors) or not group.issubset(
        field_descriptors
    ):
        return False
    for descriptor in group:
        parameter_name = parameter_descriptors[descriptor]
        field_name = field_descriptors[descriptor]
        assignment = re.compile(
            rf"\bthis\s*\.\s*{re.escape(field_name)}\s*=\s*"
            rf"{re.escape(parameter_name)}\b"
        )
        if not assignment.search(body_text):
            return False
    return True


def _stem_java_name(name: str) -> str:
    lowered = str(name or "").lower()
    cleaned = re.sub(r"[^a-z0-9_]", "", lowered)
    return cleaned or lowered
