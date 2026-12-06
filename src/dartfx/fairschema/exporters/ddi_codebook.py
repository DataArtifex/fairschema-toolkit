"""Outbound DDI-Codebook 2.6 XML exporter powered by ``dartfx-ddi``."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from dartfx.fairschema.exporters.base import BaseExporter, ExportFlavor, ExportOptions, ExportReport
from dartfx.fairschema.exporters.ddi_common import (
    DdiExtractionBundle,
    _extract_i18n_pairs,
    _pick_first_str,
    schema_to_lifecycle_document,
)
from dartfx.fairschema.models import DatasetSchema, SchemaNode

if TYPE_CHECKING:
    from dartfx.ddi.ddicodebook.model import codeBookType


def _import_ddicodebook_model() -> Any:
    """Import ``dartfx.ddi.ddicodebook.model`` with a clear optional-dependency error."""
    try:
        from dartfx.ddi.ddicodebook import model as cb_model
    except ImportError as exc:
        raise ImportError(
            "DDI-Codebook export requires 'dartfx-ddi'. Install with 'uv pip install dartfx-fairschema[ddi]'."
        ) from exc
    return cb_model


def _format_stat_num(value: float) -> str:
    """Format integer-valued floats cleanly without trailing ``.0``."""
    if value.is_integer():
        return str(int(value))
    return str(value)


def _format_bound(value: int | float) -> str:
    """Format numeric range boundary cleanly."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _infer_intrvl(var_rep_type: str, prop_node: SchemaNode, default_lang: str) -> str | None:
    """Map FAIR ``measurementScale`` and representation type to DDI-C ``var/@intrvl``."""
    scale = _pick_first_str(prop_node.fair_measurement_scale, default_lang)
    if scale:
        scale_lower = scale.strip().lower()
        if scale_lower in {"nominal", "ordinal"}:
            return "discrete"
        if scale_lower in {"interval", "ratio", "absolute", "relative"}:
            return "contin"
    if var_rep_type == "code":
        return "discrete"
    if var_rep_type == "numeric":
        return "contin"
    return None


class DdiCodebookExporter(BaseExporter):
    """Export a FAIR ``DatasetSchema`` to a DDI-Codebook 2.6 ``codeBook`` model and XML string."""

    flavor = ExportFlavor.DDI_CODEBOOK

    def __init__(self, options: ExportOptions | None = None) -> None:
        super().__init__(options)

    def to_codebook(
        self,
        schema: DatasetSchema,
        *,
        source_path: Path | None = None,
    ) -> tuple[codeBookType, ExportReport]:
        """Build a strongly-typed ``dartfx.ddi.ddicodebook.model.codeBookType`` from ``schema``."""
        cb_model = _import_ddicodebook_model()
        bundle: DdiExtractionBundle = schema_to_lifecycle_document(
            schema,
            self.options,
            source_path=source_path,
        )
        doc = bundle.document
        su = doc.study_unit
        default_lang = doc.language or self.options.default_language or "en"

        # ── Citation & Study Description ─────────────────────────────────────
        titl_pairs = su.titles or [(default_lang, su.title)]
        primary_lang, primary_title = titl_pairs[0]
        titl_el = cb_model.simpleTextType(content=primary_title, xml_lang=primary_lang)
        par_titls = [cb_model.simpleTextType(content=txt, xml_lang=lng) for lng, txt in titl_pairs[1:] if txt]
        id_nos = [cb_model.IDNoType(content=doc.urn, agency=doc.agency)]
        if schema.id and schema.id != doc.urn:
            id_nos.append(cb_model.IDNoType(content=schema.id))

        titl_stmt = cb_model.titlStmtType(titl=titl_el, parTitl=par_titls, IDNo=id_nos)

        auth_enties = [cb_model.AuthEntyType(content=name) for name in su.creators]
        oth_ids: list[Any] = []
        for contrib in bundle.other_contributors:
            c_name = _pick_first_str(contrib.get("name"), default_lang)
            if not c_name:
                continue
            c_role = _pick_first_str(contrib.get("role"), default_lang)
            c_ref = contrib.get("contributorRef")
            c_type = _pick_first_str(contrib.get("type"), default_lang)
            oth_ids.append(
                cb_model.othIdType(
                    content=c_name,
                    role=c_role,
                    agentIdentifier=str(c_ref) if c_ref else None,
                    agentType=c_type,
                )
            )
        rsp_stmt = cb_model.rspStmtType(AuthEnty=auth_enties, othId=oth_ids) if (auth_enties or oth_ids) else None

        prod_stmt = (
            cb_model.prodStmtType(producer=[cb_model.producerType(content=p) for p in su.publishers])
            if su.publishers
            else None
        )
        dist_stmt = (
            cb_model.distStmtType(distrbtr=[cb_model.distrbtrType(content=d) for d in su.distributors])
            if su.distributors
            else None
        )

        ver_stmts: list[Any] = []
        if doc.version or bundle.version_date or bundle.version_notes:
            ver_notes = [cb_model.notesType(content=bundle.version_notes)] if bundle.version_notes else []
            ver_stmts.append(
                cb_model.verStmtType(
                    version=[cb_model.versionType(content=doc.version, date=bundle.version_date)],
                    notes=ver_notes,
                )
            )

        citation = cb_model.citationType(
            titlStmt=titl_stmt,
            rspStmt=rsp_stmt,
            prodStmt=prod_stmt,
            distStmt=dist_stmt,
            verStmt=ver_stmts,
        )

        # Study Info (abstracts, temporal/spatial coverage, analysis unit, universe)
        abstracts = [
            cb_model.abstractType(content=txt, xml_lang=lng)
            for lng, txt in (su.abstracts or ([(default_lang, su.abstract)] if su.abstract else []))
            if txt
        ]

        time_prds: list[Any] = []
        if su.temporal_coverage:
            t_start, t_end = su.temporal_coverage
            if t_start:
                time_prds.append(cb_model.timePrdType(event="start", date=t_start, content=t_start))
            if t_end:
                time_prds.append(cb_model.timePrdType(event="end", date=t_end, content=t_end))

        geog_covers = [cb_model.conceptualTextType(content=area) for area in su.spatial_coverage]
        anly_units = [cb_model.anlyUnitType(content=su.analysis_unit)] if su.analysis_unit else []
        universes = [cb_model.universeType(content=su.universe, clusion="I")] if su.universe else []

        sum_dscr_list: list[Any] = []
        if time_prds or geog_covers or anly_units or universes:
            sum_dscr_list.append(
                cb_model.sumDscrType(
                    timePrd=time_prds,
                    geogCover=geog_covers,
                    anlyUnit=anly_units,
                    universe=universes,
                )
            )

        stdy_info_list: list[Any] = []
        if abstracts or sum_dscr_list:
            stdy_info_list.append(cb_model.stdyInfoType(abstract=abstracts, sumDscr=sum_dscr_list))

        method_list: list[Any] = []
        if su.collection_mode:
            method_list.append(
                cb_model.methodType(
                    dataColl=[cb_model.dataCollType(collMode=[cb_model.conceptualTextType(content=su.collection_mode)])]
                )
            )

        data_accs_list: list[Any] = []
        if bundle.license_text or bundle.license_uri:
            cond_parts = [part for part in (bundle.license_text, bundle.license_uri) if part]
            cond_str = (
                f"{bundle.license_text} ({bundle.license_uri})"
                if bundle.license_text and bundle.license_uri
                else cond_parts[0]
            )
            data_accs_list.append(
                cb_model.dataAccsType(
                    useStmt=[cb_model.useStmtType(conditions=[cb_model.simpleTextType(content=cond_str)])],
                    license=[
                        cb_model.licenseType(
                            content=bundle.license_text or bundle.license_uri,
                            URI=bundle.license_uri,
                        )
                    ],
                )
            )

        stdy_dscr = cb_model.stdyDscrType(
            citation=[citation],
            stdyInfo=stdy_info_list,
            method=method_list,
            dataAccs=data_accs_list,
        )

        # ── File Descriptions ────────────────────────────────────────────────
        file_dscrs: list[Any] = []
        for pi in doc.physical_instances:
            fingerprints: list[Any] = []
            if pi.fingerprint:
                fingerprints.append(
                    cb_model.dataFingerprintType(
                        digitalFingerprintValue=cb_model.stringType(content=pi.fingerprint),
                        algorithmSpecification=cb_model.stringType(content=pi.fingerprint_type)
                        if pi.fingerprint_type
                        else None,
                    )
                )
            file_txt = cb_model.fileTxtType(
                fileName=[cb_model.simpleTextType(content=pi.file_name)],
                fileCont=[cb_model.simpleTextType(content=pi.file_description)] if pi.file_description else [],
                dataFingerprint=fingerprints,
            )
            file_dscrs.append(
                cb_model.fileDscrType(
                    id=pi.file_id,
                    URI=pi.file_uri,
                    fileTxt=[file_txt],
                )
            )

        # ── Data Description: VariableGroups & Variables ─────────────────────
        codelist_by_id = {cl.id: cl for cl in doc.codelists}
        question_by_id = {q.id: q for q in doc.questions}

        var_grps: list[Any] = []
        for vg in doc.variable_groups:
            vg_labls = [
                cb_model.lablType(content=txt, xml_lang=lng)
                for lng, txt in (vg.labels or [(default_lang, vg.label)])
                if txt
            ]
            var_grps.append(
                cb_model.varGrpType(
                    id=vg.id,
                    name=vg.name,
                    type=vg.group_type,
                    var=" ".join(vg.variable_ids),
                    labl=vg_labls,
                )
            )

        cb_vars: list[Any] = []
        for var in doc.variables:
            prop_node = bundle.var_nodes.get(var.id, SchemaNode())
            cl_node = bundle.var_codelist_nodes.get(var.id)

            labls = [
                cb_model.lablType(content=txt, xml_lang=lng)
                for lng, txt in (var.labels or [(default_lang, var.label)])
                if txt
            ]
            txts = [cb_model.txtType(content=txt, xml_lang=lng) for lng, txt in var.descriptions if txt]

            # QuestionItem expansion
            qstns: list[Any] = []
            if var.question_id and var.question_id in question_by_id:
                q = question_by_id[var.question_id]
                q_lits = [
                    cb_model.qstnLitType(content=txt, xml_lang=lng)
                    for lng, txt in (q.question_texts or [(default_lang, q.question_text)])
                    if txt
                ]
                q_instrs = [
                    cb_model.simpleTextType(content=txt, xml_lang=lng)
                    for lng, txt in (
                        q.interviewer_instructions
                        or ([(default_lang, q.interviewer_instruction)] if q.interviewer_instruction else [])
                    )
                    if txt
                ]
                qstns.append(cb_model.qstnType(qstnLit=q_lits, ivuInstr=q_instrs))

            # Value ranges (valrng) and Invalid/Sentinel ranges (invalrng)
            val_ranges: list[Any] = []
            val_notes: list[Any] = []
            inval_ranges: list[Any] = []

            if var.min_value is not None or var.max_value is not None:
                val_ranges.append(
                    cb_model.rangeType(
                        min=_format_bound(var.min_value) if var.min_value is not None else None,
                        max=_format_bound(var.max_value) if var.max_value is not None else None,
                    )
                )

            range_sources: list[SchemaNode] = []
            if prop_node.one_of:
                range_sources.extend(prop_node.one_of)
            if cl_node is not None and cl_node is not prop_node and cl_node.one_of:
                range_sources.extend(cl_node.one_of)

            for branch in range_sources:
                if branch.const is not None:
                    continue
                if branch.minimum is None and branch.maximum is None:
                    continue
                rng_obj = cb_model.rangeType(
                    min=_format_bound(branch.minimum) if branch.minimum is not None else None,
                    max=_format_bound(branch.maximum) if branch.maximum is not None else None,
                )
                if branch.fair_sentinel:
                    inval_ranges.append(rng_obj)
                else:
                    val_ranges.append(rng_obj)
                    if branch.fair_clamped:
                        note_txt = branch.title or "Clamped boundary"
                        val_notes.append(cb_model.notesType(type="clamped", content=note_txt))

            valrngs = [cb_model.valrngType(range=val_ranges, notes=val_notes)] if val_ranges else []
            invalrngs = [cb_model.invalrngType(range=inval_ranges)] if inval_ranges else []

            # Categories (re-expanded from shared CodeList) and catStat hydration
            freq_by_code: dict[str, list[Any]] = {}
            for cs in var.category_statistics:
                freq_by_code.setdefault(cs.code_value, []).append(
                    cb_model.catStatType(
                        type=cs.type,
                        content=_format_stat_num(cs.value),
                        wgtd="wgtd" if cs.is_weighted else None,
                        wgt_var=cs.weight_var,
                    )
                )

            catgries: list[Any] = []
            if var.codelist_id and var.codelist_id in codelist_by_id:
                cl = codelist_by_id[var.codelist_id]
                for code in cl.codes:
                    code_labls = [
                        cb_model.lablType(content=txt, xml_lang=lng)
                        for lng, txt in (code.labels or [(default_lang, code.label)])
                        if txt
                    ]
                    catgries.append(
                        cb_model.catgryType(
                            catValu=cb_model.simpleTextType(content=code.value),
                            labl=code_labls,
                            catStat=freq_by_code.get(code.value, []),
                            missing="Y" if code.is_missing else None,
                        )
                    )

            # Summary statistics hydration
            sum_stats = [
                cb_model.sumStatType(
                    type=st.type,
                    content=_format_stat_num(st.value),
                    wgtd="wgtd" if st.is_weighted else None,
                )
                for st in var.statistics
            ]

            # Concept & Universe
            concepts: list[Any] = []
            concept_pairs = var.concepts
            if not concept_pairs and prop_node.fair_concept is not None:
                _, concept_pairs = _extract_i18n_pairs(None, prop_node.fair_concept, default_lang)
            if concept_pairs:
                for lng, txt in concept_pairs:
                    concepts.append(
                        cb_model.conceptType(
                            content=txt,
                            xml_lang=lng,
                            vocabUri=prop_node.fair_concept_ref,
                        )
                    )
            elif prop_node.fair_concept_ref:
                concepts.append(cb_model.conceptType(vocabUri=prop_node.fair_concept_ref))

            universes_var = [
                cb_model.universeType(content=txt, xml_lang=lng, clusion="I")
                for lng, txt in (var.universes or ([(default_lang, var.universe)] if var.universe else []))
                if txt
            ]

            is_numeric_fmt = var.representation_type == "numeric" or (
                var.representation_type == "code" and var.numeric_type == "integer"
            )
            var_format = cb_model.varFormatType(type="numeric" if is_numeric_fmt else "character")

            cb_var = cb_model.varType(
                id=var.id,
                name=var.name,
                files=var.file_id,
                intrvl=_infer_intrvl(var.representation_type, prop_node, default_lang),
                ddiLifecycleUrn=var.urn,
                labl=labls,
                txt=txts,
                valrng=valrngs,
                invalrng=invalrngs,
                universe=universes_var,
                sumStat=sum_stats,
                catgry=catgries,
                concept=concepts,
                varFormat=var_format,
            )
            cb_var.qstn = qstns
            cb_vars.append(cb_var)

        data_dscr = cb_model.dataDscrType(varGrp=var_grps, var=cb_vars)
        codebook = cb_model.codeBookType(
            id=doc.id,
            version="2.6",
            codeBookAgency=doc.agency,
            ddiCodebookUrn=doc.urn,
            stdyDscr=[stdy_dscr],
            fileDscr=file_dscrs,
            dataDscr=[data_dscr],
        )
        return codebook, bundle.report

    def export(
        self,
        schema: DatasetSchema,
        *,
        source_path: Path | None = None,
        output_path: Path | None = None,
    ) -> tuple[str, ExportReport]:
        """Serialize ``schema`` to a DDI-Codebook 2.6 XML string."""
        codebook, report = self.to_codebook(schema, source_path=source_path)
        if output_path is not None:
            report.output_path = str(output_path)
        xml_str = codebook.to_xml_string(
            pretty=self.options.pretty,
            default_namespace="ddi:codebook:2_6",
        )
        return xml_str, report
