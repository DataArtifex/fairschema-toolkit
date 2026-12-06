"""Shared DDI extraction and intermediate lifecycle document builder for FAIR schema exporters."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dartfx.fairschema.exporters.base import ExportOptions, ExportReport
from dartfx.fairschema.models import DatasetSchema, I18nString, SchemaNode
from dartfx.fairschema.seeders.base import make_urn, sanitize_identifier

if TYPE_CHECKING:
    from dartfx.ddi.ddicodebook.converters.models import (
        ConvertedCategory,
        ConvertedCategoryStatistic,
        ConvertedCode,
        ConvertedCodeList,
        ConvertedLifecycleDocument,
        ConvertedPhysicalInstance,
        ConvertedQuestionItem,
        ConvertedStatistic,
        ConvertedVariable,
        ConvertedVariableGroup,
    )

_DDI_URN_RE = re.compile(r"^urn:ddi:([^:]+):([^:]+):([^:]+)$")


@dataclass
class DdiExtractionBundle:
    """Intermediate DDI lifecycle document paired with raw FAIR schema metadata needed by exporters."""

    document: ConvertedLifecycleDocument
    report: ExportReport
    var_nodes: dict[str, SchemaNode] = field(default_factory=dict)
    var_codelist_nodes: dict[str, SchemaNode] = field(default_factory=dict)
    def_nodes: dict[str, SchemaNode] = field(default_factory=dict)
    version_date: str | None = None
    version_notes: str | None = None
    license_text: str | None = None
    license_uri: str | None = None
    other_contributors: list[dict[str, Any]] = field(default_factory=list)


def _import_ddi_converter_models() -> Any:
    """Import ``dartfx.ddi.ddicodebook.converters.models`` with a clear optional-dependency error."""
    try:
        from dartfx.ddi.ddicodebook.converters import models as ddi_models
    except ImportError as exc:
        raise ImportError(
            "DDI export requires 'dartfx-ddi'. Install with 'uv pip install dartfx-fairschema[ddi]'."
        ) from exc
    return ddi_models


def _parse_ddi_urn(raw: str | None) -> tuple[str, str, str] | None:
    """Extract ``(agency, identifier, version)`` from a ``urn:ddi:...`` string if present."""
    if not raw:
        return None
    match = _DDI_URN_RE.match(raw.strip())
    if not match:
        return None
    return match.group(1), match.group(2), match.group(3)


def _extract_version_details(schema: DatasetSchema) -> tuple[str | None, str | None, str | None]:
    """Return ``(identifier, date, notes)`` from ``schema.fair_version``."""
    raw_version = schema.fair_version
    if isinstance(raw_version, str) and raw_version.strip():
        return raw_version.strip(), None, None
    if isinstance(raw_version, dict):
        ver_id = raw_version.get("identifier")
        ver_date = raw_version.get("date")
        ver_notes = raw_version.get("notes")
        return (
            str(ver_id).strip() if ver_id else None,
            str(ver_date).strip() if ver_date else None,
            str(ver_notes).strip() if ver_notes else None,
        )
    return None, None, None


def _extract_i18n_pairs(
    primary: str | None,
    i18n_val: I18nString | None,
    default_lang: str,
) -> tuple[str | None, list[tuple[str, str]]]:
    """Convert optional string + ``I18nString`` into ``(primary_text, [(lang, text), ...])``."""
    pairs: list[tuple[str, str]] = []
    seen_langs: set[str] = set()

    if isinstance(i18n_val, dict):
        for lang, text in i18n_val.items():
            clean_text = str(text).strip() if text is not None else ""
            clean_lang = str(lang).strip() or default_lang
            if clean_text and clean_lang not in seen_langs:
                pairs.append((clean_lang, clean_text))
                seen_langs.add(clean_lang)
    elif isinstance(i18n_val, str) and i18n_val.strip():
        clean = i18n_val.strip()
        pairs.append((default_lang, clean))
        seen_langs.add(default_lang)

    resolved_primary = primary.strip() if isinstance(primary, str) and primary.strip() else None
    if resolved_primary is None and pairs:
        for lang, text in pairs:
            if lang.lower() == default_lang.lower():
                resolved_primary = text
                break
        if resolved_primary is None:
            resolved_primary = pairs[0][1]
    elif resolved_primary is not None and not pairs:
        pairs.append((default_lang, resolved_primary))

    # Ensure default_lang appears first when present so primary XML elements get default_lang
    for idx, (lang, _) in enumerate(pairs):
        if lang.lower() == default_lang.lower():
            if idx > 0:
                pairs.insert(0, pairs.pop(idx))
            break

    return resolved_primary, pairs


def _pick_first_str(val: I18nString | None, default_lang: str) -> str | None:
    """Extract a single string from an ``I18nString``."""
    text, _ = _extract_i18n_pairs(None, val, default_lang)
    return text


def _resolve_identity(
    schema: DatasetSchema,
    options: ExportOptions,
    default_lang: str,
) -> tuple[str, str, str, str]:
    """Resolve ``(agency, identifier, version, urn)`` from schema metadata and export options."""
    urn_parts = _parse_ddi_urn(schema.id)
    if urn_parts is None and schema.fair_identifiers:
        for item in schema.fair_identifiers:
            if isinstance(item, dict):
                urn_parts = _parse_ddi_urn(str(item.get("identifier", "")))
            elif isinstance(item, str):
                urn_parts = _parse_ddi_urn(item)
            if urn_parts is not None:
                break

    version_id, _, _ = _extract_version_details(schema)
    title_str, _ = _extract_i18n_pairs(schema.title, schema.fair_label, default_lang)

    agency = (options.agency or (urn_parts[0] if urn_parts else None) or "org.example").strip()
    identifier = (
        options.identifier or (urn_parts[1] if urn_parts else None) or sanitize_identifier(title_str or "dataset")
    ).strip()
    version = (options.version or version_id or (urn_parts[2] if urn_parts else None) or "1.0.0").strip()

    if urn_parts is not None and options.agency is None and options.identifier is None and options.version is None:
        urn = f"urn:ddi:{urn_parts[0]}:{urn_parts[1]}:{urn_parts[2]}"
    else:
        urn = make_urn(agency=agency, identifier=identifier, version=version, id_strategy=options.id_strategy)

    return agency, identifier, version, urn


def _def_key_from_ref(ref_str: str | None) -> str | None:
    """Extract the ``$defs`` key from an internal JSON Pointer like ``#/$defs/MyDef``."""
    if not ref_str or not ref_str.startswith("#/$defs/"):
        return None
    return ref_str.removeprefix("#/$defs/").split("/", 1)[0]


def _extract_ddi_urn_from_node(node: SchemaNode | None) -> str | None:
    """Return a ``ddi:urn`` entry from ``node.fair_identifiers`` if present."""
    if node is None or not node.fair_identifiers:
        return None
    for item in node.fair_identifiers:
        if isinstance(item, dict) and item.get("identifier"):
            ident = str(item["identifier"])
            if item.get("scheme") == "ddi:urn" or ident.startswith("urn:ddi:"):
                return ident
    return None


def _is_codelist_node(node: SchemaNode) -> bool:
    """Return True when ``node`` defines discrete coded values via ``oneOf`` (with ``const``) or ``enum``."""
    if node.one_of and any(branch.const is not None for branch in node.one_of):
        return True
    if node.enum:
        return True
    return False


def _is_question_node(def_key: str, node: SchemaNode) -> bool:
    """Return True when a ``$defs`` entry represents a DDI ``QuestionItem``."""
    if _is_codelist_node(node):
        return False
    if def_key.startswith("Q_"):
        return True
    if node.fair_measurement_technique is not None:
        return True
    if (
        (node.description is not None or node.fair_description is not None)
        and node.fair_conceptual_variable_ref is None
        and node.fair_represented_variable_ref is None
        and node.fair_concept_ref is None
    ):
        return True
    return False


def _parse_bool_flag(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        return raw.strip().lower() in {"true", "1", "yes", "y"}
    if isinstance(raw, (int, float)):
        return bool(raw)
    return False


def _load_sidecar_stats_and_freqs(
    schema: DatasetSchema,
    source_path: Path | None,
    options: ExportOptions,
    ddi_models: Any,
    warnings: list[str],
) -> tuple[dict[str, list[ConvertedStatistic]], dict[str, list[ConvertedCategoryStatistic]]]:
    """Read DDI statistics and frequency sidecars linked in ``schema.links`` via Polars."""
    stats_by_var: dict[str, list[ConvertedStatistic]] = {}
    freqs_by_var: dict[str, list[ConvertedCategoryStatistic]] = {}

    if not options.include_stats or not schema.links:
        return stats_by_var, freqs_by_var

    import polars as pl

    seen_stats: set[tuple[str, str, bool]] = set()
    seen_freqs: set[tuple[str, str, str, bool]] = set()

    for link in schema.links:
        rel = link.rel if isinstance(link.rel, str) else _pick_first_str(link.rel, options.default_language) or ""
        rel_lower = rel.lower()
        if rel_lower not in {"statistics", "summary-statistics", "frequencies"}:
            continue

        href_path = Path(link.href)
        if not href_path.is_absolute() and source_path is not None:
            candidate = (source_path.parent / href_path).resolve()
        else:
            candidate = href_path

        if not candidate.is_file():
            warnings.append(f"Linked {rel_lower} sidecar not found: '{link.href}'")
            continue

        suffix = candidate.suffix.lower()
        try:
            if suffix == ".parquet":
                df = pl.read_parquet(candidate)
            elif suffix == ".csv":
                df = pl.read_csv(candidate, infer_schema_length=1000)
            else:
                continue
        except Exception as exc:
            warnings.append(f"Failed reading {rel_lower} sidecar '{candidate.name}': {exc}")
            continue

        cols = set(df.columns)
        if rel_lower in {"statistics", "summary-statistics"} and {"variable", "stat_type", "value"}.issubset(cols):
            for row in df.iter_rows(named=True):
                var_name = str(row.get("variable") or "").strip()
                stat_type = str(row.get("stat_type") or "").strip()
                raw_val = row.get("value")
                if not var_name or not stat_type or raw_val is None:
                    continue
                try:
                    val = float(raw_val)
                except (TypeError, ValueError):
                    continue
                is_weighted = _parse_bool_flag(row.get("is_weighted", False))
                dedup_key = (var_name, stat_type, is_weighted)
                if dedup_key in seen_stats:
                    continue
                seen_stats.add(dedup_key)
                stats_by_var.setdefault(var_name, []).append(
                    ddi_models.ConvertedStatistic(type=stat_type, value=val, is_weighted=is_weighted)
                )
        elif rel_lower == "frequencies":
            if {"variable", "code_value", "value"}.issubset(cols):
                for row in df.iter_rows(named=True):
                    var_name = str(row.get("variable") or "").strip()
                    code_val = "" if row.get("code_value") is None else str(row.get("code_value"))
                    stat_type = str(row.get("stat_type") or "freq").strip() or "freq"
                    raw_val = row.get("value")
                    if not var_name or raw_val is None:
                        continue
                    try:
                        val = float(raw_val)
                    except (TypeError, ValueError):
                        continue
                    is_weighted = _parse_bool_flag(row.get("is_weighted", False))
                    weight_var = str(row["weight_var"]) if row.get("weight_var") else None
                    dedup_key = (var_name, code_val, stat_type, is_weighted)
                    if dedup_key in seen_freqs:
                        continue
                    seen_freqs.add(dedup_key)
                    freqs_by_var.setdefault(var_name, []).append(
                        ddi_models.ConvertedCategoryStatistic(
                            code_value=code_val,
                            type=stat_type,
                            value=val,
                            is_weighted=is_weighted,
                            weight_var=weight_var,
                        )
                    )
            elif {"field", "value", "count"}.issubset(cols):
                for row in df.iter_rows(named=True):
                    var_name = str(row.get("field") or "").strip()
                    code_val = "" if row.get("value") is None else str(row.get("value"))
                    raw_cnt = row.get("count")
                    if not var_name or raw_cnt is None:
                        continue
                    try:
                        val = float(raw_cnt)
                    except (TypeError, ValueError):
                        continue
                    dedup_key = (var_name, code_val, "freq", False)
                    if dedup_key in seen_freqs:
                        continue
                    seen_freqs.add(dedup_key)
                    freqs_by_var.setdefault(var_name, []).append(
                        ddi_models.ConvertedCategoryStatistic(
                            code_value=code_val,
                            type="freq",
                            value=val,
                            is_weighted=False,
                        )
                    )

    return stats_by_var, freqs_by_var


def _collect_variable_properties(schema: DatasetSchema) -> list[tuple[str, SchemaNode, str]]:
    """Collect ``(var_name, var_node, file_id)`` across flat datasets or nested ``data-product`` tables."""
    collected: list[tuple[str, SchemaNode, str]] = []
    props = schema.properties or {}

    if schema.fair_resource_type == "data-product":
        file_idx = 1
        for prop_name, prop_node in props.items():
            nested_props: dict[str, SchemaNode] | None = None
            if (
                prop_node.fair_resource_type == "dataset"
                or prop_node.properties
                or (prop_node.items and prop_node.items.properties)
            ):
                nested_props = prop_node.properties or (prop_node.items.properties if prop_node.items else None)
            if nested_props:
                fid = f"F{file_idx}"
                file_idx += 1
                for child_name, child_node in nested_props.items():
                    collected.append((child_name, child_node, fid))
            else:
                collected.append((prop_name, prop_node, "F1"))
        return collected

    if not props and schema.items and schema.items.properties:
        props = schema.items.properties

    for prop_name, prop_node in props.items():
        collected.append((prop_name, prop_node, "F1"))
    return collected


def _build_codelist_from_node(
    cl_id: str,
    node: SchemaNode,
    agency: str,
    version: str,
    default_lang: str,
    ddi_models: Any,
    used_cat_ids: set[str],
    cat_offset_start: int,
) -> tuple[ConvertedCodeList, list[ConvertedCategory], int]:
    """Convert a CodeList ``SchemaNode`` (``oneOf`` or ``enum``) into DDI CodeList + Categories."""
    cl_urn = _extract_ddi_urn_from_node(node) or f"urn:ddi:{agency}:{cl_id}:{version}"
    cl_label, cl_labels = _extract_i18n_pairs(node.title, node.fair_label, default_lang)
    cl_label = cl_label or cl_id

    codes: list[ConvertedCode] = []
    categories: list[ConvertedCategory] = []
    cat_counter = cat_offset_start

    entries: list[tuple[str, str | None, list[tuple[str, str]], bool]] = []
    if node.one_of:
        for branch in node.one_of:
            if branch.const is None:
                continue
            code_val = str(branch.const)
            c_label, c_labels = _extract_i18n_pairs(branch.title, branch.fair_label, default_lang)
            entries.append((code_val, c_label or code_val, c_labels, bool(branch.fair_sentinel)))
    elif node.enum:
        for raw_val in node.enum:
            code_val = str(raw_val)
            entries.append((code_val, code_val, [(default_lang, code_val)], False))

    for code_idx, (code_val, code_label, code_labels, is_missing) in enumerate(entries, start=1):
        cat_counter += 1
        cat_id = f"CAT_{sanitize_identifier(cl_id)}_{code_idx}"
        while cat_id in used_cat_ids:
            cat_counter += 1
            cat_id = f"CAT_{sanitize_identifier(cl_id)}_{cat_counter}"
        used_cat_ids.add(cat_id)
        cat_urn = f"urn:ddi:{agency}:{cat_id}:{version}"

        categories.append(
            ddi_models.ConvertedCategory(
                id=cat_id,
                agency=agency,
                version=version,
                urn=cat_urn,
                label=code_label or code_val,
                is_missing=is_missing,
                labels=code_labels,
            )
        )
        codes.append(
            ddi_models.ConvertedCode(
                id=f"CODE_{sanitize_identifier(cl_id)}_{code_idx}",
                value=code_val,
                category_id=cat_id,
                category_urn=cat_urn,
                label=code_label or code_val,
                is_missing=is_missing,
                labels=code_labels,
            )
        )

    codelist = ddi_models.ConvertedCodeList(
        id=cl_id,
        agency=agency,
        version=version,
        urn=cl_urn,
        name=cl_id,
        label=cl_label,
        codes=codes,
        labels=cl_labels,
        names=[(default_lang, cl_id)],
    )
    return codelist, categories, cat_counter


def _infer_numeric_type(prop_node: SchemaNode, cl_node: SchemaNode | None) -> tuple[str, str | None]:
    """Infer DDI ``(representation_type, numeric_type)`` from JSON Schema ``type`` and ``format``."""
    raw_type = prop_node.type
    if isinstance(raw_type, list):
        non_null = [t for t in raw_type if t != "null"]
        base_type = non_null[0] if non_null else "string"
    else:
        base_type = raw_type

    if cl_node is not None or _is_codelist_node(prop_node):
        num_t = "integer" if base_type == "integer" else None
        return "code", num_t

    if base_type == "integer":
        return "numeric", "integer"
    if base_type == "number":
        return "numeric", "decimal"
    if base_type == "string" and prop_node.format in {"date", "date-time", "time"}:
        return "datetime", None
    return "text", None


def schema_to_lifecycle_document(
    schema: DatasetSchema,
    options: ExportOptions,
    *,
    source_path: Path | None = None,
) -> DdiExtractionBundle:
    """Convert a FAIR ``DatasetSchema`` into a DDI ``ConvertedLifecycleDocument`` and extraction bundle."""
    ddi_models = _import_ddi_converter_models()
    default_lang = options.default_language or "en"

    agency, doc_id, version, doc_urn = _resolve_identity(schema, options, default_lang)
    _, version_date, version_notes = _extract_version_details(schema)

    warnings: list[str] = []
    diagnostics: list[str] = []
    def_nodes = dict(schema.defs or {})

    # 1. Pre-classify $defs into CodeLists and QuestionItems
    codelist_defs: dict[str, SchemaNode] = {}
    question_defs: dict[str, SchemaNode] = {}
    for def_key, def_node in def_nodes.items():
        if _is_codelist_node(def_node):
            codelist_defs[def_key] = def_node
        elif _is_question_node(def_key, def_node):
            question_defs[def_key] = def_node

    codelists: list[ConvertedCodeList] = []
    categories: list[ConvertedCategory] = []
    codelist_by_key: dict[str, ConvertedCodeList] = {}
    codelist_node_by_id: dict[str, SchemaNode] = {}
    used_cat_ids: set[str] = set()
    cat_counter = 0

    for def_key, def_node in codelist_defs.items():
        cl_id = sanitize_identifier(def_key, fallback="CL")
        cl_obj, cl_cats, cat_counter = _build_codelist_from_node(
            cl_id=cl_id,
            node=def_node,
            agency=agency,
            version=version,
            default_lang=default_lang,
            ddi_models=ddi_models,
            used_cat_ids=used_cat_ids,
            cat_offset_start=cat_counter,
        )
        codelists.append(cl_obj)
        categories.extend(cl_cats)
        codelist_by_key[def_key] = cl_obj
        codelist_node_by_id[cl_obj.id] = def_node

    questions: list[ConvertedQuestionItem] = []
    question_by_key: dict[str, ConvertedQuestionItem] = {}
    for def_key, def_node in question_defs.items():
        q_id = sanitize_identifier(def_key, fallback="Q")
        q_urn = _extract_ddi_urn_from_node(def_node) or f"urn:ddi:{agency}:{q_id}:{version}"
        q_name, q_names = _extract_i18n_pairs(def_node.title, def_node.fair_label, default_lang)
        q_text, q_texts = _extract_i18n_pairs(def_node.description, def_node.fair_description, default_lang)
        q_instr, q_instrs = _extract_i18n_pairs(None, def_node.fair_measurement_technique, default_lang)
        q_obj = ddi_models.ConvertedQuestionItem(
            id=q_id,
            agency=agency,
            version=version,
            urn=q_urn,
            question_name=q_name or q_id,
            question_text=q_text or q_name or q_id,
            interviewer_instruction=q_instr,
            question_names=q_names,
            question_texts=q_texts,
            interviewer_instructions=q_instrs,
        )
        if q_obj is not None:
            questions.append(q_obj)
            question_by_key[def_key] = q_obj

    # 2. Load sidecar statistics & frequencies if available
    stats_by_var, freqs_by_var = _load_sidecar_stats_and_freqs(schema, source_path, options, ddi_models, warnings)

    # 3. Map Variables
    var_entries = _collect_variable_properties(schema)
    variables: list[ConvertedVariable] = []
    var_nodes: dict[str, SchemaNode] = {}
    var_codelist_nodes: dict[str, SchemaNode] = {}
    group_members: dict[str, list[str]] = {}
    group_labels_by_key: dict[str, list[tuple[str, str]]] = {}
    stats_hydrated = 0
    freqs_hydrated = 0

    for idx, (var_name, prop_node, file_id) in enumerate(var_entries, start=1):
        var_id = f"V{idx}"
        var_urn = _extract_ddi_urn_from_node(prop_node) or (
            f"urn:ddi:{agency}:{sanitize_identifier(var_id)}_{sanitize_identifier(var_name)}:{version}"
        )

        # Collect referenced $defs keys
        ref_keys: list[str] = []
        direct_key = _def_key_from_ref(prop_node.ref)
        if direct_key:
            ref_keys.append(direct_key)
        if prop_node.all_of:
            for sub in prop_node.all_of:
                sub_key = _def_key_from_ref(sub.ref)
                if sub_key:
                    ref_keys.append(sub_key)

        cl_obj: ConvertedCodeList | None = None
        cl_node: SchemaNode | None = None
        q_obj: ConvertedQuestionItem | None = None

        for rkey in ref_keys:
            if cl_obj is None and rkey in codelist_by_key:
                cl_obj = codelist_by_key[rkey]
                cl_node = codelist_defs[rkey]
            elif q_obj is None and rkey in question_by_key:
                q_obj = question_by_key[rkey]

        # Inline CodeList fallback when variable defines oneOf/enum directly
        if cl_obj is None and _is_codelist_node(prop_node):
            inline_cl_id = f"CL_{sanitize_identifier(var_name)}"
            cl_obj, inline_cats, cat_counter = _build_codelist_from_node(
                cl_id=inline_cl_id,
                node=prop_node,
                agency=agency,
                version=version,
                default_lang=default_lang,
                ddi_models=ddi_models,
                used_cat_ids=used_cat_ids,
                cat_offset_start=cat_counter,
            )
            codelists.append(cl_obj)
            categories.extend(inline_cats)
            cl_node = prop_node

        rep_type, num_type = _infer_numeric_type(prop_node, cl_node)
        date_fmt: str | None = None
        if rep_type == "datetime":
            date_fmt = "YYYY-MM-DDThh:mm:ss" if prop_node.format == "date-time" else "YYYY-MM-DD"

        var_label, var_labels = _extract_i18n_pairs(prop_node.title, prop_node.fair_label, default_lang)
        var_desc, var_descriptions = _extract_i18n_pairs(
            prop_node.description, prop_node.fair_description, default_lang
        )
        var_concept, var_concepts = _extract_i18n_pairs(None, prop_node.fair_concept, default_lang)
        var_universe, var_universes = _extract_i18n_pairs(None, prop_node.fair_universe, default_lang)

        v_stats = stats_by_var.get(var_name, [])
        v_freqs = freqs_by_var.get(var_name, [])
        stats_hydrated += len(v_stats)
        freqs_hydrated += len(v_freqs)

        var_obj = ddi_models.ConvertedVariable(
            id=var_id,
            agency=agency,
            version=version,
            urn=var_urn,
            name=var_name,
            label=var_label or var_name,
            description=var_desc,
            representation_type=rep_type,
            codelist_id=cl_obj.id if cl_obj else None,
            codelist_urn=cl_obj.urn if cl_obj else None,
            numeric_type=num_type,
            min_value=float(prop_node.minimum) if prop_node.minimum is not None else None,
            max_value=float(prop_node.maximum) if prop_node.maximum is not None else None,
            max_length=prop_node.max_length,
            date_format=date_fmt,
            question_id=q_obj.id if q_obj else None,
            question_urn=q_obj.urn if q_obj else None,
            universe=var_universe,
            concept=var_concept,
            statistics=v_stats,
            category_statistics=v_freqs,
            file_id=file_id,
            labels=var_labels,
            descriptions=var_descriptions,
            concepts=var_concepts,
            universes=var_universes,
        )
        variables.append(var_obj)
        var_nodes[var_id] = prop_node
        if cl_node is not None:
            var_codelist_nodes[var_id] = cl_node

        # Track VariableGroups from fair:classification
        if prop_node.fair_classification is not None:
            cls_primary, cls_pairs = _extract_i18n_pairs(None, prop_node.fair_classification, default_lang)
            if cls_primary:
                for grp_label in [part.strip() for part in cls_primary.split(";") if part.strip()]:
                    group_members.setdefault(grp_label, []).append(var_id)
                    if grp_label not in group_labels_by_key:
                        if cls_pairs and ";" not in cls_primary:
                            group_labels_by_key[grp_label] = cls_pairs
                        else:
                            group_labels_by_key[grp_label] = [(default_lang, grp_label)]

    # 4. Build VariableGroups
    variable_groups: list[ConvertedVariableGroup] = []
    for vg_idx, (grp_label, member_ids) in enumerate(group_members.items(), start=1):
        vg_id = f"VG{vg_idx}"
        vg_urn = f"urn:ddi:{agency}:{vg_id}:{version}"
        variable_groups.append(
            ddi_models.ConvertedVariableGroup(
                id=vg_id,
                agency=agency,
                version=version,
                urn=vg_urn,
                name=sanitize_identifier(grp_label, fallback=vg_id),
                label=grp_label,
                group_type="subject",
                variable_ids=member_ids,
                labels=group_labels_by_key.get(grp_label, [(default_lang, grp_label)]),
            )
        )

    # 5. Build PhysicalInstances from links
    physical_instances: list[ConvertedPhysicalInstance] = []
    if schema.links:
        file_counter = 0
        for link in schema.links:
            rel = link.rel if isinstance(link.rel, str) else _pick_first_str(link.rel, default_lang) or ""
            if rel.lower() not in {"datafile", "enclosure", "alternate"}:
                continue
            file_counter += 1
            fid = f"F{file_counter}"
            pi_id = f"PI_{fid}"
            pi_urn = f"urn:ddi:{agency}:{pi_id}:{version}"
            link_title = _pick_first_str(link.title, default_lang) or Path(link.href).name or fid
            link_desc = _pick_first_str(link.description, default_lang)
            fp_val = link.fair_checksum.value if link.fair_checksum else None
            fp_alg = link.fair_checksum.algorithm if link.fair_checksum else None
            physical_instances.append(
                ddi_models.ConvertedPhysicalInstance(
                    id=pi_id,
                    agency=agency,
                    version=version,
                    urn=pi_urn,
                    file_id=fid,
                    file_name=link_title,
                    file_uri=link.href,
                    file_description=link_desc,
                    var_count=len(variables),
                    fingerprint=fp_val,
                    fingerprint_type=fp_alg,
                )
            )

    if not physical_instances:
        physical_instances.append(
            ddi_models.ConvertedPhysicalInstance(
                id="PI_F1",
                agency=agency,
                version=version,
                urn=f"urn:ddi:{agency}:PI_F1:{version}",
                file_id="F1",
                file_name=f"{sanitize_identifier(doc_id)}.csv",
                var_count=len(variables),
            )
        )

    # 6. Build StudyUnit metadata
    su_title, su_titles = _extract_i18n_pairs(schema.title, schema.fair_label, default_lang)
    su_abstract, su_abstracts = _extract_i18n_pairs(schema.description, schema.fair_description, default_lang)
    creators: list[str] = []
    publishers: list[str] = []
    distributors: list[str] = []
    other_contributors: list[dict[str, Any]] = []

    for contrib in schema.fair_contributors or []:
        c_name = _pick_first_str(contrib.get("name"), default_lang)
        if not c_name:
            continue
        role_raw = (_pick_first_str(contrib.get("role"), default_lang) or "").strip().lower()
        if role_raw in {"creator", "author", "principalinvestigator", "principal investigator", "data collector"}:
            creators.append(c_name)
        elif role_raw in {"publisher", "provider", "producer", "hostinginstitution"}:
            publishers.append(c_name)
        elif role_raw in {"distributor"}:
            distributors.append(c_name)
        else:
            other_contributors.append(contrib)

    provider_str = _pick_first_str(schema.fair_provider, default_lang)
    if provider_str and provider_str not in publishers:
        publishers.append(provider_str)

    temporal_cov: tuple[str, str] | None = None
    if schema.fair_temporal_coverage is not None:
        start_s = schema.fair_temporal_coverage.start or ""
        end_s = schema.fair_temporal_coverage.end or ""
        if start_s or end_s:
            temporal_cov = (start_s, end_s)

    spatial_list: list[str] = []
    spatial_str = _pick_first_str(schema.fair_spatial_coverage, default_lang)
    if spatial_str:
        spatial_list = [part.strip() for part in spatial_str.split(",") if part.strip()]
    elif schema.fair_spatial_coverage_ref:
        spatial_list = [schema.fair_spatial_coverage_ref]

    analysis_unit = _pick_first_str(schema.fair_unit_type, default_lang)
    study_universe = _pick_first_str(schema.fair_universe, default_lang) or _pick_first_str(
        schema.fair_population, default_lang
    )
    collection_mode = _pick_first_str(schema.fair_measurement_technique, default_lang)
    license_text = _pick_first_str(schema.fair_license, default_lang)
    license_uri = schema.fair_license_ref

    su_obj = ddi_models.ConvertedStudyUnit(
        id=doc_id,
        agency=agency,
        version=version,
        urn=doc_urn,
        title=su_title or doc_id,
        abstract=su_abstract,
        creators=creators,
        publishers=publishers,
        distributors=distributors,
        temporal_coverage=temporal_cov,
        spatial_coverage=spatial_list,
        analysis_unit=analysis_unit,
        universe=study_universe,
        collection_mode=collection_mode,
        titles=su_titles,
        abstracts=su_abstracts,
    )

    def _scheme_ids(prefix: str) -> tuple[str, str]:
        sid = f"{prefix}_{sanitize_identifier(doc_id)}"
        return sid, f"urn:ddi:{agency}:{sid}:{version}"

    lp_id, lp_urn = _scheme_ids("lp")
    cs_id, cs_urn = _scheme_ids("cs")
    cls_id, cls_urn = _scheme_ids("cls")
    vs_id, vs_urn = _scheme_ids("vs")
    dc_id, dc_urn = _scheme_ids("dc")
    qs_id, qs_urn = _scheme_ids("qs")
    cc_id, cc_urn = _scheme_ids("cc")
    us_id, us_urn = _scheme_ids("us")

    document = ddi_models.ConvertedLifecycleDocument(
        id=doc_id,
        agency=agency,
        version=version,
        urn=doc_urn,
        study_unit=su_obj,
        language=default_lang,
        questions=questions,
        categories=categories,
        codelists=codelists,
        variables=variables,
        variable_groups=variable_groups,
        physical_instances=physical_instances,
        logical_product_id=lp_id,
        logical_product_urn=lp_urn,
        category_scheme_id=cs_id,
        category_scheme_urn=cs_urn,
        codelist_scheme_id=cls_id,
        codelist_scheme_urn=cls_urn,
        variable_scheme_id=vs_id,
        variable_scheme_urn=vs_urn,
        data_collection_id=dc_id,
        data_collection_urn=dc_urn,
        question_scheme_id=qs_id,
        question_scheme_urn=qs_urn,
        conceptual_component_id=cc_id,
        conceptual_component_urn=cc_urn,
        universe_scheme_id=us_id,
        universe_scheme_urn=us_urn,
    )

    report = ExportReport(
        flavor=options.flavor.value,
        source_path=str(source_path) if source_path else None,
        agency=agency,
        version=version,
        identifier=doc_id,
        urn=doc_urn,
        total_variables=len(variables),
        codelist_count=len(codelists),
        category_count=len(categories),
        question_count=len(questions),
        variable_group_count=len(variable_groups),
        physical_instance_count=len(physical_instances),
        statistics_hydrated=stats_hydrated,
        frequencies_hydrated=freqs_hydrated,
        warnings=warnings,
        diagnostics=diagnostics,
    )

    return DdiExtractionBundle(
        document=document,
        report=report,
        var_nodes=var_nodes,
        var_codelist_nodes=var_codelist_nodes,
        def_nodes=def_nodes,
        version_date=version_date,
        version_notes=version_notes,
        license_text=license_text,
        license_uri=license_uri,
        other_contributors=other_contributors,
    )
