"""Level 1 structural/dialect/pointer validation and Level 2 profile-based QA runner."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import jsonschema
import yaml

from dartfx.fairschema.models import DatasetSchema, FAIRAnnotation, SchemaNode
from dartfx.fairschema.qa.models import (
    DuplicateCodeListGroup,
    FairQualityAssessment,
    ProfileDefinition,
    ProfileRule,
    QAFinding,
    QASeverity,
    QualityDimensionScore,
    SchemaValidationReport,
    calculate_quality_grade,
)
from dartfx.fairschema.seeders.base import sanitize_identifier

# Dynamically derived from FAIRAnnotation aliases + common alias variants in specs/examples
KNOWN_FAIR_KEYWORDS: frozenset[str] = frozenset(
    {
        *(info.alias for info in FAIRAnnotation.model_fields.values() if info.alias and info.alias.startswith("fair:")),
        "fair:unit",
        "fair:codedValues",
    }
)

_INTERNAL_REF_KEYS: tuple[str, ...] = (
    "$ref",
    "fair:variableRef",
    "fair:representedVariableRef",
    "fair:conceptualVariableRef",
    "fair:instanceVariableRef",
)

_MAP_CONTAINER_KEYS: frozenset[str] = frozenset(
    {
        "properties",
        "$defs",
        "definitions",
        "patternProperties",
        "fair:label",
        "fair:description",
        "fair:concept",
        "fair:license",
        "fair:provider",
        "fair:spatialCoverage",
        "fair:population",
        "fair:classification",
        "fair:measurementUnit",
        "fair:measurementTechnique",
        "fair:quantity",
        "fair:measurementScale",
        "fair:unitType",
        "fair:universe",
    }
)

_SENTINEL_TEXT_MARKERS: frozenset[str] = frozenset(
    {
        "na",
        "n/a",
        "dk",
        "don't know",
        "dont know",
        "did not answer",
        "no answer",
        "refused",
        "missing",
        "unknown",
        "skipped",
        "inapplicable",
        "not applicable",
    }
)

_SENTINEL_CODE_MARKERS: frozenset[str] = frozenset(
    {"-999", "-99", "-98", "-9", "-8", "-7", "99", "999", "9999", "99999"}
)

_DDI_URN_RE = re.compile(r"^urn:ddi:[A-Za-z0-9._-]+:[A-Za-z0-9._-]+:[A-Za-z0-9._-]+$")
_SEMVER_RE = re.compile(r"^(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")
_URI_SCHEME_RE = re.compile(r"^(?:https?://\S+|urn:\S+|did:\S+|ark:\S+|doi:\S+)$", re.IGNORECASE)


def _extract_ddi_urn_candidates(node: dict[str, Any], target: str) -> list[str]:
    candidates: list[str] = []
    for key in [part.strip() for part in target.split("|") if part.strip()]:
        val = node.get(key)
        if isinstance(val, str) and val.strip():
            candidates.append(val.strip())
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, str) and item.strip():
                    candidates.append(item.strip())
                elif isinstance(item, dict) and isinstance(item.get("identifier"), str):
                    candidates.append(item["identifier"].strip())
    return candidates


def _has_valid_ddi_urn(node: dict[str, Any], target: str) -> bool:
    return any(_DDI_URN_RE.fullmatch(cand) is not None for cand in _extract_ddi_urn_candidates(node, target))


def _has_valid_semver(node: dict[str, Any], target: str) -> bool:
    for key in [part.strip() for part in target.split("|") if part.strip()]:
        val = node.get(key)
        if isinstance(val, str) and _SEMVER_RE.fullmatch(val.strip()):
            return True
        if isinstance(val, dict):
            ident = val.get("identifier")
            if isinstance(ident, str) and _SEMVER_RE.fullmatch(ident.strip()):
                return True
    return False


def _has_valid_uri(node: dict[str, Any], target: str) -> bool:
    for key in [part.strip() for part in target.split("|") if part.strip()]:
        val = node.get(key)
        if isinstance(val, str) and _URI_SCHEME_RE.fullmatch(val.strip()):
            return True
    return False


def _has_distribution_link(schema_dict: dict[str, Any]) -> bool:
    links = schema_dict.get("links")
    if not isinstance(links, list):
        return False
    for lnk in links:
        if not isinstance(lnk, dict):
            continue
        rel = lnk.get("rel")
        rel_str = rel.strip().lower() if isinstance(rel, str) else ""
        href = lnk.get("href")
        media = lnk.get("targetMediaType")
        if (
            rel_str in {"enclosure", "datafile", "alternate", "service"}
            and isinstance(href, str)
            and bool(href.strip())
            and isinstance(media, str)
            and bool(media.strip())
        ):
            return True
    return False


def _to_schema_dict(schema: DatasetSchema | SchemaNode | dict[str, Any]) -> dict[str, Any]:
    if isinstance(schema, SchemaNode):
        return schema.to_dict()
    return dict(schema)


def list_builtin_qa_profiles() -> list[ProfileDefinition]:
    """Return metadata and definitions for all built-in FAIR Schema QA profiles."""
    builtin_dir = Path(__file__).parent / "builtin"
    profiles: list[ProfileDefinition] = []
    for path in sorted(builtin_dir.glob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        profiles.append(ProfileDefinition.model_validate(data))
    return profiles


def get_builtin_qa_profile(name: str) -> ProfileDefinition:
    """Load a built-in FAIR Schema QA profile by ID ('recommended', 'cdif', 'ai-ready', 'schema')."""
    normalized = name.strip().lower().replace("-", "_")
    builtin_dir = Path(__file__).parent / "builtin"
    candidates = [builtin_dir / f"{normalized}.yaml", builtin_dir / f"{name.strip().lower()}.yaml"]
    for file_path in candidates:
        if file_path.is_file():
            data = yaml.safe_load(file_path.read_text(encoding="utf-8"))
            return ProfileDefinition.model_validate(data)

    available = [p.profile.id for p in list_builtin_qa_profiles()]
    raise ValueError(f"Unknown built-in QA profile: '{name}'. Available: {', '.join(sorted(available))}")


def load_qa_profile(source: ProfileDefinition | str | Path | None = None) -> ProfileDefinition:
    """Load a QA profile from a model, built-in profile ID, or YAML file path."""
    if source is None:
        return get_builtin_qa_profile("recommended")
    if isinstance(source, ProfileDefinition):
        return source
    if isinstance(source, Path):
        data = yaml.safe_load(source.read_text(encoding="utf-8"))
        return ProfileDefinition.model_validate(data)
    if isinstance(source, str):
        path = Path(source)
        if path.is_file() or source.endswith((".yaml", ".yml")):
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            return ProfileDefinition.model_validate(data)
        return get_builtin_qa_profile(source)
    raise TypeError(f"Invalid QA profile source type: {type(source).__name__}")


def _resolve_json_pointer(root: dict[str, Any], pointer: str) -> tuple[bool, Any]:
    """Resolve an RFC 6901 internal JSON Pointer (``#/...``) inside ``root``."""
    if pointer in ("#", "#/"):
        return True, root
    if not pointer.startswith("#/"):
        return False, None
    tokens = pointer[2:].split("/")
    current: Any = root
    for raw_token in tokens:
        token = raw_token.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict):
            if token not in current:
                return False, None
            current = current[token]
        elif isinstance(current, list):
            try:
                idx = int(token)
                current = current[idx]
            except (ValueError, IndexError):
                return False, None
        else:
            return False, None
    return True, current


def _collect_strict_and_pointer_errors(
    obj: Any,
    root: dict[str, Any],
    path: str,
    strict_errors: list[str],
    pointer_errors: list[str],
    *,
    strict: bool,
    is_map_container: bool = False,
) -> None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            child_path = f"{path}/{key}" if path != "#" else f"#/{key}"
            if strict and not is_map_container and isinstance(key, str) and key.startswith("fair:"):
                if key not in KNOWN_FAIR_KEYWORDS:
                    strict_errors.append(f"Unrecognized or misspelled FAIR keyword '{key}' at '{path}'.")
            if isinstance(key, str) and key in _INTERNAL_REF_KEYS and isinstance(value, str):
                if value.startswith("#"):
                    ok, _ = _resolve_json_pointer(root, value)
                    if not ok:
                        pointer_errors.append(f"Broken internal reference '{value}' at '{child_path}'.")
            _collect_strict_and_pointer_errors(
                value,
                root,
                child_path,
                strict_errors,
                pointer_errors,
                strict=strict,
                is_map_container=(isinstance(key, str) and key in _MAP_CONTAINER_KEYS),
            )
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _collect_strict_and_pointer_errors(
                item,
                root,
                f"{path}/{idx}",
                strict_errors,
                pointer_errors,
                strict=strict,
                is_map_container=False,
            )


def validate_level1_schema(
    schema: DatasetSchema | SchemaNode | dict[str, Any],
    *,
    strict: bool = True,
) -> tuple[list[str], list[str], list[str]]:
    """Run Level 1 validation: JSON Schema Draft 2020-12 check, strict ``fair:`` keywords, and pointer integrity."""
    schema_dict = _to_schema_dict(schema)
    schema_errors: list[str] = []
    strict_keyword_errors: list[str] = []
    pointer_errors: list[str] = []

    try:
        jsonschema.Draft202012Validator.check_schema(schema_dict)
    except jsonschema.SchemaError as exc:
        loc = "/".join(str(p) for p in exc.absolute_path) if exc.absolute_path else "root"
        schema_errors.append(f"{exc.message} (at #{('/' + loc) if loc != 'root' else ''})")

    _collect_strict_and_pointer_errors(
        schema_dict,
        schema_dict,
        "#",
        strict_keyword_errors,
        pointer_errors,
        strict=strict,
        is_map_container=False,
    )

    return schema_errors, strict_keyword_errors, pointer_errors


def _is_nested_dataset_container(node: dict[str, Any]) -> bool:
    """Detect nested array-of-objects or object-with-properties dataset containers."""
    if isinstance(node.get("properties"), dict) and node.get("properties"):
        return True
    items = node.get("items")
    if isinstance(items, dict) and isinstance(items.get("properties"), dict) and items.get("properties"):
        return True
    return False


def _collect_leaf_variables(
    schema_dict: dict[str, Any],
    base_pointer: str = "#",
) -> list[tuple[str, str, dict[str, Any]]]:
    """Collect ``(json_pointer, var_name, prop_dict)`` for all documented variables, including nested tables."""
    results: list[tuple[str, str, dict[str, Any]]] = []
    props = schema_dict.get("properties")
    if isinstance(props, dict):
        for var_name, prop_val in props.items():
            if not isinstance(prop_val, dict):
                continue
            ptr = f"{base_pointer}/properties/{var_name}"
            if _is_nested_dataset_container(prop_val):
                if isinstance(prop_val.get("properties"), dict):
                    results.extend(_collect_leaf_variables(prop_val, ptr))
                elif isinstance(prop_val.get("items"), dict):
                    results.extend(_collect_leaf_variables(prop_val["items"], f"{ptr}/items"))
            else:
                results.append((ptr, var_name, prop_val))
    elif isinstance(schema_dict.get("items"), dict):
        results.extend(_collect_leaf_variables(schema_dict["items"], f"{base_pointer}/items"))
    return results


def _resolve_effective_node(
    node: dict[str, Any],
    root: dict[str, Any],
    seen: set[str] | None = None,
) -> dict[str, Any]:
    """Merge inherited properties from local ``$ref``, ``allOf``, and FAIR variable cascade pointers."""
    visited = set(seen or set())
    merged: dict[str, Any] = {}

    # Follow cascade and $ref pointers first so local properties override cleanly
    ref_candidates: list[str] = []
    for key in ("fair:conceptualVariableRef", "fair:representedVariableRef", "fair:variableRef", "$ref"):
        val = node.get(key)
        if isinstance(val, str) and val.startswith("#/"):
            ref_candidates.append(val)

    all_of = node.get("allOf")
    if isinstance(all_of, list):
        for sub in all_of:
            if isinstance(sub, dict):
                sub_ref = sub.get("$ref")
                if isinstance(sub_ref, str) and sub_ref.startswith("#/"):
                    ref_candidates.append(sub_ref)
                else:
                    merged.update(sub)

    for ref_ptr in ref_candidates:
        if ref_ptr in visited:
            continue
        visited.add(ref_ptr)
        ok, target = _resolve_json_pointer(root, ref_ptr)
        if ok and isinstance(target, dict):
            resolved_target = _resolve_effective_node(target, root, visited)
            for tk, tv in resolved_target.items():
                if tk not in ("$id", "title", "description") or tk not in node:
                    merged.setdefault(tk, tv)

    merged.update(node)
    return merged


def _has_any_target(obj: dict[str, Any], target_expr: str) -> bool:
    """Return True if any pipe-separated keyword in ``target_expr`` is non-empty on ``obj``."""
    for key in target_expr.split("|"):
        k = key.strip()
        val = obj.get(k)
        if val is None:
            continue
        if isinstance(val, str) and not val.strip():
            continue
        if isinstance(val, (list, dict)) and len(val) == 0:
            continue
        return True
    return False


def _extract_inline_codelist(prop_dict: dict[str, Any]) -> tuple[str, list[tuple[Any, bool, str | None]]] | None:
    """Return ``(kind, [(const_val, is_sentinel, title)])`` if ``prop_dict`` holds an inline enum/oneOf."""
    if "$ref" in prop_dict:
        return None
    one_of = prop_dict.get("oneOf")
    if isinstance(one_of, list) and len(one_of) >= 2 and all(isinstance(x, dict) and "const" in x for x in one_of):
        items = [
            (
                item["const"],
                bool(item.get("fair:sentinel") is True),
                str(item["title"]) if item.get("title") is not None else None,
            )
            for item in one_of
        ]
        return "oneOf", items
    enum_vals = prop_dict.get("enum")
    if isinstance(enum_vals, list) and len(enum_vals) >= 2:
        enum_items: list[tuple[Any, bool, str | None]] = [(val, False, None) for val in enum_vals if val is not None]
        if len(enum_items) >= 2:
            return "enum", enum_items
    return None


def _codelist_signature(items: list[tuple[Any, bool, str | None]]) -> str:
    canonical = sorted((type(val).__name__, str(val)) for val, _sent, _lbl in items)
    payload = json.dumps(canonical, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _looks_like_sentinel(value: Any, title: str | None = None) -> bool:
    if value is None:
        return True
    s = str(value).strip()
    if s in _SENTINEL_CODE_MARKERS or s.lower() in _SENTINEL_TEXT_MARKERS:
        return True
    if title:
        low_title = title.strip().lower()
        if any(marker in low_title for marker in _SENTINEL_TEXT_MARKERS):
            return True
    return False


def find_duplicate_inline_codelists(
    schema: DatasetSchema | SchemaNode | dict[str, Any],
    *,
    min_occurrences: int = 2,
) -> list[DuplicateCodeListGroup]:
    """Identify inline ``enum``/``oneOf`` definitions repeated across multiple variables."""
    schema_dict = _to_schema_dict(schema)
    groups: dict[str, tuple[list[str], list[Any]]] = {}
    for ptr, _var_name, prop_dict in _collect_leaf_variables(schema_dict):
        extracted = _extract_inline_codelist(prop_dict)
        if not extracted:
            continue
        _kind, items = extracted
        sig = _codelist_signature(items)
        if sig not in groups:
            groups[sig] = ([], [val for val, _s, _t in items[:8]])
        groups[sig][0].append(ptr)

    results: list[DuplicateCodeListGroup] = []
    for sig, (paths, sample_codes) in groups.items():
        if len(paths) >= min_occurrences:
            results.append(DuplicateCodeListGroup(signature=sig, variable_paths=paths, sample_codes=sample_codes))
    return results


def _set_by_pointer(root: dict[str, Any], pointer: str, new_dict: dict[str, Any]) -> None:
    tokens = [t.replace("~1", "/").replace("~0", "~") for t in pointer[2:].split("/")]
    current: Any = root
    for token in tokens[:-1]:
        current = current[token]
    current[tokens[-1]] = new_dict


def harmonize_inline_codelists(
    schema: DatasetSchema | SchemaNode | dict[str, Any],
    *,
    min_occurrences: int = 2,
) -> tuple[DatasetSchema, int]:
    """Extract repeated (or all, when ``min_occurrences=1``) inline code lists into ``#/$defs``.

    Returns:
        Tuple of ``(updated_DatasetSchema, extracted_codelist_count)``.
    """
    schema_dict = _to_schema_dict(schema)
    defs = dict(schema_dict.get("$defs") or {})
    used_keys = set(defs.keys())

    by_sig: dict[str, list[tuple[str, str, dict[str, Any], str, list[tuple[Any, bool, str | None]]]]] = {}
    for ptr, var_name, prop_dict in _collect_leaf_variables(schema_dict):
        extracted = _extract_inline_codelist(prop_dict)
        if not extracted:
            continue
        kind, items = extracted
        sig = _codelist_signature(items)
        by_sig.setdefault(sig, []).append((ptr, var_name, prop_dict, kind, items))

    extracted_count = 0
    for _sig, entries in by_sig.items():
        if len(entries) < min_occurrences:
            continue
        first_ptr, first_var, first_prop, kind, items = entries[0]
        base_name = sanitize_identifier(f"CL_{first_var}")
        def_key = base_name
        suffix = 2
        while def_key in used_keys:
            def_key = f"{base_name}_{suffix}"
            suffix += 1
        used_keys.add(def_key)

        if kind == "oneOf" and isinstance(first_prop.get("oneOf"), list):
            one_of_items = []
            for raw_item in first_prop["oneOf"]:
                item_copy = dict(raw_item)
                if "fair:sentinel" not in item_copy and _looks_like_sentinel(
                    item_copy.get("const"),
                    str(item_copy.get("title")) if item_copy.get("title") is not None else None,
                ):
                    item_copy["fair:sentinel"] = True
                one_of_items.append(item_copy)
        else:
            one_of_items = []
            for val, is_sent, lbl in items:
                entry: dict[str, Any] = {"const": val, "title": lbl or str(val)}
                if is_sent or _looks_like_sentinel(val, lbl):
                    entry["fair:sentinel"] = True
                one_of_items.append(entry)

        inferred_type = first_prop.get("type")
        def_node: dict[str, Any] = {
            "title": f"Shared CodeList ({', '.join(e[1] for e in entries[:3])})",
            "oneOf": one_of_items,
        }
        if inferred_type:
            def_node["type"] = inferred_type
        defs[def_key] = def_node
        extracted_count += 1

        for ptr, _vname, prop_dict, _k, _items in entries:
            updated_prop = {k: v for k, v in prop_dict.items() if k not in ("enum", "oneOf")}
            updated_prop["$ref"] = f"#/$defs/{def_key}"
            _set_by_pointer(schema_dict, ptr, updated_prop)

    if defs:
        schema_dict["$defs"] = defs
    return DatasetSchema.from_dict(schema_dict), extracted_count


def _is_numeric_node(eff_node: dict[str, Any]) -> bool:
    raw_type = eff_node.get("type")
    if isinstance(raw_type, list):
        types = {str(t) for t in raw_type if t != "null"}
    elif raw_type is not None:
        types = {str(raw_type)}
    else:
        types = set()
    return bool(types & {"number", "integer"}) and "oneOf" not in eff_node and "enum" not in eff_node


def _evaluate_rule(
    rule: ProfileRule,
    schema_dict: dict[str, Any],
    leaf_vars: list[tuple[str, str, dict[str, Any], dict[str, Any]]],
) -> tuple[bool, list[QAFinding]]:
    findings: list[QAFinding] = []

    if rule.scope == "root":
        if rule.rule == "links_have_checksum":
            links = schema_dict.get("links")
            if not isinstance(links, list) or not links:
                return True, []
            download_links = [
                (idx, lnk)
                for idx, lnk in enumerate(links)
                if isinstance(lnk, dict) and lnk.get("rel") in ("enclosure", "datafile", "alternate")
            ]
            if not download_links:
                return True, []
            missing = [
                (idx, lnk)
                for idx, lnk in download_links
                if not isinstance(lnk.get("fair:checksum"), dict) or not lnk["fair:checksum"].get("value")
            ]
            for idx, lnk in missing:
                findings.append(
                    QAFinding(
                        rule_id=rule.id,
                        message=f"{rule.message} (link '{lnk.get('title') or lnk.get('href')}')",
                        severity=rule.severity,
                        location=f"#/links/{idx}",
                        dimension=rule.dimension,
                        remediation=rule.remediation,
                    )
                )
            return len(missing) == 0, findings

        if rule.rule == "links_have_distribution":
            passed = _has_distribution_link(schema_dict)
            if not passed:
                findings.append(
                    QAFinding(
                        rule_id=rule.id,
                        message=rule.message,
                        severity=rule.severity,
                        location="#/links",
                        dimension=rule.dimension,
                        remediation=rule.remediation,
                    )
                )
            return passed, findings

        if rule.rule == "ddi_urn":
            passed = _has_valid_ddi_urn(schema_dict, rule.target)
        elif rule.rule == "semver":
            passed = _has_valid_semver(schema_dict, rule.target)
        elif rule.rule == "valid_uri":
            passed = _has_valid_uri(schema_dict, rule.target)
        else:
            passed = _has_any_target(schema_dict, rule.target)

        if not passed:
            first_key = rule.target.split("|")[0].strip()
            findings.append(
                QAFinding(
                    rule_id=rule.id,
                    message=rule.message,
                    severity=rule.severity,
                    location=f"#/{first_key}",
                    dimension=rule.dimension,
                    remediation=rule.remediation,
                )
            )
        return passed, findings

    if rule.scope == "schema" and rule.rule == "no_inline_duplicate_enums":
        dups = find_duplicate_inline_codelists(schema_dict, min_occurrences=2)
        if not dups:
            return True, []
        for grp in dups:
            findings.append(
                QAFinding(
                    rule_id=rule.id,
                    message=(
                        f"{rule.message} ({len(grp.variable_paths)} variables share "
                        f"codes {grp.sample_codes[:4]}: {', '.join(grp.variable_paths)})"
                    ),
                    severity=rule.severity,
                    location=grp.variable_paths[0],
                    dimension=rule.dimension,
                    remediation=rule.remediation,
                )
            )
        return False, findings

    if rule.scope == "property":
        if not leaf_vars:
            return True, []

        if rule.rule == "numeric_unit":
            numeric_vars = [entry for entry in leaf_vars if _is_numeric_node(entry[3])]
            if not numeric_vars:
                return True, []
            missing = [entry for entry in numeric_vars if not _has_any_target(entry[3], rule.target)]
            for ptr, vname, _raw, _eff in missing:
                findings.append(
                    QAFinding(
                        rule_id=rule.id,
                        message=f"Variable '{vname}': {rule.message}",
                        severity=rule.severity,
                        location=ptr,
                        dimension=rule.dimension,
                        remediation=rule.remediation,
                    )
                )
            return len(missing) == 0, findings

        if rule.rule == "coded_sentinel":
            coded_missing_sentinel: list[tuple[str, str]] = []
            for ptr, vname, _raw, eff in leaf_vars:
                one_of = eff.get("oneOf")
                enum_vals = eff.get("enum")
                if isinstance(one_of, list):
                    for item in one_of:
                        if isinstance(item, dict) and "const" in item:
                            is_sent = item.get("fair:sentinel") is True
                            title = str(item["title"]) if item.get("title") is not None else None
                            if not is_sent and _looks_like_sentinel(item["const"], title):
                                coded_missing_sentinel.append((ptr, vname))
                                break
                elif isinstance(enum_vals, list):
                    if any(_looks_like_sentinel(val) for val in enum_vals):
                        coded_missing_sentinel.append((ptr, vname))
            for ptr, vname in coded_missing_sentinel:
                findings.append(
                    QAFinding(
                        rule_id=rule.id,
                        message=f"Variable '{vname}': {rule.message}",
                        severity=rule.severity,
                        location=ptr,
                        dimension=rule.dimension,
                        remediation=rule.remediation,
                    )
                )
            return len(coded_missing_sentinel) == 0, findings

        if rule.rule == "min_coverage":
            threshold = rule.min_coverage if rule.min_coverage is not None else 100.0
            passing_count = 0
            failing_entries: list[tuple[str, str]] = []
            for ptr, vname, _raw, eff in leaf_vars:
                if _has_any_target(eff, rule.target):
                    passing_count += 1
                else:
                    failing_entries.append((ptr, vname))
            pct = (passing_count / len(leaf_vars)) * 100.0
            if pct >= threshold:
                return True, []
            for ptr, vname in failing_entries[:25]:
                findings.append(
                    QAFinding(
                        rule_id=rule.id,
                        message=f"Variable '{vname}': {rule.message} (coverage {pct:.0f}% < {threshold:.0f}%)",
                        severity=rule.severity,
                        location=ptr,
                        dimension=rule.dimension,
                        remediation=rule.remediation,
                    )
                )
            return False, findings

    return True, []


def evaluate_qa_profile(
    schema: DatasetSchema | SchemaNode | dict[str, Any],
    profile: ProfileDefinition | str | Path | None = "recommended",
) -> FairQualityAssessment:
    """Evaluate a FAIR Data Schema against a declarative Level 2 QA profile."""
    schema_dict = _to_schema_dict(schema)
    profile_def = load_qa_profile(profile)

    raw_leaf_vars = _collect_leaf_variables(schema_dict)
    leaf_vars: list[tuple[str, str, dict[str, Any], dict[str, Any]]] = [
        (ptr, vname, raw_node, _resolve_effective_node(raw_node, schema_dict)) for ptr, vname, raw_node in raw_leaf_vars
    ]

    dim_totals: dict[str, list[int]] = {dim_key: [0, 0] for dim_key in profile_def.dimensions}
    findings: list[QAFinding] = []

    for rule in profile_def.rules:
        if rule.dimension not in dim_totals:
            dim_totals[rule.dimension] = [0, 0]
        passed, rule_findings = _evaluate_rule(rule, schema_dict, leaf_vars)
        dim_totals[rule.dimension][1] += 1
        if passed:
            dim_totals[rule.dimension][0] += 1
        findings.extend(rule_findings)

    dimensions: dict[str, QualityDimensionScore] = {}
    total_passed = 0
    total_checked = 0
    for dim_key, (passed_cnt, total_cnt) in dim_totals.items():
        label = profile_def.dimensions.get(dim_key, dim_key.replace("_", " ").title())
        score = round((passed_cnt / total_cnt) * 100.0, 2) if total_cnt > 0 else 100.0
        status = "pass" if score >= 80.0 else ("review" if score >= 50.0 else "action_needed")
        dimensions[dim_key] = QualityDimensionScore(
            dimension=dim_key,
            label=label,
            score=score,
            status=status,
            passed_checks=passed_cnt,
            total_checks=total_cnt,
        )
        total_passed += passed_cnt
        total_checked += total_cnt

    overall_score = round((total_passed / total_checked) * 100.0, 2) if total_checked > 0 else 100.0
    grade, overall_status = calculate_quality_grade(overall_score)

    errors_count = sum(1 for f in findings if f.severity == QASeverity.ERROR)
    warnings_count = sum(1 for f in findings if f.severity == QASeverity.WARNING)
    infos_count = sum(1 for f in findings if f.severity == QASeverity.INFO)

    if errors_count > 0 and overall_status == "pass":
        overall_status = "warning"

    return FairQualityAssessment(
        profile_id=profile_def.profile.id,
        profile_name=profile_def.profile.name,
        overall_score=overall_score,
        grade=grade,
        status=overall_status,
        total_rules_checked=total_checked,
        errors_count=errors_count,
        warnings_count=warnings_count,
        infos_count=infos_count,
        dimensions=dimensions,
        findings=findings,
    )


def evaluate_fair_schema(
    schema: DatasetSchema | SchemaNode | dict[str, Any],
    *,
    profile: ProfileDefinition | str | Path | None = "recommended",
    strict: bool = True,
    stamp_quality: bool = False,
) -> SchemaValidationReport:
    """Run two-level validation (Level 1 structural/strict/pointers + Level 2 QA profile)."""
    schema_errors, strict_errors, pointer_errors = validate_level1_schema(schema, strict=strict)
    valid = not (schema_errors or strict_errors or pointer_errors)

    quality: FairQualityAssessment | None = None
    if profile is not None and (not isinstance(profile, str) or profile.strip().lower() != "none"):
        quality = evaluate_qa_profile(schema, profile=profile)
        if stamp_quality and isinstance(schema, DatasetSchema):
            entry = quality.to_fair_quality_entry()
            existing = list(schema.fair_quality or [])
            # Replace prior fair-schema-qa-profile entry for same profile_id if present
            filtered = [
                item
                for item in existing
                if not (
                    isinstance(item, dict)
                    and item.get("type") == "fair-schema-qa-profile"
                    and item.get("profileId") == quality.profile_id
                )
            ]
            filtered.append(entry)
            schema.fair_quality = filtered

    return SchemaValidationReport(
        valid=valid,
        schema_errors=schema_errors,
        strict_keyword_errors=strict_errors,
        pointer_errors=pointer_errors,
        quality=quality,
    )


def validate_fairschema(
    data: DatasetSchema | SchemaNode | dict[str, Any] | str | Path,
    *,
    profile: ProfileDefinition | str | Path | None = "recommended",
    strict: bool = False,
    include_profile: bool = True,
    max_issues: int = 200,
    min_severity: str = "warning",
) -> Any:
    """Validate a FAIRSchema artifact and return a unified ``dartfx.utils.validation.ValidationReport``."""
    import time

    from dartfx.utils.validation import (
        DimensionScore,
        ValidationIssue,
        ValidationLevel,
        ValidationReport,
        ValidationSeverity,
        dimension_status_from_score,
    )

    t0 = time.perf_counter()
    issues: list[ValidationIssue] = []
    engines_run: list[str] = ["jsonschema"]

    schema_obj: DatasetSchema | SchemaNode | dict[str, Any] | None = None
    if isinstance(data, Path):
        try:
            schema_obj = json.loads(data.read_text(encoding="utf-8"))
        except Exception as exc:
            issues.append(
                ValidationIssue(
                    code="schema.parse_error",
                    level=ValidationLevel.SCHEMA,
                    severity=ValidationSeverity.ERROR,
                    message=str(exc),
                    location=str(data),
                    engine="jsonschema",
                )
            )
    elif isinstance(data, str):
        stripped = data.lstrip()
        if stripped.startswith("{"):
            try:
                schema_obj = json.loads(data)
            except Exception as exc:
                issues.append(
                    ValidationIssue(
                        code="schema.parse_error",
                        level=ValidationLevel.SCHEMA,
                        severity=ValidationSeverity.ERROR,
                        message=str(exc),
                        location="#",
                        engine="jsonschema",
                    )
                )
        else:
            p = Path(data)
            if p.is_file():
                try:
                    schema_obj = json.loads(p.read_text(encoding="utf-8"))
                except Exception as exc:
                    issues.append(
                        ValidationIssue(
                            code="schema.parse_error",
                            level=ValidationLevel.SCHEMA,
                            severity=ValidationSeverity.ERROR,
                            message=str(exc),
                            location=str(p),
                            engine="jsonschema",
                        )
                    )
            else:
                issues.append(
                    ValidationIssue(
                        code="schema.parse_error",
                        level=ValidationLevel.SCHEMA,
                        severity=ValidationSeverity.ERROR,
                        message=f"FAIRSchema file not found or invalid JSON: {data}",
                        location=str(data),
                        engine="jsonschema",
                    )
                )
    else:
        schema_obj = data

    dimensions: dict[str, DimensionScore] = {}
    score: float | None = None
    grade: str | None = None
    profile_id: str | None = None

    if schema_obj is not None:
        effective_profile = profile if include_profile else None
        raw = evaluate_fair_schema(schema_obj, profile=effective_profile, strict=strict)

        for msg in raw.schema_errors:
            issues.append(
                ValidationIssue(
                    code="schema.invalid",
                    level=ValidationLevel.SCHEMA,
                    severity=ValidationSeverity.ERROR,
                    message=msg,
                    engine="jsonschema",
                )
            )
        for msg in raw.strict_keyword_errors:
            issues.append(
                ValidationIssue(
                    code="schema.strict_keyword",
                    level=ValidationLevel.SCHEMA,
                    severity=ValidationSeverity.ERROR,
                    message=msg,
                    engine="fairschema-dialect",
                )
            )
        for msg in raw.pointer_errors:
            issues.append(
                ValidationIssue(
                    code="schema.broken_pointer",
                    level=ValidationLevel.SCHEMA,
                    severity=ValidationSeverity.ERROR,
                    message=msg,
                    engine="fairschema-pointer",
                )
            )

        if raw.quality is not None:
            engines_run.append("profile-rule")
            q = raw.quality
            profile_id = q.profile_id
            score = q.overall_score
            grade = q.grade
            for dim_key, dim in q.dimensions.items():
                dimensions[dim_key] = DimensionScore(
                    dimension=dim.dimension,
                    label=dim.label,
                    score=dim.score,
                    status=dimension_status_from_score(dim.score),
                    passed_checks=dim.passed_checks,
                    total_checks=dim.total_checks,
                )
            for finding in q.findings:
                issues.append(
                    ValidationIssue(
                        code=finding.rule_id,
                        level=ValidationLevel.PROFILE,
                        severity=ValidationSeverity(finding.severity.value),
                        message=finding.message,
                        location=finding.location,
                        dimension=finding.dimension,
                        remediation=finding.remediation,
                        engine="profile-rule",
                    )
                )

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return ValidationReport.from_issues(
        spec="fairschema@1.0",
        profile=profile_id,
        issues=issues,
        dimensions=dimensions,
        strict=strict,
        include_profile=include_profile,
        score=score,
        grade=grade,
        max_issues=max_issues,
        min_severity=min_severity,
        duration_ms=elapsed_ms,
        metadata={"engines_run": engines_run, "strict": strict},
    )
