"""Unit and integration tests for outbound DDI exporters (DDI-Codebook, DDI-Lifecycle, DDI-CDI)."""

from __future__ import annotations

import json
import logging
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from rdflib import Graph, Namespace
from typer.testing import CliRunner

from dartfx.ddi import ddicodebook
from dartfx.ddi.ddicdi import model_1_1_0 as cdi_model
from dartfx.fairschema.cli import app
from dartfx.fairschema.exporters import (
    DdiCdiExporter,
    DdiCodebookExporter,
    DdiLifecycleExporter,
    DdiLifecycleFormat,
    DdiLifecycleVersion,
    ExportFlavor,
    ExportOptions,
    RdfSerializationFormat,
    derive_export_output_path,
    export_schema,
)
from dartfx.fairschema.models import DatasetSchema, SchemaNode
from dartfx.fairschema.seeders import SeedingOptions, StatsExportFormat, seed_schema
from dartfx.rdf.pydantic import skos

runner = CliRunner()

_SAMPLE_DDIC_XML = """<?xml version="1.0" encoding="UTF-8"?>
<codeBook xmlns="ddi:codebook:2_5" version="2.5" ID="STUDY_SAMPLE_1">
  <stdyDscr>
    <citation>
      <titlStmt>
        <titl xml:lang="en">European Attitude Mini Survey</titl>
        <parTitl xml:lang="fr">Mini Enquête Attitudes Européennes</parTitl>
        <IDNo agency="fr.cdsp">S100</IDNo>
      </titlStmt>
      <rspStmt>
        <AuthEnty>Jane Researcher</AuthEnty>
      </rspStmt>
      <prodStmt>
        <producer>CDSP</producer>
      </prodStmt>
      <distStmt>
        <distrbtr>Sciences Po</distrbtr>
      </distStmt>
    </citation>
    <stdyInfo>
      <sumDscr>
        <timePrd event="start" date="2024-01-10">2024-01-10</timePrd>
        <timePrd event="end" date="2024-03-15">2024-03-15</timePrd>
        <nation>France</nation>
        <anlyUnit>Individual</anlyUnit>
        <universe>Adults aged 18+</universe>
      </sumDscr>
      <abstract xml:lang="en">A small bilingual test study.</abstract>
      <abstract xml:lang="fr">Une petite étude bilingue de test.</abstract>
    </stdyInfo>
  </stdyDscr>
  <fileDscr ID="F1">
    <fileTxt>
      <fileName>survey_data.csv</fileName>
    </fileTxt>
  </fileDscr>
  <dataDscr>
    <varGrp ID="VG1" type="subject" var="V1 V2">
      <labl>Political Attitudes</labl>
    </varGrp>
    <var ID="V1" name="q1" files="F1" intrvl="discrete">
      <labl xml:lang="en">Trust in Parliament</labl>
      <labl xml:lang="fr">Confiance dans le parlement</labl>
      <qstn>
        <preQTxt>Please answer yes or no.</preQTxt>
        <qstnLit xml:lang="en">Do you trust Parliament?</qstnLit>
        <ivuInstr>Read slowly</ivuInstr>
      </qstn>
      <catgry>
        <catValu>1</catValu>
        <labl xml:lang="en">Yes</labl>
        <catStat type="freq">120</catStat>
      </catgry>
      <catgry>
        <catValu>2</catValu>
        <labl xml:lang="en">No</labl>
        <catStat type="freq">80</catStat>
      </catgry>
      <catgry missing="Y">
        <catValu>9</catValu>
        <labl xml:lang="en">Don't know</labl>
        <catStat type="freq">10</catStat>
      </catgry>
      <varFormat type="character"/>
    </var>
    <var ID="V2" name="q2" files="F1" intrvl="discrete">
      <labl xml:lang="en">Trust in Government</labl>
      <qstn>
        <preQTxt>Please answer yes or no.</preQTxt>
        <qstnLit xml:lang="en">Do you trust Parliament?</qstnLit>
        <ivuInstr>Read slowly</ivuInstr>
      </qstn>
      <catgry>
        <catValu>1</catValu>
        <labl xml:lang="en">Yes</labl>
      </catgry>
      <catgry>
        <catValu>2</catValu>
        <labl xml:lang="en">No</labl>
      </catgry>
      <catgry missing="Y">
        <catValu>9</catValu>
        <labl xml:lang="en">Don't know</labl>
      </catgry>
      <varFormat type="character"/>
    </var>
    <var ID="V3" name="region" files="F1" intrvl="discrete">
      <labl>Region</labl>
      <catgry>
        <catValu>N</catValu>
        <labl>North</labl>
      </catgry>
      <catgry>
        <catValu>S</catValu>
        <labl>South</labl>
      </catgry>
      <varFormat type="character"/>
    </var>
    <var ID="V4" name="age" files="F1" intrvl="contin">
      <labl>Respondent Age</labl>
      <valrng>
        <range min="18" max="99"/>
      </valrng>
      <sumStat type="mean">45.2</sumStat>
      <sumStat type="min">18</sumStat>
      <sumStat type="max">95</sumStat>
      <varFormat type="numeric" schema="other"/>
    </var>
  </dataDscr>
</codeBook>
"""


def _build_cascade_schema() -> DatasetSchema:
    return DatasetSchema(
        id="https://example.org/schemas/household-survey-2024",
        title="Household Survey 2024",
        description="Sample household survey demonstrating DDI Variable Cascade and sentinels.",
        type="object",
        fair_resource_type="dataset",
        fair_structure_type="wide",
        fair_version="1.2.0",
        fair_license="CC-BY-4.0",
        fair_license_ref="https://spdx.org/licenses/CC-BY-4.0.html",
        fair_unit_type="Person",
        fair_unit_type_ref="http://www.wikidata.org/entity/Q5",
        fair_universe="Adults aged 18+",
        fair_population="Residents sampled in 2024",
        fair_spatial_coverage="Belgium",
        fair_contributors=[
            {"name": "Jane Researcher", "role": "Creator", "type": "Person"},
            {"name": "Statistics Institute", "role": "Publisher", "type": "Organization"},
        ],
        defs={
            "CONC_AGE": SchemaNode(
                title="Age Concept",
                fair_concept_ref="http://www.wikidata.org/entity/Q185836",
                fair_unit_type="Person",
                fair_unit_type_ref="http://www.wikidata.org/entity/Q5",
            ),
            "REP_AGE": SchemaNode(
                title="Age in Years",
                fair_conceptual_variable_ref="#/$defs/CONC_AGE",
                fair_universe="Living persons",
                fair_measurement_unit="Year",
            ),
            "CL_YES_NO": SchemaNode(
                title="Yes/No/DK",
                one_of=[
                    SchemaNode(const=1, title="Yes"),
                    SchemaNode(const=2, title="No"),
                    SchemaNode(const=9, title="Don't know", fair_sentinel=True),
                ],
            ),
        },
        properties={
            "age": SchemaNode(
                type="integer",
                title="Respondent Age",
                minimum=18,
                maximum=99,
                fair_represented_variable_ref="#/$defs/REP_AGE",
                fair_concept_ref="http://www.wikidata.org/entity/Q185836",
                fair_measurement_unit="Years",
                fair_measurement_scale="ratio",
                one_of=[
                    SchemaNode(minimum=18, maximum=98, title="Recorded age"),
                    SchemaNode(minimum=99, title="99+ top-coded", fair_clamped=True),
                    SchemaNode(minimum=-9, maximum=-1, title="Missing range", fair_sentinel=True),
                ],
            ),
            "employed": SchemaNode(
                type="integer",
                title="Currently Employed",
                ref="#/$defs/CL_YES_NO",
                fair_concept_ref="http://www.wikidata.org/entity/Q656365",
                fair_measurement_scale="nominal",
                fair_classification="Labor Status",
            ),
        },
    )


def test_derive_export_output_path(tmp_path: Path) -> None:
    fair_path = tmp_path / "study.fair.json"
    assert derive_export_output_path(fair_path, ExportOptions(flavor=ExportFlavor.DDI_CODEBOOK)) == (
        tmp_path / "study.ddi-c.xml"
    )
    assert derive_export_output_path(
        fair_path,
        ExportOptions(flavor=ExportFlavor.DDI_LIFECYCLE, ddi_lifecycle_version=DdiLifecycleVersion.DDI_3_3),
    ) == (tmp_path / "study.ddi-l.xml")
    assert derive_export_output_path(
        fair_path,
        ExportOptions(
            flavor=ExportFlavor.DDI_LIFECYCLE,
            ddi_lifecycle_version=DdiLifecycleVersion.DDI_4_0,
            ddi_lifecycle_format=DdiLifecycleFormat.JSON,
        ),
    ) == (tmp_path / "study.ddi4.json")
    assert derive_export_output_path(
        fair_path,
        ExportOptions(flavor=ExportFlavor.DDI_CDI, rdf_format=RdfSerializationFormat.JSON_LD),
    ) == (tmp_path / "study.ddi-cdi.jsonld")


def test_ddi_codebook_roundtrip_with_sidecars_and_ranges(tmp_path: Path) -> None:
    xml_path = tmp_path / "study.ddi.xml"
    xml_path.write_text(_SAMPLE_DDIC_XML, encoding="utf-8")
    fair_path = tmp_path / "study.fair.json"

    schema, _seed_report = seed_schema(
        xml_path,
        fair_path,
        SeedingOptions(
            agency="fr.cdsp",
            version="1.2.0",
            stats_format=StatsExportFormat.BOTH,
            qa_profile="recommended",
        ),
    )

    # Inject a sentinel range branch & clamped branch on age to verify invalrng + valrng export
    assert schema.properties is not None
    schema.properties["age"].one_of = [
        SchemaNode(minimum=18, maximum=98, title="Valid age"),
        SchemaNode(minimum=99, title="99+ top-coded", fair_clamped=True),
        SchemaNode(minimum=-9, maximum=-1, title="Missing range", fair_sentinel=True),
    ]
    schema.to_file(fair_path)

    out_xml_path = tmp_path / "study.exported.ddi-c.xml"
    xml_str, report = export_schema(
        fair_path,
        out_xml_path,
        ExportOptions(flavor=ExportFlavor.DDI_CODEBOOK),
    )

    assert out_xml_path.is_file()
    assert report.total_variables == 4
    assert report.codelist_count == 2
    assert report.question_count == 1
    assert report.variable_group_count == 1
    assert report.statistics_hydrated == 3  # age: mean, min, max (deduplicated across CSV & Parquet)
    assert report.frequencies_hydrated == 3  # q1: 1, 2, 9

    parsed = ddicodebook.loadxmlstring(xml_str)
    assert parsed.get_title() == "European Attitude Mini Survey"
    assert parsed.stdyDscr[0].citation[0].titlStmt is not None
    assert len(parsed.stdyDscr[0].citation[0].titlStmt.parTitl) == 1
    assert parsed.stdyDscr[0].citation[0].titlStmt.parTitl[0].content == "Mini Enquête Attitudes Européennes"
    assert len(parsed.stdyDscr[0].stdyInfo[0].abstract) == 2

    assert len(parsed.fileDscr) == 1
    assert parsed.fileDscr[0].id == "F1"

    assert len(parsed.dataDscr[0].varGrp) == 1
    assert parsed.dataDscr[0].varGrp[0].var == "V1 V2"

    vars_by_name = {v.name: v for v in parsed.search_variables()}
    assert set(vars_by_name.keys()) == {"q1", "q2", "region", "age"}

    # Re-expanded CodeList & QuestionItem on both q1 and q2
    for vname in ("q1", "q2"):
        v = vars_by_name[vname]
        assert len(v.catgry) == 3
        assert [c.catValu.content for c in v.catgry if c.catValu] == ["1", "2", "9"]
        assert v.catgry[2].is_missing is True
        assert len(v.qstn) == 1
        assert v.qstn[0].qstnLit[0].content == "Do you trust Parliament?"
        assert v.qstn[0].ivuInstr[0].content == "Read slowly"

    # Hydrated frequencies on q1
    q1_cats = {c.catValu.content: c for c in vars_by_name["q1"].catgry if c.catValu}
    assert q1_cats["1"].catStat[0].content == "120"
    assert q1_cats["9"].catStat[0].content == "10"

    # Ranges and hydrated summary statistics on age
    age_var = vars_by_name["age"]
    assert age_var.intrvl == "contin"
    assert len(age_var.valrng) == 1
    assert len(age_var.valrng[0].range) >= 2
    assert len(age_var.invalrng) == 1
    assert age_var.invalrng[0].range[0].min == "-9"
    assert age_var.invalrng[0].range[0].max == "-1"
    sum_by_type = {s.type: s.content for s in age_var.sumStat}
    assert sum_by_type == {"mean": "45.2", "min": "18", "max": "95"}


def test_ddi_lifecycle_33_and_40_exports(tmp_path: Path) -> None:
    schema = _build_cascade_schema()
    exporter = DdiLifecycleExporter()

    # 1. DDI 3.3 XML (<ddi:DDIInstance>)
    xml_33, rep_33 = exporter.export(schema)
    assert rep_33.total_variables == 2
    root_33 = ET.fromstring(xml_33)
    assert root_33.tag == "{ddi:instance:3_3}DDIInstance"
    assert root_33.find(".//{ddi:logicalproduct:3_3}CodeListScheme") is not None
    assert root_33.find(".//{ddi:logicalproduct:3_3}VariableScheme") is not None

    # 2. DDI 3.3 Fragments
    frag_opts = ExportOptions(
        flavor=ExportFlavor.DDI_LIFECYCLE,
        ddi_lifecycle_version=DdiLifecycleVersion.DDI_3_3,
        ddi_lifecycle_format=DdiLifecycleFormat.FRAGMENTS,
    )
    frags, _ = DdiLifecycleExporter(frag_opts).to_ddi33_fragments(schema)
    assert len(frags) >= 1
    assert "<ddi:FragmentInstance" in frags[0] or "FragmentInstance" in frags[0]

    # 3. DDI 4.0 JSON
    ddi4_json_path = tmp_path / "survey.ddi4.json"
    json_40, _ = export_schema(
        schema,
        ddi4_json_path,
        ExportOptions(
            flavor=ExportFlavor.DDI_LIFECYCLE,
            ddi_lifecycle_version=DdiLifecycleVersion.DDI_4_0,
            ddi_lifecycle_format=DdiLifecycleFormat.JSON,
        ),
    )
    payload_40 = json.loads(json_40)
    assert "items" in payload_40
    assert "topLevelReferences" in payload_40

    # 4. DDI 4.0 JSONL
    jsonl_40, _ = DdiLifecycleExporter(
        ExportOptions(
            flavor=ExportFlavor.DDI_LIFECYCLE,
            ddi_lifecycle_version=DdiLifecycleVersion.DDI_4_0,
            ddi_lifecycle_format=DdiLifecycleFormat.JSONL,
        )
    ).export(schema)
    jsonl_lines = [json.loads(line) for line in jsonl_40.strip().splitlines()]
    assert len(jsonl_lines) >= 4

    # 5. DDI 4.0 XML
    xml_40, _ = DdiLifecycleExporter(
        ExportOptions(
            flavor=ExportFlavor.DDI_LIFECYCLE,
            ddi_lifecycle_version=DdiLifecycleVersion.DDI_4_0,
            ddi_lifecycle_format=DdiLifecycleFormat.XML,
        )
    ).export(schema)
    root_40 = ET.fromstring(xml_40)
    assert "ItemContainer" in root_40.tag


def test_ddi_cdi_export_skos_native_and_cascade(tmp_path: Path) -> None:
    schema = _build_cascade_schema()

    # 1. SKOS mode with SHACL validation
    skos_exporter = DdiCdiExporter(
        ExportOptions(
            flavor=ExportFlavor.DDI_CDI,
            use_skos=True,
            rdf_format=RdfSerializationFormat.TURTLE,
            validate_shacl=True,
        )
    )
    resources_skos, report_skos = skos_exporter.to_cdi_resources(schema)

    assert any(hasattr(r, "resource") and isinstance(r.resource, cdi_model.DataSet) for r in resources_skos.values())
    assert any(
        hasattr(r, "resource") and isinstance(r.resource, cdi_model.LogicalRecord) for r in resources_skos.values()
    )
    assert any(
        hasattr(r, "resource") and isinstance(r.resource, cdi_model.DataStructure) for r in resources_skos.values()
    )
    assert any(
        hasattr(r, "resource") and isinstance(r.resource, cdi_model.SubstantiveValueDomain)
        for r in resources_skos.values()
    )
    assert any(
        hasattr(r, "resource") and isinstance(r.resource, cdi_model.SentinelValueDomain)
        for r in resources_skos.values()
    )
    assert any(isinstance(r, skos.ConceptScheme) for r in resources_skos.values())
    assert any(isinstance(r, skos.Concept) for r in resources_skos.values())

    # Variable Cascade nodes + VariableRelationship
    rep_vars = [
        r
        for r in resources_skos.values()
        if hasattr(r, "resource")
        and isinstance(r.resource, cdi_model.RepresentedVariable)
        and not isinstance(r.resource, cdi_model.InstanceVariable)
    ]
    conc_vars = [
        r
        for r in resources_skos.values()
        if hasattr(r, "resource")
        and isinstance(r.resource, cdi_model.ConceptualVariable)
        and not isinstance(r.resource, cdi_model.RepresentedVariable)
    ]
    var_rels = [
        r
        for r in resources_skos.values()
        if hasattr(r, "resource") and isinstance(r.resource, cdi_model.VariableRelationship)
    ]
    assert len(rep_vars) == 1
    assert len(conc_vars) == 1
    assert len(var_rels) == 2

    # Direct InstanceVariable enrichment
    inst_vars = {
        r.resource.name[0].name: r.resource
        for r in resources_skos.values()
        if hasattr(r, "resource") and isinstance(r.resource, cdi_model.InstanceVariable) and r.resource.name
    }
    assert set(inst_vars.keys()) == {"age", "employed"}
    assert inst_vars["age"].simpleUnitOfMeasure == "Years"
    assert inst_vars["age"].uses_Concept is not None
    assert str(inst_vars["age"].uses_Concept[0]) == "http://www.wikidata.org/entity/Q185836"
    assert inst_vars["age"].measures is not None

    ttl_str, ttl_report = skos_exporter.export(schema)
    assert ttl_report.shacl_conforms is not None
    assert ttl_report.shacl_report_text is not None

    g_ttl = Graph()
    g_ttl.parse(data=ttl_str, format="turtle")
    cdi_ns = Namespace("http://ddialliance.org/Specification/DDI-CDI/1.0/RDF/")
    assert (None, cdi_ns.RepresentedVariable_simpleUnitOfMeasure, None) in g_ttl or any(
        "Years" in str(o) for _, _, o in g_ttl
    )

    # 2. Native CDI CodeList mode -> JSON-LD
    jsonld_path = tmp_path / "cascade.ddi-cdi.jsonld"
    native_opts = ExportOptions(
        flavor=ExportFlavor.DDI_CDI,
        use_skos=False,
        rdf_format=RdfSerializationFormat.JSON_LD,
    )
    native_exporter = DdiCdiExporter(native_opts)
    resources_native, _ = native_exporter.to_cdi_resources(schema)
    assert any(hasattr(r, "resource") and isinstance(r.resource, cdi_model.CodeList) for r in resources_native.values())
    assert any(
        hasattr(r, "resource") and isinstance(r.resource, cdi_model.CategorySet) for r in resources_native.values()
    )

    jsonld_str, _ = export_schema(schema, jsonld_path, native_opts)
    assert jsonld_path.is_file()
    g_jsonld = Graph()
    g_jsonld.parse(data=jsonld_str, format="json-ld")
    assert len(g_jsonld) > 0


def test_cli_export_ddi_commands(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    fair_path = tmp_path / "household.fair.json"
    _build_cascade_schema().to_file(fair_path)

    with caplog.at_level(logging.WARNING):
        # 1. CLI export DDI-Codebook
        res_c = runner.invoke(app, ["export", str(fair_path), "--flavor", "ddi-c", "--report", "all"])
        assert res_c.exit_code == 0, res_c.stdout + res_c.stderr
        assert "FAIR Schema Export Complete" in res_c.stdout
        assert (tmp_path / "household.ddi-c.xml").is_file()
        assert (tmp_path / "household.ddi-c.export.report.md").is_file()
        assert (tmp_path / "household.ddi-c.export.report.json").is_file()

        # 2. CLI export DDI-Lifecycle 3.3 and 4.0 JSON
        res_l33 = runner.invoke(app, ["export", str(fair_path), "--flavor", "ddi-l", "--ddi-version", "3.3"])
        assert res_l33.exit_code == 0, res_l33.stdout + res_l33.stderr
        assert (tmp_path / "household.ddi-l.xml").is_file()

        res_l40 = runner.invoke(
            app,
            ["export", str(fair_path), "--flavor", "ddi-l", "--ddi-version", "4.0", "--ddi-format", "json"],
        )
        assert res_l40.exit_code == 0, res_l40.stdout + res_l40.stderr
        assert (tmp_path / "household.ddi4.json").is_file()

        # 3. CLI export DDI-CDI Turtle & JSON-LD
        res_cdi_ttl = runner.invoke(app, ["export", str(fair_path), "--flavor", "ddi-cdi", "--rdf-format", "turtle"])
        assert res_cdi_ttl.exit_code == 0, res_cdi_ttl.stdout + res_cdi_ttl.stderr
        assert "FAIR Schema Export Complete" in res_cdi_ttl.stdout
        assert (tmp_path / "household.ddi-cdi.ttl").is_file()

        res_cdi_jsonld = runner.invoke(
            app,
            ["export", str(fair_path), "--flavor", "ddi-cdi", "--rdf-format", "json-ld", "--no-skos"],
        )
        assert res_cdi_jsonld.exit_code == 0, res_cdi_jsonld.stdout + res_cdi_jsonld.stderr
        assert (tmp_path / "household.ddi-cdi.jsonld").is_file()


def test_ddi_codebook_exporter_standalone_unit() -> None:
    schema = _build_cascade_schema()
    xml_str, report = DdiCodebookExporter().export(schema)
    assert report.flavor == "ddi-c"
    assert "<codeBook" in xml_str
    assert "Household Survey 2024" in xml_str
