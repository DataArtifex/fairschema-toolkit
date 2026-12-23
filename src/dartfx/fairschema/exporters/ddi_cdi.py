"""Outbound DDI-CDI 1.0 (RDF / Turtle / JSON-LD) exporter powered by ``dartfx-ddi``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dartfx.fairschema.exporters.base import BaseExporter, ExportFlavor, ExportOptions, ExportReport
from dartfx.fairschema.exporters.ddi_codebook import DdiCodebookExporter
from dartfx.fairschema.exporters.ddi_common import _def_key_from_ref, _pick_first_str
from dartfx.fairschema.models import DatasetSchema, SchemaNode
from dartfx.fairschema.seeders.base import sanitize_identifier


def _import_ddicdi_modules() -> tuple[Any, Any, Any, Any]:
    """Import DDI-CDI model, assistants, utils, and RDFLib helpers."""
    try:
        from rdflib import URIRef

        from dartfx.ddi.ddicdi import model_1_1_0 as cdi_model
        from dartfx.ddi.ddicdi import utils as cdi_utils
        from dartfx.ddi.ddicdi.assistants import CdiClassAssistant
        from dartfx.ddi.ddicodebook import utils as cb_utils
    except ImportError as exc:
        raise ImportError(
            "DDI-CDI export requires 'dartfx-ddi' and 'rdflib'. Install with 'uv pip install dartfx-fairschema[ddi]'."
        ) from exc
    return cdi_model, cdi_utils, CdiClassAssistant, (cb_utils, URIRef)


def _is_external_uri(value: str | None) -> bool:
    """Return True when ``value`` is a non-fragment external URI/URN suitable for ``owl:sameAs``."""
    if not value:
        return False
    cleaned = value.strip()
    return not cleaned.startswith("#") and ("://" in cleaned or cleaned.startswith("urn:"))


def _resolve_node_and_unit_chain(
    schema: DatasetSchema,
    prop_node: SchemaNode,
    default_lang: str,
) -> tuple[str | None, str | None]:
    """Resolve ``(measurement_unit, concept_ref)`` across direct properties and ``$defs`` refs."""
    unit_val = _pick_first_str(prop_node.fair_measurement_unit, default_lang)
    concept_ref = prop_node.fair_concept_ref
    defs = schema.defs or {}

    candidate_refs: list[str] = []
    if prop_node.ref:
        candidate_refs.append(prop_node.ref)
    if prop_node.all_of:
        candidate_refs.extend(sub.ref for sub in prop_node.all_of if sub.ref)
    if prop_node.fair_represented_variable_ref:
        candidate_refs.append(prop_node.fair_represented_variable_ref)
    if prop_node.fair_conceptual_variable_ref:
        candidate_refs.append(prop_node.fair_conceptual_variable_ref)

    for ref_str in candidate_refs:
        dkey = _def_key_from_ref(ref_str)
        if not dkey or dkey not in defs:
            continue
        dnode = defs[dkey]
        if unit_val is None and dnode.fair_measurement_unit is not None:
            unit_val = _pick_first_str(dnode.fair_measurement_unit, default_lang)
        if concept_ref is None and dnode.fair_concept_ref is not None:
            concept_ref = dnode.fair_concept_ref
        if dnode.fair_conceptual_variable_ref:
            ckey = _def_key_from_ref(dnode.fair_conceptual_variable_ref)
            if ckey and ckey in defs:
                cnode = defs[ckey]
                if concept_ref is None and cnode.fair_concept_ref is not None:
                    concept_ref = cnode.fair_concept_ref
                if unit_val is None and cnode.fair_measurement_unit is not None:
                    unit_val = _pick_first_str(cnode.fair_measurement_unit, default_lang)

    return unit_val, concept_ref


def _find_instance_variable_by_name(resources: dict[str, Any], cdi_model: Any) -> dict[str, Any]:
    """Index generated ``InstanceVariable`` model objects by their variable name."""
    by_name: dict[str, Any] = {}
    for res in resources.values():
        if not isinstance(res, cdi_model.InstanceVariable):
            continue
        names = getattr(res, "name", None) or []
        if names and getattr(names[0], "name", None):
            by_name[str(names[0].name)] = res
    return by_name


def _collect_leaf_properties(schema: DatasetSchema) -> dict[str, SchemaNode]:
    """Collect variable property nodes across flat datasets or nested ``data-product`` schemas."""
    props = schema.properties or {}
    if schema.fair_resource_type == "data-product":
        leaf: dict[str, SchemaNode] = {}
        for prop_name, prop_node in props.items():
            nested = prop_node.properties or (prop_node.items.properties if prop_node.items else None)
            if nested and (
                prop_node.fair_resource_type == "dataset" or prop_node.properties or prop_node.items is not None
            ):
                leaf.update(nested)
            else:
                leaf[prop_name] = prop_node
        return leaf
    if not props and schema.items and schema.items.properties:
        return schema.items.properties
    return props


class DdiCdiExporter(BaseExporter):
    """Export a FAIR ``DatasetSchema`` to DDI-CDI 1.0 resources and RDF serializations."""

    flavor = ExportFlavor.DDI_CDI

    def __init__(self, options: ExportOptions | None = None) -> None:
        super().__init__(options)

    def to_cdi_resources(
        self,
        schema: DatasetSchema,
        *,
        source_path: Path | None = None,
    ) -> tuple[dict[str, Any], ExportReport]:
        """Build DDI-CDI 1.0 resource assistants enriched with Variable Cascade and scope bounds."""
        cdi_model, _cdi_utils, cdi_cls_assistant, (cb_utils, uri_ref_cls) = _import_ddicdi_modules()
        default_lang = self.options.default_language or "en"

        codebook, report = DdiCodebookExporter(self.options).to_codebook(schema, source_path=source_path)
        base_prefix = sanitize_identifier(report.identifier or codebook.id or "dataset")
        resources: dict[str, Any] = cb_utils.codebook_to_cdif(
            codebook,
            base_uri=base_prefix,
            use_skos=self.options.use_skos,
        )

        # Enrich DataSet name and schema.$id identifier when present
        ds_title = _pick_first_str(schema.fair_label, default_lang) or schema.title
        for res in resources.values():
            if isinstance(res, cdi_model.DataSet):
                if ds_title:
                    cdi_cls_assistant.set_simple_name(res, ds_title)
                if _is_external_uri(schema.id):
                    cdi_cls_assistant.add_nonddi_identifier(res, str(schema.id), id_type="fair-schema-id")

        inst_vars_by_name = _find_instance_variable_by_name(resources, cdi_model)
        defs = schema.defs or {}

        # Caches to deduplicate shared Population / Universe / UnitType / Cascade nodes
        unit_cache: dict[tuple[str, str], Any] = {}
        rep_var_cache: dict[str, Any] = {}
        conc_var_cache: dict[str, Any] = {}
        rel_counter = 0

        def _get_or_create_unit_entity(
            target_cls: Any,
            kind_tag: str,
            label: str | None,
            ref_uri: str | None,
        ) -> Any | None:
            if not label and not ref_uri:
                return None
            cache_key = (kind_tag, ref_uri or label or "")
            if cache_key in unit_cache:
                return unit_cache[cache_key]
            suffix = f"{kind_tag}_{sanitize_identifier(label or ref_uri or 'unit')}"
            unit_res = cdi_cls_assistant.factory(
                target_cls,
                id_prefix=base_prefix,
                id_suffix=suffix,
                non_ddi_id=label or ref_uri,
                non_ddi_id_type="fair-schema",
            )
            if label:
                cdi_cls_assistant.set_simple_name(unit_res, label)
                cdi_cls_assistant.set_simple_display_label(unit_res, label, language=default_lang)
            if _is_external_uri(ref_uri):
                unit_res.sameAs = uri_ref_cls(str(ref_uri))
            unit_uri = cdi_cls_assistant.get_uri(unit_res)
            if unit_uri:
                resources[str(unit_uri)] = unit_res
            unit_cache[cache_key] = unit_res
            return unit_res

        root_pop_label = _pick_first_str(schema.fair_population, default_lang)
        root_univ_label = _pick_first_str(schema.fair_universe, default_lang)
        root_unit_label = _pick_first_str(schema.fair_unit_type, default_lang)

        for var_name, prop_node in _collect_leaf_properties(schema).items():
            inst_res = inst_vars_by_name.get(var_name)
            if inst_res is None:
                continue
            inst_uri = cdi_cls_assistant.get_uri(inst_res)

            # 1. Direct InstanceVariable enrichment (UnitType / Universe / Population -> measures)
            prop_pop = _pick_first_str(prop_node.fair_population, default_lang)
            prop_univ = _pick_first_str(prop_node.fair_universe, default_lang)
            prop_unit_type = _pick_first_str(prop_node.fair_unit_type, default_lang)

            measure_entity: Any | None = None
            if prop_pop or prop_node.fair_population_ref:
                measure_entity = _get_or_create_unit_entity(
                    cdi_model.Population,
                    "pop",
                    prop_pop,
                    prop_node.fair_population_ref,
                )
            elif prop_univ or prop_node.fair_universe_ref:
                measure_entity = _get_or_create_unit_entity(
                    cdi_model.Universe,
                    "univ",
                    prop_univ,
                    prop_node.fair_universe_ref,
                )
            elif prop_unit_type or prop_node.fair_unit_type_ref:
                measure_entity = _get_or_create_unit_entity(
                    cdi_model.UnitType,
                    "ut",
                    prop_unit_type,
                    prop_node.fair_unit_type_ref,
                )
            elif root_pop_label or schema.fair_population_ref:
                measure_entity = _get_or_create_unit_entity(
                    cdi_model.Population,
                    "pop",
                    root_pop_label,
                    schema.fair_population_ref,
                )
            elif root_univ_label or schema.fair_universe_ref:
                measure_entity = _get_or_create_unit_entity(
                    cdi_model.Universe,
                    "univ",
                    root_univ_label,
                    schema.fair_universe_ref,
                )
            elif root_unit_label or schema.fair_unit_type_ref:
                measure_entity = _get_or_create_unit_entity(
                    cdi_model.UnitType,
                    "ut",
                    root_unit_label,
                    schema.fair_unit_type_ref,
                )

            measure_uri = cdi_cls_assistant.get_uri(measure_entity) if measure_entity is not None else None
            if measure_uri:
                inst_res.measures = uri_ref_cls(str(measure_uri))

            unit_str, concept_ref = _resolve_node_and_unit_chain(schema, prop_node, default_lang)
            if unit_str:
                inst_res.simpleUnitOfMeasure = unit_str
            if _is_external_uri(concept_ref):
                inst_res.uses_Concept = [uri_ref_cls(str(concept_ref))]
            if _is_external_uri(prop_node.fair_instance_variable_ref):
                inst_res.sameAs = uri_ref_cls(str(prop_node.fair_instance_variable_ref))

            # 2. Explicit Variable Cascade (RepresentedVariable -> ConceptualVariable via VariableRelationship)
            rep_ref = prop_node.fair_represented_variable_ref
            conc_ref = prop_node.fair_conceptual_variable_ref
            rep_res: Any | None = None
            conc_res: Any | None = None

            if rep_ref:
                if rep_ref in rep_var_cache:
                    rep_res = rep_var_cache[rep_ref]
                else:
                    rep_key = _def_key_from_ref(rep_ref)
                    rep_node = defs.get(rep_key) if rep_key else None
                    rep_label = (
                        (_pick_first_str(rep_node.fair_label, default_lang) or rep_node.title)
                        if rep_node is not None
                        else None
                    ) or (rep_key or f"{var_name}_represented")
                    rep_res = cdi_cls_assistant.factory(
                        cdi_model.RepresentedVariable,
                        id_prefix=base_prefix,
                        id_suffix=sanitize_identifier(rep_key or var_name),
                        non_ddi_id=rep_ref,
                        non_ddi_id_type="fair-represented-ref",
                    )
                    cdi_cls_assistant.set_simple_name(rep_res, rep_label)
                    cdi_cls_assistant.set_simple_display_label(rep_res, rep_label, language=default_lang)

                    if rep_node is not None:
                        rep_unit = _pick_first_str(rep_node.fair_measurement_unit, default_lang)
                        if rep_unit:
                            rep_res.simpleUnitOfMeasure = rep_unit
                        rep_univ = _pick_first_str(rep_node.fair_universe, default_lang)
                        rep_univ_entity = _get_or_create_unit_entity(
                            cdi_model.Universe,
                            "univ",
                            rep_univ,
                            rep_node.fair_universe_ref,
                        )
                        rep_univ_uri = (
                            cdi_cls_assistant.get_uri(rep_univ_entity) if rep_univ_entity is not None else None
                        )
                        if rep_univ_uri:
                            rep_res.measures = uri_ref_cls(str(rep_univ_uri))
                        if _is_external_uri(rep_node.fair_concept_ref):
                            rep_res.uses_Concept = [uri_ref_cls(str(rep_node.fair_concept_ref))]
                        if conc_ref is None and rep_node.fair_conceptual_variable_ref:
                            conc_ref = rep_node.fair_conceptual_variable_ref

                    if _is_external_uri(rep_ref):
                        rep_res.sameAs = uri_ref_cls(str(rep_ref))

                    rep_uri = cdi_cls_assistant.get_uri(rep_res)
                    if rep_uri:
                        resources[str(rep_uri)] = rep_res
                    rep_var_cache[rep_ref] = rep_res
            elif conc_ref is None:
                # Check if a referenced #/$defs node has fair_conceptual_variable_ref
                for candidate in [prop_node.ref, *(s.ref for s in prop_node.all_of or [])]:
                    ck = _def_key_from_ref(candidate)
                    if ck and ck in defs and defs[ck].fair_conceptual_variable_ref:
                        conc_ref = defs[ck].fair_conceptual_variable_ref
                        break

            if conc_ref:
                if conc_ref in conc_var_cache:
                    conc_res = conc_var_cache[conc_ref]
                else:
                    conc_key = _def_key_from_ref(conc_ref)
                    conc_node = defs.get(conc_key) if conc_key else None
                    conc_label = (
                        (_pick_first_str(conc_node.fair_label, default_lang) or conc_node.title)
                        if conc_node is not None
                        else None
                    ) or (conc_key or f"{var_name}_conceptual")
                    conc_res = cdi_cls_assistant.factory(
                        cdi_model.ConceptualVariable,
                        id_prefix=base_prefix,
                        id_suffix=sanitize_identifier(conc_key or var_name),
                        non_ddi_id=conc_ref,
                        non_ddi_id_type="fair-conceptual-ref",
                    )
                    cdi_cls_assistant.set_simple_name(conc_res, conc_label)
                    cdi_cls_assistant.set_simple_display_label(conc_res, conc_label, language=default_lang)

                    if conc_node is not None:
                        if _is_external_uri(conc_node.fair_concept_ref):
                            conc_res.uses_Concept = [uri_ref_cls(str(conc_node.fair_concept_ref))]
                        conc_ut = _pick_first_str(conc_node.fair_unit_type, default_lang)
                        conc_ut_entity = _get_or_create_unit_entity(
                            cdi_model.UnitType,
                            "ut",
                            conc_ut,
                            conc_node.fair_unit_type_ref,
                        )
                        conc_ut_uri = cdi_cls_assistant.get_uri(conc_ut_entity) if conc_ut_entity is not None else None
                        if conc_ut_uri:
                            conc_res.measures = uri_ref_cls(str(conc_ut_uri))

                    if _is_external_uri(conc_ref):
                        conc_res.sameAs = uri_ref_cls(str(conc_ref))

                    conc_uri = cdi_cls_assistant.get_uri(conc_res)
                    if conc_uri:
                        resources[str(conc_uri)] = conc_res
                    conc_var_cache[conc_ref] = conc_res

            def _add_variable_relationship(src_uri: str, dst_uri: str) -> None:
                nonlocal rel_counter
                rel_counter += 1
                rel_res = cdi_cls_assistant.factory(
                    cdi_model.VariableRelationship,
                    id_prefix=base_prefix,
                    id_suffix=f"rel_{rel_counter}",
                    hasSource=[uri_ref_cls(src_uri)],
                    hasTarget=[uri_ref_cls(dst_uri)],
                )
                rel_uri = cdi_cls_assistant.get_uri(rel_res)
                if rel_uri:
                    resources[str(rel_uri)] = rel_res

            # Link cascade levels using VariableRelationship
            rep_uri_val = cdi_cls_assistant.get_uri(rep_res) if rep_res is not None else None
            conc_uri_val = cdi_cls_assistant.get_uri(conc_res) if conc_res is not None else None
            if inst_uri and rep_uri_val:
                rep_uri_str = str(rep_uri_val)
                _add_variable_relationship(str(inst_uri), rep_uri_str)
                if conc_uri_val:
                    _add_variable_relationship(rep_uri_str, str(conc_uri_val))
            elif inst_uri and conc_uri_val:
                _add_variable_relationship(str(inst_uri), str(conc_uri_val))

        return resources, report

    def to_rdf_graph(
        self,
        schema: DatasetSchema,
        *,
        source_path: Path | None = None,
    ) -> tuple[Any, ExportReport]:
        """Convert ``schema`` to a DDI-CDI 1.0 ``rdflib.Graph`` (optionally running SHACL validation)."""
        _cdi_model, cdi_utils, _cdi_cls_assistant, _ = _import_ddicdi_modules()
        resources, report = self.to_cdi_resources(schema, source_path=source_path)
        graph = cdi_utils.ddi_cdi_resources_to_graph(resources)
        graph.bind("owl", "http://www.w3.org/2002/07/owl#")

        if self.options.validate_shacl:
            conforms, _results_graph, results_text = cdi_utils.shacl_validate_ddi_cdi(graph)
            report.shacl_conforms = bool(conforms)
            report.shacl_report_text = str(results_text)
            if not conforms:
                report.warnings.append("DDI-CDI SHACL validation reported non-conformance.")

        return graph, report

    def export(
        self,
        schema: DatasetSchema,
        *,
        source_path: Path | None = None,
        output_path: Path | None = None,
    ) -> tuple[str, ExportReport]:
        """Serialize ``schema`` to a DDI-CDI 1.0 RDF string (Turtle, JSON-LD, RDF/XML, or N-Triples)."""
        graph, report = self.to_rdf_graph(schema, source_path=source_path)
        if output_path is not None:
            report.output_path = str(output_path)
        serialized = graph.serialize(format=self.options.rdf_format.value)
        if isinstance(serialized, bytes):
            serialized = serialized.decode("utf-8")
        return serialized, report
