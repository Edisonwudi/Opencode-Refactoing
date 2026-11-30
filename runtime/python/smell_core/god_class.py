"""Source-derived non-Java God Class metrics and product predicate.

Python and C++ are evaluated on the one caller-selected class definition.  C
datasets label a source module as the class-equivalent, so C is evaluated on
the complete caller-selected file.  Capture and verification both call the
same metric extractor and predicate below; ATFD is intentionally absent until
the non-Java target Guard has a resolved foreign-owner model.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from .analysis import (
    COMPLEXITY_NODE_TYPES,
    FUNCTION_NODE_TYPES,
    _actual_function_owner,
    _extract_declared_name,
    _find_declarator_name_node,
    _iter_nodes,
    _node_text,
    _parse_tree,
    count_meaningful_lines,
)


NONJAVA_GOD_CLASS_PROFILE_ID = "nonjava-product/god-class/source-multi-metric-v1"
NONJAVA_GOD_CLASS_THRESHOLDS = {
    "min_nom": 5,
    "min_wmc": 20,
    "nom": 10,
    "wmc": 30,
    "loc": 100,
    "strong_nom": 15,
    "strong_wmc": 50,
    "min_signals": 2,
}
NONJAVA_GOD_CLASS_UNSUPPORTED_METRICS = (
    {
        "name": "atfd",
        "participates_in_finding": False,
        "reason": "nonjava_foreign_owner_resolution_unavailable",
    },
)


def nonjava_god_class_product_profile(
    metrics: Mapping[str, Any] | None = None,
    *,
    responsibility_clusters: list[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Describe and evaluate the one non-Java God Class predicate."""
    values = {
        name: int((metrics or {}).get(name) or 0)
        for name in ("nom", "nof", "wmc", "loc")
    }
    thresholds = NONJAVA_GOD_CLASS_THRESHOLDS
    mandatory = [
        _condition("nom", values["nom"], thresholds["min_nom"]),
        _condition("wmc", values["wmc"], thresholds["min_wmc"]),
    ]
    signals = [
        _condition("nom", values["nom"], thresholds["nom"]),
        _condition("wmc", values["wmc"], thresholds["wmc"]),
        _condition("loc", values["loc"], thresholds["loc"]),
        {
            "name": "strong_nom_wmc",
            "operator": "nom>= and wmc>=",
            "boundaries": {
                "nom": thresholds["strong_nom"],
                "wmc": thresholds["strong_wmc"],
            },
            "values": {"nom": values["nom"], "wmc": values["wmc"]},
            "matched": (
                values["nom"] >= thresholds["strong_nom"]
                and values["wmc"] >= thresholds["strong_wmc"]
            ),
        },
    ]
    triggered = [str(item["name"]) for item in signals if item["matched"]]
    finding_present = bool(
        all(item["matched"] for item in mandatory)
        and len(triggered) >= thresholds["min_signals"]
    )
    profile = {
        "id": NONJAVA_GOD_CLASS_PROFILE_ID,
        "metric_definitions": {
            "nom": "direct target methods or C module function definitions",
            "nof": "declared target fields or C module global variables",
            "wmc": "sum of max(control-flow-node-count, 1) per operation",
            "loc": "nonblank noncomment lines in the selected target",
        },
        "metrics": values,
        "mandatory": mandatory,
        "signals": signals,
        "min_signals": thresholds["min_signals"],
        "triggered_signals": triggered,
        "unsupported_metrics": [
            dict(item) for item in NONJAVA_GOD_CLASS_UNSUPPORTED_METRICS
        ],
        "finding_present": finding_present,
        "pass": not finding_present,
    }
    if responsibility_clusters is not None:
        profile["responsibility_clusters"] = [
            dict(item) for item in responsibility_clusters
        ]
    return profile


def nonjava_god_class_metrics(
    source_text: str,
    language: str,
    *,
    class_name: str = "",
) -> dict[str, int]:
    """Extract NOM, NOF, WMC and meaningful LOC from one frozen target."""
    return dict(
        nonjava_god_class_snapshot(
            source_text,
            language,
            class_name=class_name,
        )["metrics"]
    )


def nonjava_god_class_snapshot(
    source_text: str,
    language: str,
    *,
    class_name: str = "",
) -> dict[str, Any]:
    """Return the product metrics plus source-derived extraction clusters."""
    if language not in {"python", "c", "cpp"}:
        raise ValueError(f"unsupported non-Java God Class language: {language}")
    source_bytes = source_text.encode("utf-8", errors="surrogateescape")
    root = _parse_tree(Path("<god-class-target>"), language, source_bytes)
    owner = (
        None
        if language == "c"
        else _selected_class(root, language, source_bytes, class_name)
    )
    methods = _method_definitions(root, owner, language)
    declarations = (
        _cpp_bodyless_method_declarations(root, owner)
        if language == "cpp"
        else []
    )
    external_methods = (
        _cpp_out_of_class_method_definitions(
            root,
            owner,
            source_bytes,
            declarations,
        )
        if language == "cpp"
        else []
    )
    nof = (
        _python_fields(root, owner, source_bytes)
        if language == "python"
        else _cpp_fields(root, owner)
        if language == "cpp"
        else _c_module_fields(root)
    )
    # A bodyless class declaration contributes the minimum WMC of one.  When
    # its definition is written as ``Owner::method`` in the same explicit
    # source file, replace that minimum with the real body complexity instead
    # of either ignoring the body (Guard bypass) or counting the operation
    # twice.  Inline definitions are already in ``methods`` and therefore
    # never enter ``external_methods``.
    wmc = (
        len(declarations)
        + sum(_method_complexity(method, language) for method in methods)
        + sum(
            max(0, _method_complexity(method, language) - 1)
            for method in external_methods
        )
    )
    loc_text = source_text
    if language == "cpp":
        loc_text = "\n".join([
            _node_text(source_bytes, owner),
            *(_node_text(source_bytes, method) for method in external_methods),
        ])
    metrics = {
        "nom": len(methods) + len(declarations),
        "nof": nof,
        "wmc": wmc,
        "loc": count_meaningful_lines(loc_text, language),
    }
    fields = _owner_field_names(root, owner, language, source_bytes)
    clusters = _responsibility_clusters(
        [*methods, *external_methods],
        fields=fields,
        owner=owner,
        source_bytes=source_bytes,
        language=language,
        metrics=metrics,
    )
    return {
        "metrics": metrics,
        "responsibility_clusters": clusters,
        "profile": nonjava_god_class_product_profile(
            metrics,
            responsibility_clusters=clusters,
        ),
    }


def _owner_field_names(
    root: Any,
    owner: Any,
    language: str,
    source_bytes: bytes,
) -> dict[str, str]:
    fields: dict[str, str] = {}
    if language == "python":
        for node in _iter_nodes(root):
            if node.type != "attribute":
                continue
            receiver = node.child_by_field_name("object")
            attribute = node.child_by_field_name("attribute")
            if (
                receiver is None
                or attribute is None
                or _node_text(source_bytes, receiver).strip()
                not in {"self", "cls"}
                or _nearest_ancestor(node, {"class_definition"}) != owner
            ):
                continue
            name = _node_text(source_bytes, attribute).strip()
            if name:
                fields[name] = ""
        return fields

    declarations = (
        [
            node
            for node in _iter_nodes(root)
            if node.type in {"field_declaration", "declaration"}
            and _is_direct_class_member(node, owner, "cpp")
        ]
        if language == "cpp"
        else [
            node
            for node in root.named_children
            if node.type == "declaration"
        ]
    )
    for declaration in declarations:
        for declarator in _declarators(declaration):
            if _is_callable_declarator(declarator):
                continue
            name_node = _find_declarator_name_node(declarator)
            name = (
                _node_text(source_bytes, name_node).strip()
                if name_node is not None
                else ""
            )
            if name:
                fields[name] = ""
    return fields


def _responsibility_clusters(
    methods: list[Any],
    *,
    fields: Mapping[str, str],
    owner: Any,
    source_bytes: bytes,
    language: str,
    metrics: Mapping[str, int],
    limit: int = 3,
) -> list[dict[str, Any]]:
    """Rank connected owner-field/call components as extraction candidates."""
    records: list[dict[str, Any]] = []
    for method in sorted(
        methods,
        key=lambda node: (int(node.start_point.row), int(node.start_byte)),
    ):
        name = str(
            _extract_declared_name(method, language, source_bytes) or ""
        ).strip().rsplit("::", 1)[-1]
        if not name or _is_constructor_name(name, owner, source_bytes, language):
            continue
        body = method.child_by_field_name("body")
        if body is None:
            continue
        used_fields = _direct_owner_field_uses(
            body,
            fields=set(fields),
            source_bytes=source_bytes,
            language=language,
        )
        records.append({
            "node": method,
            "name": name,
            "signature": _method_signature(method, name, source_bytes),
            "begin_line": int(method.start_point.row) + 1,
            "end_line": int(method.end_point.row) + 1,
            "wmc": _method_complexity(method, language),
            "loc": count_meaningful_lines(
                _node_text(source_bytes, method),
                language,
            ),
            "fields": used_fields,
            "retained_reason": _retained_declaration_reason(
                method,
                name=name,
                source_bytes=source_bytes,
                language=language,
            ),
        })
    if not records or limit <= 0:
        return []

    users_by_field: dict[str, set[int]] = {
        name: set() for name in fields
    }
    for index, record in enumerate(records):
        for name in record["fields"]:
            users_by_field.setdefault(name, set()).add(index)
    shared_fields = {
        name
        for name, users in users_by_field.items()
        if len(users) > len(records) / 2
    }
    adjacency = [set() for _ in records]
    for name, users in users_by_field.items():
        if name in shared_fields:
            continue
        for left in users:
            adjacency[left].update(right for right in users if right != left)

    methods_by_name: dict[str, list[int]] = {}
    for index, record in enumerate(records):
        methods_by_name.setdefault(str(record["name"]), []).append(index)
    for index, record in enumerate(records):
        for called in _direct_owner_calls(
            record["node"],
            source_bytes=source_bytes,
            language=language,
        ):
            for peer in methods_by_name.get(called, ()):
                if peer != index:
                    adjacency[index].add(peer)
                    adjacency[peer].add(index)

    coordinators = {
        index
        for index, peers in enumerate(adjacency)
        if len(peers) > len(records) / 2
    }
    for index in coordinators:
        for peer in tuple(adjacency[index]):
            adjacency[peer].discard(index)
        adjacency[index].clear()

    components: list[list[int]] = []
    unseen = set(range(len(records)))
    while unseen:
        seed = min(unseen)
        stack = [seed]
        component: set[int] = set()
        while stack:
            current = stack.pop()
            if current not in unseen:
                continue
            unseen.remove(current)
            component.add(current)
            stack.extend(sorted(adjacency[current] & unseen, reverse=True))
        components.append(sorted(component))

    nom_needed = max(
        1,
        int(metrics.get("nom") or 0)
        - int(NONJAVA_GOD_CLASS_THRESHOLDS["min_nom"])
        + 1,
    )
    wmc_needed = max(
        1,
        int(metrics.get("wmc") or 0)
        - int(NONJAVA_GOD_CLASS_THRESHOLDS["min_wmc"])
        + 1,
    )
    candidates: list[dict[str, Any]] = []
    for component in components:
        member_records = [records[index] for index in component]
        member_fields = sorted(
            name
            for name in set().union(
                *(record["fields"] for record in member_records)
            )
            - shared_fields
            if users_by_field.get(name)
            and users_by_field[name].issubset(component)
        )
        context_fields = sorted(
            set().union(*(record["fields"] for record in member_records))
            - set(member_fields)
        )
        retained = [
            record for record in member_records if record["retained_reason"]
        ]
        removable = [
            record for record in member_records if not record["retained_reason"]
        ]
        nom_reduction = len(removable)
        wmc_reduction = sum(int(record["wmc"]) for record in removable) + sum(
            max(0, int(record["wmc"]) - 1) for record in retained
        )
        loc_reduction = sum(int(record["loc"]) for record in removable) + sum(
            max(0, int(record["loc"]) - 1) for record in retained
        )
        nof_reduction = len(member_fields)
        if not any((nom_reduction, wmc_reduction, nof_reduction)):
            continue
        crosses_route = bool(
            int(metrics.get("nom") or 0) - nom_reduction
            < int(NONJAVA_GOD_CLASS_THRESHOLDS["min_nom"])
            or int(metrics.get("wmc") or 0) - wmc_reduction
            < int(NONJAVA_GOD_CLASS_THRESHOLDS["min_wmc"])
        )
        route_completion = max(
            nom_reduction / nom_needed,
            wmc_reduction / wmc_needed,
        )
        candidates.append({
            "cluster_id": (
                f"lines-{member_records[0]['begin_line']}-"
                f"{member_records[-1]['end_line']}"
            ),
            "kind": "owner-field-and-call-component",
            "method_count": len(member_records),
            "field_count": len(member_fields),
            "nom_reduction": nom_reduction,
            "nof_reduction": nof_reduction,
            "wmc_reduction": wmc_reduction,
            "loc_reduction": loc_reduction,
            "cohesion": round(
                sum(
                    len(record["fields"] & set(member_fields))
                    for record in member_records
                ) / (len(member_records) * len(member_fields)),
                3,
            ) if member_fields else 1.0,
            "retained_declaration_count": len(retained),
            "retained_declarations": [
                {
                    "signature": str(record["signature"])[:180],
                    "reason": str(record["retained_reason"]),
                }
                for record in retained[:6]
            ],
            "crosses_mandatory_route": crosses_route,
            "route_completion": round(route_completion, 3),
            "fields": [
                {"name": name, "type": str(fields.get(name) or "")[:120]}
                for name in member_fields[:6]
            ],
            "shared_context_fields": [
                {"name": name, "type": str(fields.get(name) or "")[:120]}
                for name in context_fields[:6]
            ],
            "methods": [
                {
                    "signature": str(record["signature"])[:180],
                    "begin_line": int(record["begin_line"]),
                    "wmc": int(record["wmc"]),
                    "loc": int(record["loc"]),
                    "retain_declaration": bool(record["retained_reason"]),
                }
                for record in member_records[:6]
            ],
            "omitted_field_count": max(0, len(member_fields) - 6),
            "omitted_shared_context_field_count": max(
                0, len(context_fields) - 6
            ),
            "omitted_method_count": max(0, len(member_records) - 6),
            "omitted_retained_declaration_count": max(0, len(retained) - 6),
        })
    candidates.sort(key=lambda item: (
        0 if item["crosses_mandatory_route"] else 1,
        -float(item["route_completion"]),
        -float(item["cohesion"]),
        -int(item["wmc_reduction"]),
        str(item["cluster_id"]),
    ))
    selected = candidates[:limit]
    for rank, item in enumerate(selected, start=1):
        item["rank"] = rank
    return selected


def _direct_owner_field_uses(
    body: Any,
    *,
    fields: set[str],
    source_bytes: bytes,
    language: str,
) -> set[str]:
    if not fields:
        return set()
    used: set[str] = set()
    for node in _iter_nodes(body):
        if language == "python" and node.type == "attribute":
            receiver = node.child_by_field_name("object")
            attribute = node.child_by_field_name("attribute")
            if (
                receiver is not None
                and attribute is not None
                and _node_text(source_bytes, receiver).strip()
                in {"self", "cls"}
            ):
                name = _node_text(source_bytes, attribute).strip()
                if name in fields:
                    used.add(name)
        elif language in {"c", "cpp"} and node.type in {
            "identifier",
            "field_identifier",
        }:
            name = _node_text(source_bytes, node).strip()
            if name in fields:
                used.add(name)
    return used


def _direct_owner_calls(
    method: Any,
    *,
    source_bytes: bytes,
    language: str,
) -> set[str]:
    body = method.child_by_field_name("body")
    if body is None:
        return set()
    call_types = {"call"} if language == "python" else {"call_expression"}
    called: set[str] = set()
    for node in _iter_nodes(body):
        if node.type not in call_types:
            continue
        function = node.child_by_field_name("function")
        if function is None:
            continue
        names = [
            _node_text(source_bytes, child).strip()
            for child in _iter_nodes(function)
            if child.type in {"identifier", "field_identifier", "attribute"}
        ]
        if names:
            called.add(names[-1].rsplit(".", 1)[-1].rsplit("::", 1)[-1])
    return called


def _method_signature(method: Any, name: str, source_bytes: bytes) -> str:
    declarator = method.child_by_field_name("declarator")
    parameters = method.child_by_field_name("parameters")
    value = (
        _node_text(source_bytes, declarator).strip()
        if declarator is not None
        else ""
    )
    if value:
        return value
    if parameters is not None:
        return f"{name}{_node_text(source_bytes, parameters).strip()}"
    return name


def _is_constructor_name(
    name: str,
    owner: Any,
    source_bytes: bytes,
    language: str,
) -> bool:
    if language == "python":
        return name in {"__init__", "__new__"}
    if language != "cpp" or owner is None:
        return False
    owner_name = _cpp_class_qualified_name(owner, source_bytes).rsplit("::", 1)[-1]
    return name in {owner_name, f"~{owner_name}"}


def _retained_declaration_reason(
    method: Any,
    *,
    name: str,
    source_bytes: bytes,
    language: str,
) -> str:
    if language == "python":
        return "public_api" if not name.startswith("_") else ""
    if language == "cpp":
        return "declared_api"
    prefix = _node_text(source_bytes, method).split("{", 1)[0]
    return "external_api" if "static" not in prefix.split() else ""


def _condition(name: str, value: int, boundary: int) -> dict[str, Any]:
    return {
        "name": name,
        "operator": ">=",
        "boundary": boundary,
        "value": value,
        "matched": value >= boundary,
    }


def _selected_class(
    root: Any,
    language: str,
    source_bytes: bytes,
    class_name: str,
) -> Any:
    if language == "cpp" and str(class_name or "").strip():
        requested = str(class_name).strip().replace(".", "::")
        requested_qualified = "::" in requested
        matches = []
        for node in _iter_nodes(root):
            if node.type not in {"class_specifier", "struct_specifier"}:
                continue
            if node.child_by_field_name("body") is None:
                continue
            qualified = _cpp_class_qualified_name(node, source_bytes)
            declared = qualified.rsplit("::", 1)[-1]
            if (
                requested_qualified
                and (
                    qualified == requested
                    or qualified.endswith(f"::{requested}")
                )
            ) or (
                not requested_qualified
                and declared == requested
            ):
                matches.append(node)
        if len(matches) != 1:
            raise ValueError(
                "selected C++ God Class owner is missing or ambiguous"
            )
        return matches[0]
    return _single_outer_class(root, language)


def _single_outer_class(root: Any, language: str) -> Any:
    class_types = (
        {"class_definition"}
        if language == "python"
        else {"class_specifier", "struct_specifier"}
    )
    outer = [
        node
        for node in _iter_nodes(root)
        if node.type in class_types
        and _nearest_ancestor(node, class_types) is None
    ]
    if len(outer) != 1:
        raise ValueError(
            "selected God Class text must contain exactly one outer class definition"
        )
    return outer[0]


def _cpp_class_qualified_name(owner: Any, source_bytes: bytes) -> str:
    parts: list[str] = []
    current = owner
    owner_types = {
        "namespace_definition",
        "class_specifier",
        "struct_specifier",
        "union_specifier",
    }
    while current is not None:
        if current.type in owner_types:
            name_node = current.child_by_field_name("name")
            name = (
                _node_text(source_bytes, name_node).strip()
                if name_node is not None
                else ""
            )
            if name:
                parts.append(name)
        current = current.parent
    parts.reverse()
    qualified = "::".join(parts)
    if not qualified:
        raise ValueError("selected C++ God Class owner has no declared name")
    return qualified


def _method_definitions(root: Any, owner: Any, language: str) -> list[Any]:
    nodes: list[Any] = []
    for node in _iter_nodes(root):
        if node.type not in FUNCTION_NODE_TYPES.get(language, set()):
            continue
        if language == "c":
            if _nearest_ancestor(node, FUNCTION_NODE_TYPES[language]) is None:
                nodes.append(node)
            continue
        if _is_direct_class_member(node, owner, language):
            nodes.append(node)
    return nodes


def _cpp_bodyless_method_declarations(root: Any, owner: Any) -> list[Any]:
    declarations: list[Any] = []
    for node in _iter_nodes(root):
        if node.type not in {"field_declaration", "declaration"}:
            continue
        if not _is_direct_class_member(node, owner, "cpp"):
            continue
        for declarator in _cpp_member_declarators(node):
            if _is_callable_declarator(declarator):
                declarations.append(declarator)
    return declarations


def _cpp_member_declarators(node: Any) -> list[Any]:
    """Recover a method declarator hidden by a trailing attribute macro."""
    declarators = _declarators(node)
    if any(_is_callable_declarator(item) for item in declarators):
        return declarators
    return [
        candidate
        for candidate in _iter_nodes(node)
        if candidate.type == "function_declarator"
        and _nearest_ancestor(candidate, {"function_declarator"}) is None
        and _nearest_ancestor(candidate, {"parameter_declaration"}) is None
    ]


def _cpp_out_of_class_method_definitions(
    root: Any,
    owner: Any,
    source_bytes: bytes,
    declarations: list[Any],
) -> list[Any]:
    """Return same-file definitions provably owned by the selected class.

    Name multiplicity is checked against bodyless declarations.  An unmatched
    or over-subscribed definition makes the metric unavailable instead of
    silently lowering WMC or guessing across overloads.
    """
    owner_name = _canonical_cpp_owner(
        _cpp_class_qualified_name(owner, source_bytes)
    )
    declaration_counts: dict[str, int] = {}
    for declarator in declarations:
        name_node = _find_declarator_name_node(declarator)
        name = (
            _node_text(source_bytes, name_node).strip().rsplit("::", 1)[-1]
            if name_node is not None
            else ""
        )
        if not name:
            raise ValueError(
                "selected C++ God Class method declaration is ambiguous"
            )
        declaration_counts[name] = declaration_counts.get(name, 0) + 1

    external: list[Any] = []
    matched_counts: dict[str, int] = {}
    for node in _iter_nodes(root):
        if node.type not in FUNCTION_NODE_TYPES.get("cpp", set()):
            continue
        # A definition lexically inside any class is inline, never an
        # out-of-class definition of the selected owner.  This also excludes
        # same-named class templates emitted in preprocessor alternatives.
        if _nearest_ancestor(
            node,
            {"class_specifier", "struct_specifier"},
        ) is not None:
            continue
        actual_owner = _canonical_cpp_owner(
            _actual_function_owner(node, "cpp", source_bytes)
        )
        if actual_owner != owner_name:
            continue
        declared_name = (
            _extract_declared_name(node, "cpp", source_bytes) or ""
        ).strip().rsplit("::", 1)[-1]
        if not declared_name:
            raise ValueError(
                "selected C++ God Class out-of-class definition is ambiguous"
            )
        matched_counts[declared_name] = (
            matched_counts.get(declared_name, 0) + 1
        )
        if matched_counts[declared_name] > declaration_counts.get(
            declared_name, 0
        ):
            raise ValueError(
                "selected C++ God Class out-of-class definition has no unique "
                "class declaration"
            )
        external.append(node)
    return external


def _canonical_cpp_owner(value: str) -> str:
    """Remove template argument spellings without erasing owner segments."""
    output: list[str] = []
    depth = 0
    for character in str(value or ""):
        if character == "<":
            depth += 1
        elif character == ">" and depth:
            depth -= 1
        elif depth == 0 and not character.isspace():
            output.append(character)
    return "".join(output)


def _method_complexity(method: Any, language: str) -> int:
    body = method.child_by_field_name("body")
    if body is None:
        return 1
    control_types = COMPLEXITY_NODE_TYPES.get(language, set())
    controls = sum(
        1
        for node in _iter_callable_body(body, language)
        if node.type in control_types
    )
    return max(controls, 1)


def _iter_callable_body(node: Any, language: str):
    yield node
    nested_callable_types = FUNCTION_NODE_TYPES.get(language, set())
    for child in node.children:
        if child.type in nested_callable_types or child.type == "lambda_expression":
            continue
        yield from _iter_callable_body(child, language)


def _python_fields(root: Any, owner: Any, source_bytes: bytes) -> int:
    fields: set[str] = set()
    for node in _iter_nodes(root):
        if node.type not in {"assignment", "augmented_assignment"}:
            continue
        if _nearest_ancestor(node, {"class_definition"}) != owner:
            continue
        left = node.child_by_field_name("left")
        if left is None:
            continue
        enclosing_method = _nearest_ancestor(node, {"function_definition"})
        if enclosing_method is None:
            for target in _iter_nodes(left):
                if target.type == "identifier":
                    fields.add(_node_text(source_bytes, target).strip())
        else:
            for target in _iter_nodes(left):
                if target.type != "attribute":
                    continue
                receiver = target.child_by_field_name("object")
                attribute = target.child_by_field_name("attribute")
                if (
                    receiver is not None
                    and attribute is not None
                    and _node_text(source_bytes, receiver).strip() in {"self", "cls"}
                ):
                    fields.add(_node_text(source_bytes, attribute).strip())
    fields.discard("")
    return len(fields)


def _cpp_fields(root: Any, owner: Any) -> int:
    count = 0
    for node in _iter_nodes(root):
        if node.type not in {"field_declaration", "declaration"}:
            continue
        if not _is_direct_class_member(node, owner, "cpp"):
            continue
        count += sum(
            1 for declarator in _declarators(node)
            if not _is_callable_declarator(declarator)
            and _find_declarator_name_node(declarator) is not None
        )
    return count


def _c_module_fields(root: Any) -> int:
    count = 0
    for node in root.named_children:
        if node.type != "declaration":
            continue
        count += sum(
            1 for declarator in _declarators(node)
            if not _is_callable_declarator(declarator)
            and _find_declarator_name_node(declarator) is not None
        )
    return count


def _declarators(node: Any) -> list[Any]:
    return [
        child
        for index, child in enumerate(node.children)
        if node.field_name_for_child(index) == "declarator"
    ]


def _is_callable_declarator(declarator: Any) -> bool:
    current = declarator
    while current is not None:
        if current.type == "function_declarator":
            inner = current.child_by_field_name("declarator")
            return not bool(
                inner is not None
                and any(
                    node.type == "pointer_declarator"
                    for node in _iter_nodes(inner)
                )
            )
        current = current.child_by_field_name("declarator")
    return False


def _is_direct_class_member(node: Any, owner: Any, language: str) -> bool:
    class_types = (
        {"class_definition"}
        if language == "python"
        else {"class_specifier", "struct_specifier"}
    )
    if _nearest_ancestor(node, class_types) != owner:
        return False
    # Only a callable between the node and its class makes it nested.  A macro
    # before a namespace can make tree-sitter wrap the whole remaining file in
    # a recovered function_definition; that outer recovery node must not hide
    # otherwise direct class members.
    current = node.parent
    while current is not None and current != owner:
        if current.type in FUNCTION_NODE_TYPES.get(language, set()):
            return False
        current = current.parent
    return current == owner


def _nearest_ancestor(node: Any, node_types: set[str]) -> Any:
    current = node.parent
    while current is not None:
        if current.type in node_types:
            return current
        current = current.parent
    return None
