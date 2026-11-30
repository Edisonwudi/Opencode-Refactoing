"""Shared language/smell routing for the sample matrix."""

from __future__ import annotations

from pathlib import Path


LANGUAGES = ("java", "python", "c", "cpp")
COMMON_SMELLS = (
    "code_clone_type1",
    "data_clumps",
    "dead_code",
    "feature_envy",
    "god_class",
    "long_method",
    "long_parameter_list",
    "mysterious_name",
    "nested_complexity",
    "switch_statements",
)
JAVA_SMELLS = (*COMMON_SMELLS[:9], "refused_bequest", COMMON_SMELLS[9])
AGENTS = {
    "java": "java-refactor-agent",
    "python": "smell-refactor-agent",
    "c": "smell-refactor-agent",
    "cpp": "smell-refactor-agent",
}

# The non-Java dead-code file is curated separately from the ordinary metric
# datasets.  Keeping the filename rule here makes all callers use the same
# frozen dataset rather than guessing from a tag or a directory listing.
DATASET_FILENAMES = {
    "dead_code": "dead_code_curated.csv",
}


def require_language(language: str) -> str:
    value = str(language).strip().lower()
    if value not in LANGUAGES:
        raise ValueError(f"Unsupported sample-matrix language: {language!r}")
    return value


def smells_for_language(language: str) -> tuple[str, ...]:
    return JAVA_SMELLS if require_language(language) == "java" else COMMON_SMELLS


def require_smell(language: str, smell: str) -> str:
    language = require_language(language)
    value = str(smell).strip()
    if value not in smells_for_language(language):
        raise ValueError(
            f"Unsupported {language} Skill-evolution smell: {smell!r}"
        )
    return value


def dataset_path(source: Path, language: str, smell: str) -> Path:
    language = require_language(language)
    smell = require_smell(language, smell)
    if language == "java":
        return source / "dataset" / "java" / "delivery_schema" / f"{smell}.csv"
    filename = DATASET_FILENAMES.get(smell, f"{smell}_30.csv")
    return source / "dataset" / "nonjava" / language / filename


def projects_manifest(source: Path, language: str) -> Path | None:
    """Return the explicit project manifest only where the matrix owns it.

    Java's delivery image uses the repository-pinned project manifest mounted
    by the host matrix.  Non-Java delivery images own their language-specific
    project environment and expose it through SMELL_PROJECTS.
    """

    if require_language(language) == "java":
        return source / "docker" / "java-refactor-delivery" / "projects.java.docker.yaml"
    return None


def agent_for_language(language: str) -> str:
    return AGENTS[require_language(language)]


def editable_skill_files(language: str) -> tuple[str, str]:
    return ("SKILL.md", f"references/{require_language(language)}.md")
