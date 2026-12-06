"""DDI-Codebook metadata seeder powered by ``dartfx-ddi`` and Polars."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any

from dartfx.fairschema.models import (
    DatasetSchema,
    I18nString,
    JsonType,
    LinkDescriptionObject,
    SchemaNode,
    TemporalCoverage,
)
from dartfx.fairschema.seeders.base import (
    BaseSeeder,
    IdStrategy,
    MetadataFlavor,
    SeedingOptions,
    SeedingReport,
    StatsExportFormat,
    sanitize_identifier,
    strip_compound_stem,
)

_INT_LITERAL_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)$")


def _pick_primary_text(
    pairs: list[tuple[str, str]],
    fallback: str | None,
    default_lang: str,
) -> str | None:
    """Return a clean single-language string from multilingual `(lang, text)` pairs."""
    cleaned: list[tuple[str, str]] = [(lang.strip(), txt.strip()) for lang, txt in pairs if txt and txt.strip()]
    for lang, txt in cleaned:
        if lang.lower() == default_lang.lower():
            return txt
    if cleaned:
        return cleaned[0][1]
    if fallback and fallback.strip():
        return fallback.strip()
    return None


def _to_i18n(
    pairs: list[tuple[str, str]],
    fallback: str | None,
    default_lang: str,
) -> I18nString | None:
    """Convert `(lang, text)` tuples into an ``I18nString`` (dict when tagged/multilingual, else str)."""
    lang_map: dict[str, str] = {}
    for lang, txt in pairs:
        norm_txt = txt.strip() if txt else ""
        if not norm_txt:
            continue
        norm_lang = lang.strip() if lang and lang.strip() else default_lang
        if norm_lang not in lang_map:
            lang_map[norm_lang] = norm_txt

    if len(lang_map) > 1:
        return lang_map
    if len(lang_map) == 1:
        only_lang, only_txt = next(iter(lang_map.items()))
        if only_lang != default_lang or pairs:
            return {only_lang: only_txt}
        return only_txt
    if fallback and fallback.strip():
        return fallback.strip()
    return None


def _unique_def_key(raw_id: str, used_keys: set[str], prefix: str = "") -> str:
    """Allocate a collision-free key for `$defs`."""
    base = sanitize_identifier(f"{prefix}{raw_id}" if prefix and not raw_id.startswith(prefix) else raw_id)
    candidate = base
    idx = 2
    while candidate in used_keys:
        candidate = f"{base}_{idx}"
        idx += 1
    used_keys.add(candidate)
    return candidate


def _resolve_xml_source(source_path: Path) -> Path:
    """Resolve a DDI-Codebook XML file from a file or directory path."""
    path = Path(source_path)
    if path.is_file():
        return path
    if path.is_dir():
        xml_files = sorted(path.glob("*.xml"))
        if not xml_files:
            raise FileNotFoundError(f"No XML files found inside directory '{path}'.")
        return xml_files[0]
    raise FileNotFoundError(f"DDI-Codebook source path does not exist: '{path}'")


class DdiCodebookSeeder(BaseSeeder):
    """Seed or enrich a FAIR ``DatasetSchema`` from DDI-Codebook 2.5 / 2.6 XML."""

    flavor = MetadataFlavor.DDI_CODEBOOK

    def __init__(self, options: SeedingOptions | None = None) -> None:
        super().__init__(options)

    def seed(
        self,
        source_path: Path,
        existing_schema: DatasetSchema | None = None,
        *,
        output_path: Path | None = None,
    ) -> tuple[DatasetSchema, SeedingReport]:
        """Parse DDI-Codebook XML, deduplicate codelists/questions, score QA, and build/merge schema."""
        try:
            from dartfx.ddi import ddicodebook
            from dartfx.ddi.ddicodebook.converters.context import IdStrategy as DdiIdStrategy
            from dartfx.ddi.ddicodebook.converters.ddil_converter import CodebookToLifecycleConverter
            from dartfx.ddi.ddicodebook.profiler import analyze_ddic_profile
        except ImportError as exc:
            raise ImportError(
                "DDI-Codebook seeding requires 'dartfx-ddi'. Install with 'uv pip install dartfx-fairschema[ddi]'."
            ) from exc

        xml_path = _resolve_xml_source(source_path)
        codebook = ddicodebook.loadxml(str(xml_path))

        ddi_id_strategy = (
            DdiIdStrategy.UUID
            if self.options.id_strategy in (IdStrategy.RANDOM, IdStrategy.UUID)
            else DdiIdStrategy(self.options.id_strategy.value)
        )
        converter = CodebookToLifecycleConverter(
            codebook=codebook,
            agency=self.options.agency,
            version=self.options.version,
            identifier=self.options.identifier,
            id_strategy=ddi_id_strategy,
            harmonize_codes=self.options.deduplicate,
            harmonize_questions=self.options.harmonize_questions,
        )
        doc = converter.document
        default_lang = doc.language or self.options.default_language

        report = SeedingReport(
            flavor=self.flavor.value,
            source_path=str(xml_path),
            output_path=str(output_path) if output_path else None,
            strategy=self.options.strategy.value,
            agency=doc.agency,
            version=doc.version,
            identifier=doc.study_unit.id,
            raw_codelist_count=doc.raw_codelist_count,
            deduplicated_codelist_count=len(doc.codelists),
            codelist_duplicates_removed=doc.codelist_duplicates_removed,
            codelist_reduction_pct=doc.codelist_reduction_pct,
            raw_question_count=doc.raw_question_count,
            deduplicated_question_count=len(doc.questions),
            question_duplicates_removed=doc.question_duplicates_removed,
            question_reduction_pct=doc.question_reduction_pct,
        )
        for diag in doc.diagnostics:
            msg = diag.get("message") or str(diag)
            if msg:
                report.diagnostics.append(msg)

        # Build QA quality profile into fair:quality
        fair_quality: list[dict[str, Any]] | None = None
        qa_pref = self.options.qa_profile
        if qa_pref and qa_pref.lower() != "none":
            profile_arg: str | Path = Path(qa_pref) if Path(qa_pref).exists() else qa_pref
            profile_result = analyze_ddic_profile(
                codebook,
                profile=profile_arg,
                source_file=str(xml_path),
            )
            qa = profile_result.quality
            report.qa_profile = qa.profile_id
            report.qa_grade = qa.grade
            report.qa_score = qa.overall_score
            report.qa_status = qa.status

            dimensions_payload = {
                dim_key: {
                    "dimension": dim.dimension,
                    "label": dim.label,
                    "score": round(dim.score, 2),
                    "status": dim.status,
                    "passedChecks": dim.passed_checks,
                    "totalChecks": dim.total_checks,
                }
                for dim_key, dim in qa.dimensions.items()
            }
            findings_payload = [
                {
                    "ruleId": f.rule_id,
                    "severity": f.severity.value if hasattr(f.severity, "value") else str(f.severity),
                    "message": f.message,
                    "location": f.location,
                    "dimension": f.dimension,
                    "remediation": f.remediation,
                }
                for f in qa.findings
            ]
            fair_quality = [
                {
                    "type": "ddi-codebook-qa-profile",
                    "profileId": qa.profile_id,
                    "profileName": qa.profile_name,
                    "overallScore": round(qa.overall_score, 2),
                    "grade": qa.grade,
                    "status": qa.status,
                    "totalRulesChecked": qa.total_rules_checked,
                    "errorsCount": qa.errors_count,
                    "warningsCount": qa.warnings_count,
                    "infosCount": qa.infos_count,
                    "dimensions": dimensions_payload,
                    "findings": findings_payload,
                }
            ]

        # Track variable group memberships (for fair:classification)
        var_groups_by_var_id: dict[str, list[Any]] = {}
        for vg in doc.variable_groups:
            for vid in vg.variable_ids:
                var_groups_by_var_id.setdefault(vid, []).append(vg)

        # Fallback directly to raw DDI-C varGrp/@var IDREFS (space-separated string in model)
        var_name_by_xml_id: dict[str, str] = {}
        raw_group_labels_by_var_name: dict[str, list[tuple[str, str]]] = {}
        for dd in codebook.dataDscr or []:
            for v in dd.var or []:
                v_id = getattr(v, "id", None)
                v_name = getattr(v, "name", None)
                if v_id and v_name:
                    var_name_by_xml_id[v_id] = v_name
            for grp in dd.varGrp or []:
                grp_pairs: list[tuple[str, str]] = []
                for lbl in grp.labl or []:
                    content = getattr(lbl, "content", None)
                    if content and str(content).strip():
                        lang_tag = getattr(lbl, "xml_lang", None) or default_lang
                        grp_pairs.append((lang_tag, str(content).strip()))
                if not grp_pairs:
                    fallback_name = getattr(grp, "name", None) or getattr(grp, "id", None)
                    if fallback_name:
                        grp_pairs.append((default_lang, str(fallback_name).strip()))
                if not grp_pairs:
                    continue
                raw_var_attr = getattr(grp, "var", None)
                tokens = raw_var_attr.split() if isinstance(raw_var_attr, str) else list(raw_var_attr or [])
                for tok in tokens:
                    resolved_name = var_name_by_xml_id.get(tok, tok)
                    raw_group_labels_by_var_name.setdefault(resolved_name, []).extend(grp_pairs)

        # Track whether codelists are referenced strictly by integer-typed variables
        vars_by_codelist_id: dict[str, list[Any]] = {}
        for var in doc.variables:
            if var.codelist_id:
                vars_by_codelist_id.setdefault(var.codelist_id, []).append(var)

        # Extract ALL CodeLists and QuestionItems into $defs
        defs: dict[str, SchemaNode] = {}
        used_def_keys: set[str] = set()
        codelist_def_keys: dict[str, str] = {}
        codelist_is_int: dict[str, bool] = {}

        for cl in doc.codelists:
            def_key = _unique_def_key(cl.id, used_def_keys)
            codelist_def_keys[cl.id] = def_key

            ref_vars = vars_by_codelist_id.get(cl.id, [])
            non_empty_codes = [c.value.strip() for c in cl.codes if c.value and c.value.strip()]
            cast_int = bool(
                non_empty_codes
                and ref_vars
                and all(v.numeric_type == "integer" for v in ref_vars)
                and all(_INT_LITERAL_RE.fullmatch(val) for val in non_empty_codes)
            )
            codelist_is_int[cl.id] = cast_int

            one_of_items: list[SchemaNode] = []
            for code in cl.codes:
                const_val: Any = int(code.value.strip()) if cast_int and code.value.strip() else code.value
                code_title = _pick_primary_text(code.labels, code.label, default_lang)
                code_i18n = _to_i18n(code.labels, code.label, default_lang)
                one_of_items.append(
                    SchemaNode(
                        const=const_val,
                        title=code_title,
                        fair_label=code_i18n,
                        fair_sentinel=True if code.is_missing else None,
                    )
                )

            cl_title = _pick_primary_text(cl.labels or cl.names, cl.label or cl.name, default_lang)
            cl_i18n = _to_i18n(cl.labels or cl.names, cl.label or cl.name, default_lang)
            defs[def_key] = SchemaNode(
                title=cl_title,
                fair_label=cl_i18n,
                fair_identifiers=[{"identifier": cl.urn, "scheme": "ddi:urn"}],
                one_of=one_of_items or None,
            )

        question_def_keys: dict[str, str] = {}
        for q in doc.questions:
            def_key = _unique_def_key(q.id, used_def_keys, prefix="Q_")
            question_def_keys[q.id] = def_key
            q_title = _pick_primary_text(q.question_names, q.question_name or q.id, default_lang)
            q_text = _pick_primary_text(q.question_texts, q.question_text, default_lang)
            q_i18n_label = _to_i18n(q.question_names, q.question_name, default_lang)
            q_i18n_desc = _to_i18n(q.question_texts, q.question_text, default_lang)
            q_instr = _to_i18n(q.interviewer_instructions, q.interviewer_instruction, default_lang)
            defs[def_key] = SchemaNode(
                title=q_title,
                description=q_text,
                fair_label=q_i18n_label,
                fair_description=q_i18n_desc,
                fair_measurement_technique=q_instr,
                fair_identifiers=[{"identifier": q.urn, "scheme": "ddi:urn"}],
            )

        # Map Variables to properties
        include_set = set(self.options.include_fields) if self.options.include_fields else None
        exclude_set = set(self.options.exclude_fields)

        properties: dict[str, SchemaNode] = {}
        type_counter: Counter[str] = Counter()
        stats_rows: list[dict[str, Any]] = []
        freq_rows: list[dict[str, Any]] = []

        for var in doc.variables:
            if include_set is not None and var.name not in include_set:
                continue
            if var.name in exclude_set:
                continue

            # Collect statistics for external sidecar export (NOT embedded in schema)
            stat_min: float | None = None
            stat_max: float | None = None
            for st in var.statistics:
                stats_rows.append(
                    {
                        "variable": var.name,
                        "variable_id": var.id,
                        "variable_urn": var.urn,
                        "stat_type": st.type,
                        "value": st.value,
                        "is_weighted": st.is_weighted,
                    }
                )
                if not st.is_weighted:
                    if st.type == "min":
                        stat_min = st.value
                    elif st.type == "max":
                        stat_max = st.value

            for cs in var.category_statistics:
                freq_rows.append(
                    {
                        "variable": var.name,
                        "variable_id": var.id,
                        "variable_urn": var.urn,
                        "code_value": cs.code_value,
                        "stat_type": cs.type,
                        "value": cs.value,
                        "is_weighted": cs.is_weighted,
                        "weight_var": cs.weight_var,
                    }
                )

            json_type: JsonType | None = None
            fmt: str | None = None
            minimum: float | None = None
            maximum: float | None = None
            max_length: int | None = None
            scale: str | None = None

            if var.representation_type == "code":
                scale = "nominal"
                if var.codelist_id and codelist_is_int.get(var.codelist_id, False):
                    json_type = "integer"
                elif var.numeric_type is None:
                    json_type = "string"
            elif var.representation_type == "numeric":
                if var.numeric_type == "integer":
                    json_type = "integer"
                    scale = "interval"
                else:
                    json_type = "number"
                    scale = "ratio"
                minimum = var.min_value if var.min_value is not None else stat_min
                maximum = var.max_value if var.max_value is not None else stat_max
            elif var.representation_type == "datetime":
                json_type = "string"
                scale = "interval"
                if var.date_format and any(tok in var.date_format for tok in ("H", "M", "S", "T", ":")):
                    fmt = "date-time"
                else:
                    fmt = "date"
            else:
                json_type = "string"
                scale = "nominal"
                max_length = var.max_length

            if json_type is not None:
                type_counter[json_type] += 1

            # Link CodeList & Question definitions from $defs
            ref_str: str | None = None
            all_of_refs: list[SchemaNode] | None = None
            cl_key = codelist_def_keys.get(var.codelist_id) if var.codelist_id else None
            q_key = question_def_keys.get(var.question_id) if var.question_id else None

            if cl_key and q_key:
                all_of_refs = [
                    SchemaNode(ref=f"#/$defs/{cl_key}"),
                    SchemaNode(ref=f"#/$defs/{q_key}"),
                ]
            elif cl_key:
                ref_str = f"#/$defs/{cl_key}"
            elif q_key:
                ref_str = f"#/$defs/{q_key}"

            # Group classification labels
            v_groups = var_groups_by_var_id.get(var.id) or var_groups_by_var_id.get(var.name) or []
            raw_grp_pairs = raw_group_labels_by_var_name.get(var.name) or raw_group_labels_by_var_name.get(var.id) or []
            classification: I18nString | None = None
            if raw_grp_pairs:
                unique_langs = {lang for lang, _ in raw_grp_pairs}
                if len(unique_langs) > 1:
                    grouped_map: dict[str, list[str]] = {}
                    for lang, text in raw_grp_pairs:
                        grouped_map.setdefault(lang, [])
                        if text not in grouped_map[lang]:
                            grouped_map[lang].append(text)
                    classification = {lang: "; ".join(texts) for lang, texts in grouped_map.items()}
                else:
                    dedup_texts = list(dict.fromkeys(text for _, text in raw_grp_pairs))
                    classification = "; ".join(dedup_texts)
            elif v_groups:
                group_titles = [
                    _pick_primary_text(g.labels, g.label or g.name, default_lang)
                    for g in v_groups
                    if (g.label or g.name or g.labels)
                ]
                clean_titles = [t for t in group_titles if t]
                if clean_titles:
                    classification = "; ".join(clean_titles)

            var_title = _pick_primary_text(var.labels, var.label or var.name, default_lang)
            var_desc = _pick_primary_text(var.descriptions, var.description, default_lang)
            var_label_i18n = _to_i18n(var.labels, var.label, default_lang)
            var_desc_i18n = _to_i18n(var.descriptions, var.description, default_lang)
            var_concept_i18n = _to_i18n(var.concepts, var.concept, default_lang)
            var_universe_i18n = _to_i18n(var.universes, var.universe, default_lang)

            properties[var.name] = SchemaNode(
                title=var_title,
                description=var_desc,
                type=json_type,
                format=fmt,
                minimum=minimum,
                maximum=maximum,
                max_length=max_length,
                ref=ref_str,
                all_of=all_of_refs,
                fair_label=var_label_i18n,
                fair_description=var_desc_i18n,
                fair_identifiers=[{"identifier": var.urn, "scheme": "ddi:urn"}],
                fair_instance_variable_ref=var.urn,
                fair_concept=var_concept_i18n,
                fair_universe=var_universe_i18n,
                fair_classification=classification,
                fair_measurement_scale=scale,
            )

        report.inferred_types = dict(type_counter)

        # Build links (physical data instances + exported stats/frequencies sidecars)
        links: list[LinkDescriptionObject] = []
        for pi in doc.physical_instances:
            href = pi.file_uri or pi.file_name
            if href:
                links.append(
                    LinkDescriptionObject(
                        href=href,
                        rel="datafile",
                        title=pi.file_name or pi.file_id,
                        description=pi.file_description,
                    )
                )

        if self.options.stats_format != StatsExportFormat.NONE and (stats_rows or freq_rows):
            sidecar_dir = (
                Path(self.options.stats_dir)
                if self.options.stats_dir is not None
                else (output_path.parent if output_path is not None else xml_path.parent)
            )
            sidecar_dir.mkdir(parents=True, exist_ok=True)
            sidecar_stem = (
                strip_compound_stem(output_path) if output_path is not None else strip_compound_stem(xml_path)
            )
            self._export_stats_sidecars(
                sidecar_dir=sidecar_dir,
                sidecar_stem=sidecar_stem,
                stats_rows=stats_rows,
                freq_rows=freq_rows,
                output_path=output_path,
                links=links,
                report=report,
            )

        # Study metadata
        su = doc.study_unit
        contributors: list[dict[str, Any]] = []
        for creator in su.creators:
            contributors.append({"name": creator, "role": "creator"})
        for publisher in su.publishers:
            contributors.append({"name": publisher, "role": "publisher"})
        for distributor in su.distributors:
            contributors.append({"name": distributor, "role": "distributor"})

        temporal_cov: TemporalCoverage | None = None
        if su.temporal_coverage is not None:
            start_dt, end_dt = su.temporal_coverage
            temporal_cov = TemporalCoverage(start=start_dt or None, end=end_dt or None)

        provider = su.publishers[0] if su.publishers else (su.distributors[0] if su.distributors else None)

        incoming_schema = DatasetSchema(
            id=su.urn,
            title=_pick_primary_text(su.titles, su.title, default_lang),
            description=_pick_primary_text(su.abstracts, su.abstract, default_lang),
            type="object",
            defs=defs or None,
            properties=properties or None,
            links=links or None,
            fair_resource_type="dataset",
            fair_structure_type="tabular",
            fair_label=_to_i18n(su.titles, su.title, default_lang),
            fair_description=_to_i18n(su.abstracts, su.abstract, default_lang),
            fair_identifiers=[{"identifier": su.urn, "scheme": "ddi:urn"}],
            fair_version=doc.version,
            fair_contributors=contributors or None,
            fair_provider=provider,
            fair_temporal_coverage=temporal_cov,
            fair_spatial_coverage=", ".join(su.spatial_coverage) if su.spatial_coverage else None,
            fair_unit_type=su.analysis_unit,
            fair_universe=su.universe,
            fair_measurement_technique=su.collection_mode or su.methodology,
            fair_quality=fair_quality,
        )

        final_schema = self._finalize_schema(incoming_schema, existing_schema, report)
        return final_schema, report

    def _export_stats_sidecars(
        self,
        *,
        sidecar_dir: Path,
        sidecar_stem: str,
        stats_rows: list[dict[str, Any]],
        freq_rows: list[dict[str, Any]],
        output_path: Path | None,
        links: list[LinkDescriptionObject],
        report: SeedingReport,
    ) -> None:
        """Write extracted DDI-C summary statistics and frequencies to CSV/Parquet via Polars."""
        import polars as pl

        fmt = self.options.stats_format
        write_csv = fmt in (StatsExportFormat.CSV, StatsExportFormat.BOTH)
        write_parquet = fmt in (StatsExportFormat.PARQUET, StatsExportFormat.BOTH)

        if stats_rows:
            stats_df = pl.DataFrame(stats_rows)
            if write_csv:
                csv_path = sidecar_dir / f"{sidecar_stem}.stats.csv"
                stats_df.write_csv(csv_path)
                links.append(
                    LinkDescriptionObject(
                        href=self._format_link_href(csv_path, output_path),
                        rel="statistics",
                        target_media_type="text/csv",
                        title="DDI-Codebook variable summary statistics (CSV)",
                    )
                )
                report.sidecar_files.append(str(csv_path))
            if write_parquet:
                pq_path = sidecar_dir / f"{sidecar_stem}.stats.parquet"
                stats_df.write_parquet(pq_path)
                links.append(
                    LinkDescriptionObject(
                        href=self._format_link_href(pq_path, output_path),
                        rel="statistics",
                        target_media_type="application/vnd.apache.parquet",
                        title="DDI-Codebook variable summary statistics (Parquet)",
                    )
                )
                report.sidecar_files.append(str(pq_path))

        if freq_rows:
            freq_df = pl.DataFrame(freq_rows)
            if write_csv:
                csv_path = sidecar_dir / f"{sidecar_stem}.freq.csv"
                freq_df.write_csv(csv_path)
                links.append(
                    LinkDescriptionObject(
                        href=self._format_link_href(csv_path, output_path),
                        rel="frequencies",
                        target_media_type="text/csv",
                        title="DDI-Codebook category frequencies (CSV)",
                    )
                )
                report.sidecar_files.append(str(csv_path))
            if write_parquet:
                pq_path = sidecar_dir / f"{sidecar_stem}.freq.parquet"
                freq_df.write_parquet(pq_path)
                links.append(
                    LinkDescriptionObject(
                        href=self._format_link_href(pq_path, output_path),
                        rel="frequencies",
                        target_media_type="application/vnd.apache.parquet",
                        title="DDI-Codebook category frequencies (Parquet)",
                    )
                )
                report.sidecar_files.append(str(pq_path))
