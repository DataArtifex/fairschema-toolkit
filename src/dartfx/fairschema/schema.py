"""Core operations for inspecting, validating, and annotating FAIR Data JSON Schemas."""

from __future__ import annotations

from typing import Any

from dartfx.fairschema.constants import (
    FAIR_PREFIX,
    FAIR_SCHEMA_DEV_DIALECT_URI,
    FAIR_SCHEMA_DIALECT_URI,
)
from dartfx.fairschema.models import (
    DatasetSchema,
    FAIRAnnotation,
    I18nString,
    I18nText,
    LinkDescriptionObject,
    SchemaNode,
)


def is_fair_schema(schema: dict[str, Any] | SchemaNode) -> bool:
    """Check whether a schema specifies the FAIR Data JSON Schema dialect URI or contains fair: annotations."""
    if isinstance(schema, SchemaNode):
        schema_dict = schema.to_dict()
    else:
        schema_dict = schema

    schema_uri = schema_dict.get("$schema", "")
    if schema_uri and (
        schema_uri == FAIR_SCHEMA_DIALECT_URI
        or schema_uri == FAIR_SCHEMA_DEV_DIALECT_URI
        or schema_uri.startswith(FAIR_SCHEMA_DIALECT_URI)
    ):
        return True

    return any(key.startswith(FAIR_PREFIX) for key in schema_dict)


def extract_fair_annotations(schema_obj: dict[str, Any] | SchemaNode) -> FAIRAnnotation:
    """Extract all fair: prefixed keywords from a property or root schema into a FAIRAnnotation instance."""
    if isinstance(schema_obj, SchemaNode):
        return schema_obj.fair_annotations

    fair_dict = {k: v for k, v in schema_obj.items() if k.startswith(FAIR_PREFIX)}
    return FAIRAnnotation.model_validate(fair_dict)


def annotate_property(
    schema_node: dict[str, Any] | SchemaNode,
    *,
    resource_type: str | None = None,
    label: I18nString | None = None,
    description: I18nText | None = None,
    concept: I18nString | None = None,
    concept_ref: str | None = None,
    measurement_unit: I18nString | None = None,
    measurement_unit_ref: str | None = None,
    measurement_technique: I18nString | None = None,
    measurement_technique_ref: str | None = None,
    quantity: I18nString | None = None,
    quantity_ref: str | None = None,
    measurement_scale: I18nString | None = None,
    measurement_scale_ref: str | None = None,
    unit_type: I18nString | None = None,
    unit_type_ref: str | None = None,
    universe: I18nString | None = None,
    universe_ref: str | None = None,
    variable_ref: str | None = None,
    instance_variable_ref: str | None = None,
    represented_variable_ref: str | None = None,
    conceptual_variable_ref: str | None = None,
    classification: I18nString | None = None,
    classification_ref: list[Any] | None = None,
    sentinel: bool | None = None,
    clamped: bool | None = None,
    byte_size: int | None = None,
    compress_format: str | None = None,
    **extra_annotations: Any,
) -> dict[str, Any]:
    """Return a new schema node dictionary enriched with specified fair: metadata annotations."""
    if isinstance(schema_node, SchemaNode):
        updated = schema_node.to_dict()
    else:
        updated = dict(schema_node)

    # Prefix any un-prefixed extra keyword args if needed
    normalized_extra: dict[str, Any] = {}
    for k, v in extra_annotations.items():
        prefix_key = k if k.startswith(FAIR_PREFIX) else f"{FAIR_PREFIX}{k}"
        normalized_extra[prefix_key] = v

    annotation = FAIRAnnotation(
        resource_type=resource_type,
        label=label,
        description=description,
        concept=concept,
        concept_ref=concept_ref,
        measurement_unit=measurement_unit,
        measurement_unit_ref=measurement_unit_ref,
        measurement_technique=measurement_technique,
        measurement_technique_ref=measurement_technique_ref,
        quantity=quantity,
        quantity_ref=quantity_ref,
        measurement_scale=measurement_scale,
        measurement_scale_ref=measurement_scale_ref,
        unit_type=unit_type,
        unit_type_ref=unit_type_ref,
        universe=universe,
        universe_ref=universe_ref,
        variable_ref=variable_ref,
        instance_variable_ref=instance_variable_ref,
        represented_variable_ref=represented_variable_ref,
        conceptual_variable_ref=conceptual_variable_ref,
        classification=classification,
        classification_ref=classification_ref,
        sentinel=sentinel,
        clamped=clamped,
        byte_size=byte_size,
        compress_format=compress_format,
        **normalized_extra,
    )
    updated.update(annotation.to_dict())
    return updated


def merge_i18n_strings(
    existing: I18nString | None,
    incoming: I18nString | None,
    strategy: str = "enrich",
    default_lang: str = "en",
) -> I18nString | None:
    """Merge two I18nString / I18nText values according to a merge strategy.

    Args:
        existing: Current string or language map.
        incoming: New string or language map from source.
        strategy: ``'enrich'``, ``'overwrite'``, or ``'strict'``.
        default_lang: Fallback language code when lifting a bare string into a map.

    Returns:
        Merged ``I18nString`` or ``None``.
    """
    if incoming is None:
        return existing
    if existing is None:
        return incoming

    if isinstance(existing, dict) and isinstance(incoming, dict):
        merged = dict(existing)
        for lang, text in incoming.items():
            if not text:
                continue
            if lang not in merged or not merged[lang] or strategy == "overwrite":
                merged[lang] = text
        return merged

    if isinstance(existing, dict) and isinstance(incoming, str):
        if not incoming:
            return existing
        merged = dict(existing)
        if default_lang not in merged or not merged[default_lang] or strategy == "overwrite":
            merged[default_lang] = incoming
        return merged

    if isinstance(existing, str) and isinstance(incoming, dict):
        if not incoming:
            return existing
        if not existing:
            return dict(incoming)
        # If incoming only has a single language equal to default_lang and strategy is enrich, keep existing
        if len(incoming) == 1 and default_lang in incoming:
            return incoming[default_lang] if strategy == "overwrite" else existing
        merged = {default_lang: existing}
        for lang, text in incoming.items():
            if not text:
                continue
            if lang not in merged or strategy == "overwrite":
                merged[lang] = text
        return merged

    # Both are strings
    if not existing:
        return incoming
    if not incoming:
        return existing
    return incoming if strategy == "overwrite" else existing


def _base_json_types(type_val: Any) -> set[str]:
    if type_val is None:
        return set()
    if isinstance(type_val, list):
        return {str(t) for t in type_val if t != "null"}
    return {str(type_val)} if type_val != "null" else set()


def _types_compatible(existing_type: Any, incoming_type: Any) -> bool:
    base_a = _base_json_types(existing_type)
    base_b = _base_json_types(incoming_type)
    if not base_a or not base_b:
        return True
    if base_a == base_b:
        return True
    # integer is compatible with number
    if base_a <= {"integer", "number"} and base_b <= {"integer", "number"}:
        return True
    return False


def _merge_unique_dicts(
    existing: list[Any] | None,
    incoming: list[Any] | None,
    key_fn: Any,
    strategy: str,
) -> list[Any] | None:
    if not incoming:
        return existing
    if not existing:
        return list(incoming)

    result = list(existing)
    index_by_key: dict[Any, int] = {}
    for idx, item in enumerate(result):
        k = key_fn(item)
        if k is not None:
            index_by_key[k] = idx

    for item in incoming:
        k = key_fn(item)
        if k is not None and k in index_by_key:
            if strategy == "overwrite":
                result[index_by_key[k]] = item
        elif item not in result:
            if k is not None:
                index_by_key[k] = len(result)
            result.append(item)

    return result


def _identifier_key(item: Any) -> str | None:
    if isinstance(item, dict):
        val = item.get("identifier") or item.get("id") or item.get("value")
        return str(val) if val is not None else None
    return str(item)


def _contributor_key(item: dict[str, Any]) -> tuple[str, str] | None:
    name = item.get("name")
    if name is None:
        return None
    return (str(name), str(item.get("role") or ""))


def _quality_key(item: dict[str, Any]) -> str | None:
    for key in ("profileId", "profile_id", "dimension", "type", "id"):
        if key in item and item[key] is not None:
            return f"{key}:{item[key]}"
    return None


def _link_key(link: LinkDescriptionObject) -> tuple[str, str]:
    rel_str = str(link.rel) if not isinstance(link.rel, dict) else str(sorted(link.rel.items()))
    return (link.href, rel_str)


_I18N_FIELDS: frozenset[str] = frozenset(
    {
        "fair_concept",
        "fair_label",
        "fair_description",
        "fair_version",
        "fair_provider",
        "fair_license",
        "fair_spatial_coverage",
        "fair_population",
        "fair_classification",
        "fair_measurement_unit",
        "fair_measurement_technique",
        "fair_quantity",
        "fair_measurement_scale",
        "fair_unit_type",
        "fair_universe",
    }
)


def merge_schema_nodes(
    target: SchemaNode,
    source: SchemaNode,
    strategy: str = "enrich",
    *,
    node_path: str = "root",
) -> tuple[SchemaNode, bool, list[str]]:
    """Merge a source ``SchemaNode`` into a target ``SchemaNode``.

    Args:
        target: Existing schema node to be enriched or updated.
        source: Incoming schema node containing newly extracted metadata.
        strategy: ``'enrich'`` (default), ``'overwrite'``, or ``'strict'``.
        node_path: Path label used in diagnostic messages.

    Returns:
        Tuple of ``(merged_node, was_modified, diagnostics)``.

    Raises:
        ValueError: In ``'strict'`` mode if incompatible JSON types are encountered.
    """
    norm_strategy = strategy.lower()
    if norm_strategy not in ("enrich", "overwrite", "strict"):
        raise ValueError(f"Unsupported merge strategy: '{strategy}'")

    diagnostics: list[str] = []
    modified = False

    if norm_strategy == "strict" and target.type is not None and source.type is not None:
        if not _types_compatible(target.type, source.type):
            msg = f"Type conflict at '{node_path}': existing={target.type!r}, incoming={source.type!r}"
            diagnostics.append(msg)
            raise ValueError(msg)

    merged = target.model_copy(deep=True)

    # 1. Merge nested $defs
    if source.defs:
        if merged.defs is None:
            merged.defs = {k: v.model_copy(deep=True) for k, v in source.defs.items()}
            modified = True
        else:
            for def_key, def_node in source.defs.items():
                if def_key not in merged.defs:
                    merged.defs[def_key] = def_node.model_copy(deep=True)
                    modified = True
                else:
                    merged_def, def_mod, def_diags = merge_schema_nodes(
                        merged.defs[def_key],
                        def_node,
                        strategy=norm_strategy,
                        node_path=f"{node_path}.$defs.{def_key}",
                    )
                    merged.defs[def_key] = merged_def
                    modified = modified or def_mod
                    diagnostics.extend(def_diags)

    # 2. Merge nested properties
    if source.properties:
        if merged.properties is None:
            merged.properties = {k: v.model_copy(deep=True) for k, v in source.properties.items()}
            modified = True
        else:
            for prop_key, prop_node in source.properties.items():
                if prop_key not in merged.properties:
                    merged.properties[prop_key] = prop_node.model_copy(deep=True)
                    modified = True
                else:
                    merged_prop, prop_mod, prop_diags = merge_schema_nodes(
                        merged.properties[prop_key],
                        prop_node,
                        strategy=norm_strategy,
                        node_path=f"{node_path}.properties.{prop_key}",
                    )
                    merged.properties[prop_key] = merged_prop
                    modified = modified or prop_mod
                    diagnostics.extend(prop_diags)

    # 3. Merge links
    if source.links:
        if merged.links is None:
            merged.links = [lk.model_copy(deep=True) for lk in source.links]
            modified = True
        else:
            existing_links = {_link_key(lk): idx for idx, lk in enumerate(merged.links)}
            for lk in source.links:
                k = _link_key(lk)
                if k in existing_links:
                    if norm_strategy == "overwrite":
                        merged.links[existing_links[k]] = lk.model_copy(deep=True)
                        modified = True
                else:
                    existing_links[k] = len(merged.links)
                    merged.links.append(lk.model_copy(deep=True))
                    modified = True

    # 4. Merge allOf (deduplicate $ref entries)
    if source.all_of:
        if merged.all_of is None:
            merged.all_of = [item.model_copy(deep=True) for item in source.all_of]
            modified = True
        else:
            existing_refs = {item.ref for item in merged.all_of if item.ref}
            for item in source.all_of:
                if item.ref and item.ref in existing_refs:
                    continue
                if item not in merged.all_of:
                    merged.all_of.append(item.model_copy(deep=True))
                    if item.ref:
                        existing_refs.add(item.ref)
                    modified = True

    # 5. Merge structured list fields
    list_mergers: list[tuple[str, Any]] = [
        ("fair_identifiers", _identifier_key),
        ("fair_contributors", _contributor_key),
        ("fair_quality", _quality_key),
        ("fair_classification_ref", lambda x: str(x)),
    ]
    for field_name, key_fn in list_mergers:
        src_list = getattr(source, field_name)
        if src_list:
            cur_list = getattr(merged, field_name)
            new_list = _merge_unique_dicts(cur_list, src_list, key_fn, norm_strategy)
            if new_list != cur_list:
                setattr(merged, field_name, new_list)
                modified = True

    if source.required:
        if merged.required is None:
            merged.required = list(source.required)
            modified = True
        else:
            seen_req = set(merged.required)
            for req in source.required:
                if req not in seen_req:
                    merged.required.append(req)
                    seen_req.add(req)
                    modified = True

    # 6. Merge I18nString / I18nText fields
    for field_name in _I18N_FIELDS:
        src_val = getattr(source, field_name)
        if src_val is not None:
            cur_val = getattr(merged, field_name)
            new_val = merge_i18n_strings(cur_val, src_val, strategy=norm_strategy)
            if new_val != cur_val:
                setattr(merged, field_name, new_val)
                modified = True

    # 7. Merge remaining scalar / simple fields
    handled_fields = (
        {"defs", "properties", "links", "all_of", "required", "fair_identifiers", "fair_contributors", "fair_quality"}
        | {"fair_classification_ref"}
        | _I18N_FIELDS
    )
    for field_name in type(source).model_fields:
        if field_name in handled_fields or field_name == "fair_schema":
            continue
        src_val = getattr(source, field_name)
        if src_val is None:
            continue
        cur_val = getattr(merged, field_name, None)
        if cur_val is None:
            setattr(merged, field_name, src_val)
            modified = True
        elif norm_strategy == "overwrite" and src_val != cur_val:
            setattr(merged, field_name, src_val)
            modified = True

    # 8. Merge extra attributes
    src_extra = source.__pydantic_extra__
    if src_extra:
        if merged.__pydantic_extra__ is None:
            merged.__pydantic_extra__ = {}
        for k, v in src_extra.items():
            if k not in merged.__pydantic_extra__ or norm_strategy == "overwrite":
                if merged.__pydantic_extra__.get(k) != v:
                    merged.__pydantic_extra__[k] = v
                    modified = True

    return merged, modified, diagnostics


def merge_schemas(
    target: DatasetSchema,
    source: DatasetSchema,
    strategy: str = "enrich",
) -> tuple[DatasetSchema, list[str]]:
    """Merge a source ``DatasetSchema`` into an existing target ``DatasetSchema``.

    Args:
        target: Target ``DatasetSchema`` to enrich or update.
        source: Source ``DatasetSchema`` extracted from external metadata.
        strategy: ``'enrich'``, ``'overwrite'``, or ``'strict'``.

    Returns:
        Tuple of ``(merged_dataset_schema, diagnostics)``.
    """
    merged_node, _, diagnostics = merge_schema_nodes(target, source, strategy=strategy, node_path="root")
    if not isinstance(merged_node, DatasetSchema):
        merged_dict = merged_node.to_dict()
        merged_dict.setdefault("$schema", target.fair_schema)
        return DatasetSchema.from_dict(merged_dict), diagnostics
    return merged_node, diagnostics
