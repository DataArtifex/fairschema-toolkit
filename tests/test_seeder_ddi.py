"""Unit and integration tests for DDI-Codebook seeding (``DdiCodebookSeeder``)."""

from __future__ import annotations

import json
from pathlib import Path

import polars as pl
import pytest

from dartfx.fairschema.models import DatasetSchema
from dartfx.fairschema.seeders import (
    DdiCodebookSeeder,
    IdStrategy,
    MetadataFlavor,
    SeedingOptions,
    StatsExportFormat,
    detect_flavor,
    seed_schema,
)

MONOREPO_FSD_XML = (
    Path(__file__).resolve().parents[2] / "ddi-toolkit" / "tests" / "data" / "codebook" / "FSD2961_eng.merged.en_fi.xml"
)
MONOREPO_NES_XML = Path(__file__).resolve().parents[2] / "ddi-toolkit" / "tests" / "data" / "codebook" / "NES1948.xml"

_SAMPLE_DDIC_XML = """<?xml version="1.0" encoding="UTF-8"?>
<codeBook xmlns="ddi:codebook:2_5" version="2.5" ID="STUDY_SAMPLE_1">
  <stdyDscr>
    <citation>
      <titlStmt>
        <titl xml:lang="en">European Attitude Mini Survey</titl>
        <titl xml:lang="fr">Mini Enquête Attitudes Européennes</titl>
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


def test_detect_flavor_ddi_codebook(tmp_path: Path) -> None:
    xml_path = tmp_path / "study.ddi.xml"
    xml_path.write_text(_SAMPLE_DDIC_XML, encoding="utf-8")
    assert detect_flavor(xml_path) == MetadataFlavor.DDI_CODEBOOK


def test_ddi_seeder_deduplication_qa_and_sidecars(tmp_path: Path) -> None:
    xml_path = tmp_path / "study.ddi.xml"
    xml_path.write_text(_SAMPLE_DDIC_XML, encoding="utf-8")
    out_path = tmp_path / "study.fair.json"

    options = SeedingOptions(
        agency="fr.cdsp",
        version="1.2.0",
        stats_format=StatsExportFormat.BOTH,
        qa_profile="recommended",
    )
    schema, report = seed_schema(xml_path, out_path, options)

    assert out_path.is_file()
    assert report.flavor == MetadataFlavor.DDI_CODEBOOK.value
    assert report.agency == "fr.cdsp"
    assert report.version == "1.2.0"
    assert report.total_variables == 4

    # All CodeLists extracted (Yes/No/DK deduplicated 2 -> 1, plus single-use Region = 2 total)
    assert report.raw_codelist_count == 3
    assert report.deduplicated_codelist_count == 2
    assert report.codelist_duplicates_removed == 1

    # Question deduplication: q1 and q2 share the identical question -> 2 raw -> 1 deduplicated
    assert report.raw_question_count == 2
    assert report.deduplicated_question_count == 1
    assert report.question_duplicates_removed == 1

    # Check $defs and variable refs
    assert schema.defs is not None
    props = schema.properties or {}
    assert set(props.keys()) == {"q1", "q2", "region", "age"}

    # q1 and q2 have both CodeList and QuestionItem -> allOf with two $refs
    assert props["q1"].all_of is not None
    assert props["q2"].all_of is not None
    q1_refs = {sub.ref for sub in props["q1"].all_of if sub.ref}
    q2_refs = {sub.ref for sub in props["q2"].all_of if sub.ref}
    assert q1_refs == q2_refs
    assert len(q1_refs) == 2

    # Single-use CodeList (region) is ALSO extracted to $defs and referenced via $ref
    assert props["region"].ref is not None
    region_def_key = props["region"].ref.removeprefix("#/$defs/")
    assert region_def_key in schema.defs
    assert props["region"].enum is None

    # Sentinel flag check on "9" in q1's CodeList
    cl_ref = next(r for r in q1_refs if not r.removeprefix("#/$defs/").startswith("Q_"))
    cl_def = schema.defs[cl_ref.removeprefix("#/$defs/")]
    assert cl_def.one_of is not None
    sentinels = [item for item in cl_def.one_of if item.fair_sentinel is True]
    assert [item.const for item in sentinels] == ["9"]

    # Variable group mapped to fair:classification, multilingual fair:label preserved
    assert props["q1"].fair_classification == "Political Attitudes"
    assert props["q1"].fair_label == {"en": "Trust in Parliament", "fr": "Confiance dans le parlement"}

    # Numeric bounds and measurement scale inferred cleanly, without raw sumStat embedded in JSON
    assert props["age"].type in ("integer", "number")
    assert props["age"].minimum == 18.0
    assert props["age"].maximum == 99.0
    assert "mean" not in props["age"].to_dict() if hasattr(props["age"], "to_dict") else True
    serialized = out_path.read_text(encoding="utf-8")
    assert '"45.2"' not in serialized
    assert "45.2" not in serialized

    # Polars exported both CSV and Parquet sidecars for stats and frequencies
    stats_csv = tmp_path / "study.stats.csv"
    stats_pq = tmp_path / "study.stats.parquet"
    freq_csv = tmp_path / "study.freq.csv"
    freq_pq = tmp_path / "study.freq.parquet"
    assert stats_csv.is_file()
    assert stats_pq.is_file()
    assert freq_csv.is_file()
    assert freq_pq.is_file()

    stats_df = pl.read_parquet(stats_pq)
    assert stats_df.height == 3
    assert set(stats_df["stat_type"].to_list()) == {"mean", "min", "max"}

    freq_df = pl.read_csv(freq_csv)
    assert freq_df.height == 3
    assert set(freq_df["variable"].to_list()) == {"q1"}

    # Root links contain sidecars and datafile
    links = schema.links or []
    hrefs = {lnk.href for lnk in links}
    assert {"study.stats.csv", "study.stats.parquet", "study.freq.csv", "study.freq.parquet"} <= hrefs
    assert "survey_data.csv" in hrefs

    # QA quality profile stored in fair:quality
    assert schema.fair_quality is not None
    assert len(schema.fair_quality) == 1
    qa_entry = schema.fair_quality[0]
    assert qa_entry["profileId"] == "recommended"
    assert "grade" in qa_entry
    assert "overallScore" in qa_entry
    assert report.qa_grade == qa_entry["grade"]

    # Report serialization formats
    report_dict = report.to_dict()
    assert json.loads(report.to_json()) == report_dict
    md = report.to_markdown()
    assert "# FAIR Schema Seeding Report" in md
    assert "CodeLists" in md
    assert "Quality Assessment" in md


def test_ddi_seeder_no_dedup_and_no_qa(tmp_path: Path) -> None:
    xml_path = tmp_path / "study.xml"
    xml_path.write_text(_SAMPLE_DDIC_XML, encoding="utf-8")

    seeder = DdiCodebookSeeder(
        SeedingOptions(
            deduplicate=False,
            harmonize_questions=False,
            stats_format=StatsExportFormat.NONE,
            qa_profile="none",
            id_strategy=IdStrategy.RANDOM,
        )
    )
    schema, report = seeder.seed(xml_path, output_path=tmp_path / "out.fair.json")

    assert report.codelist_duplicates_removed == 0
    assert report.deduplicated_codelist_count == 3
    assert report.question_duplicates_removed == 0
    assert report.deduplicated_question_count == 2
    assert schema.fair_quality is None
    assert not (tmp_path / "out.stats.csv").exists()
    assert schema.id is not None
    assert schema.id.startswith("urn:ddi:")


@pytest.mark.skipif(not MONOREPO_FSD_XML.is_file(), reason="FSD2961 multilingual fixture not present")
def test_ddi_seeder_multilingual_fsd_fixture(tmp_path: Path) -> None:
    out_path = tmp_path / "FSD2961.fair.json"
    schema, report = seed_schema(
        MONOREPO_FSD_XML,
        out_path,
        SeedingOptions(stats_format=StatsExportFormat.NONE),
    )

    loaded = DatasetSchema.from_file(out_path)
    assert loaded.fair_label is not None
    assert isinstance(loaded.fair_label, dict)
    assert "en" in loaded.fair_label
    assert "fi" in loaded.fair_label
    assert schema.fair_quality is not None
    assert report.qa_grade is not None


@pytest.mark.skipif(not MONOREPO_NES_XML.is_file(), reason="NES1948 fixture not present")
def test_ddi_seeder_nes1948_variables_fixture(tmp_path: Path) -> None:
    out_path = tmp_path / "NES1948.fair.json"
    schema, report = seed_schema(
        MONOREPO_NES_XML,
        out_path,
        SeedingOptions(stats_format=StatsExportFormat.PARQUET),
    )

    assert report.total_variables > 5
    assert report.deduplicated_codelist_count >= 1
    assert schema.fair_quality is not None
