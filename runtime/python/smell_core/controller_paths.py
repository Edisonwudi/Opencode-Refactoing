"""Shared classification of untracked controller inputs and evidence."""

_CONTROLLER_INJECTED_ROOTS = frozenset({
    ".idea",
    ".idea-refactoring",
    ".opencode",
    ".smell-artifacts",
})


def is_controller_injected_untracked_path(path: str) -> bool:
    """Exclude only controller-owned inputs/evidence, never build output."""
    normalized = path.replace("\\", "/").strip("/")
    if normalized == "opencode.json":
        return True
    return normalized.partition("/")[0] in _CONTROLLER_INJECTED_ROOTS
