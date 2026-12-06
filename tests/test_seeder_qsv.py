"""Unit and integration tests for QSV metadata seeding and multi-source enrichment."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from dartfx.fairschema.models import DatasetSchema
from dartfx.fairschema.seeders import (
    MergeStrategy,
    MetadataFlavor,
    QsvSeeder,
    SeedingOptions,
    StatsExportFormat,
    detect_flavor,
    seed_schema,
)

MONOREPO_SDC_DIR = Path(__file__).resolve().parents[2] / "qsv-toolkit" / "tests" / "data" / "sdc"


def _create_qsv_bundle(target_dir: Path, stem: str = "survey_data") -> dict[str, Path]:
    csv_path = target_dir / f"{stem}.csv"
    csv_path.write_text(
        "q1,q2,rating,score,created_at\nactive,active,1,12.5,2024-01-10\ninactive,NA,99,,2024-02-15\n",
        encoding="utf-8",
    )

    schema_path = target_dir / f"{stem}.csv.schema.json"
    schema_payload = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "Sample QSV Dataset",
        "description": "Synthesized QSV schema bundle for unit tests.",
        "type": "object",
        "properties": {
            "q1": {"type": ["string", "null"], "enum": ["active", "inactive", "NA"]},
            "q2": {"type": ["string", "null"], "enum": ["active", "inactive", "NA"]},
            "rating": {"type": "integer", "enum": [1, 2, 3, 99]},
            "score": {"type": ["number", "null"]},
            "created_at": {"type": "string"},
        },
        "required": ["q1", "rating", "created_at"],
    }
    schema_path.write_text(json.dumps(schema_payload, indent=2), encoding="utf-8")

    pschema_path = target_dir / f"{stem}.csv.pschema.json"
    pschema_path.write_text(
        json.dumps(
            {
                "fields": {
                    "q1": "String",
                    "q2": "String",
                    "rating": "Int64",
                    "score": "Float64",
                    "created_at": "Date",
                }
            }
        ),
        encoding="utf-8",
    )

    stats_path = target_dir / f"{stem}.stats.csv.data.jsonl"
    stats_lines = [
        {"field": "q1", "type": "String", "nullcount": 0, "cardinality": 2, "min_length": 6, "max_length": 8},
        {"field": "q2", "type": "String", "nullcount": 1, "cardinality": 2, "min_length": 2, "max_length": 8},
        {
            "field": "rating",
            "type": "Integer",
            "min": "1",
            "max": "99",
            "mean": 50.0,
            "nullcount": 0,
            "cardinality": 2,
        },
        {
            "field": "score",
            "type": "Float",
            "min": "12.5",
            "max": "87.5",
            "mean": 50.0,
            "nullcount": 5,
            "cardinality": 10,
        },
        {
            "field": "created_at",
            "type": "Date",
            "min": "2024-01-10",
            "max": "2024-02-15",
            "nullcount": 0,
            "cardinality": 2,
        },
    ]
    stats_path.write_text("\n".join(json.dumps(row) for row in stats_lines) + "\n", encoding="utf-8")

    freq_path = target_dir / f"{stem}.freq.csv.data.jsonl"
    freq_lines = [
        {"arg_input": f"{stem}.csv", "record_count": 100, "column_count": 5},
        {
            "field": "rating",
            "cardinality": 4,
            "frequencies": [
                {"value": "1", "count": 40, "percentage": 40.0},
                {"value": "2", "count": 30, "percentage": 30.0},
                {"value": "3", "count": 25, "percentage": 25.0},
                {"value": "99", "count": 5, "percentage": 5.0},
            ],
        },
    ]
    freq_path.write_text("\n".join(json.dumps(row) for row in freq_lines) + "\n", encoding="utf-8")

    return {
        "csv": csv_path,
        "schema": schema_path,
        "pschema": pschema_path,
        "stats": stats_path,
        "freq": freq_path,
    }


def test_detect_flavor_qsv_artifacts(tmp_path: Path) -> None:
    files = _create_qsv_bundle(tmp_path)
    assert detect_flavor(files["csv"]) == MetadataFlavor.QSV
    assert detect_flavor(files["schema"]) == MetadataFlavor.QSV
    assert detect_flavor(files["pschema"]) == MetadataFlavor.QSV
    assert detect_flavor(files["stats"]) == MetadataFlavor.QSV
    assert detect_flavor(files["freq"]) == MetadataFlavor.QSV
    assert detect_flavor(tmp_path) == MetadataFlavor.QSV


def test_qsv_seeder_extracts_codelists_infers_types_and_never_creates_stats(tmp_path: Path) -> None:
    files = _create_qsv_bundle(tmp_path)
    out_path = tmp_path / "survey_data.fair.json"

    before_files = {p.name for p in tmp_path.iterdir()}

    schema, report = seed_schema(
        files["schema"],
        out_path,
        SeedingOptions(agency="fr.cdsp", version="1.0.0"),
    )

    after_files = {p.name for p in tmp_path.iterdir()}
    # Only the target .fair.json should be newly created (never new stats/freq files)
    assert after_files - before_files == {"survey_data.fair.json"}

    assert report.flavor == MetadataFlavor.QSV.value
    assert report.total_variables == 5
    # q1, q2 share identical enum (deduped 2 -> 1); rating is single-use enum (still extracted!) => 3 raw, 2 defs
    assert report.raw_codelist_count == 3
    assert report.deduplicated_codelist_count == 2
    assert report.codelist_duplicates_removed == 1

    assert schema.defs is not None
    props = schema.properties or {}
    assert props["q1"].ref is not None
    assert props["q1"].ref == props["q2"].ref
    assert props["rating"].ref is not None
    assert props["q1"].enum is None
    assert props["rating"].enum is None

    # Sentinel tagging check inside $defs
    q1_def_key = props["q1"].ref.removeprefix("#/$defs/")
    q1_one_of = schema.defs[q1_def_key].one_of or []
    assert [item.const for item in q1_one_of if item.fair_sentinel is True] == ["NA"]

    rating_def_key = props["rating"].ref.removeprefix("#/$defs/")
    rating_one_of = schema.defs[rating_def_key].one_of or []
    assert [item.const for item in rating_one_of if item.fair_sentinel is True] == [99]

    # Empirical bounds & nullability & measurement scale inferred without embedding raw stats
    assert props["score"].type == ["number", "null"]
    assert props["score"].minimum == 12.5
    assert props["score"].maximum == 87.5
    assert props["score"].fair_measurement_scale == "ratio"

    assert props["created_at"].type == "string"
    assert props["created_at"].format == "date"
    assert props["created_at"].fair_measurement_scale == "interval"

    assert schema.fair_quality is not None
    assert report.qa_profile == "recommended"
    assert report.qa_grade is not None
    serialized = out_path.read_text(encoding="utf-8")
    assert '"nullcount"' not in serialized

    # Verify qa_profile="none" skips QA stamping
    no_qa_out = tmp_path / "survey_no_qa.fair.json"
    no_qa_schema, no_qa_report = seed_schema(
        files["schema"],
        no_qa_out,
        SeedingOptions(agency="fr.cdsp", version="1.0.0", qa_profile="none"),
    )
    assert no_qa_schema.fair_quality is None
    assert no_qa_report.qa_grade is None
    no_qa_out.unlink()

    # Links point to existing CSV, schema, pschema, stats JSONL, freq JSONL
    links = schema.links or []
    rels_and_hrefs = {(lnk.rel, lnk.href) for lnk in links}
    assert ("datafile", "survey_data.csv") in rels_and_hrefs
    assert ("statistics", "survey_data.stats.csv.data.jsonl") in rels_and_hrefs
    assert ("frequencies", "survey_data.freq.csv.data.jsonl") in rels_and_hrefs


def test_qsv_then_ddi_enrichment_and_strict_conflict(tmp_path: Path) -> None:
    files = _create_qsv_bundle(tmp_path, stem="combo")
    xml_path = tmp_path / "combo.xml"
    xml_path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<codeBook xmlns="ddi:codebook:2_5" version="2.5" ID="COMBO_1">
  <stdyDscr>
    <citation>
      <titlStmt>
        <titl xml:lang="en">Combo Empirical Study</titl>
        <titl xml:lang="fr">Étude Empirique Combo</titl>
        <IDNo agency="fr.cdsp">COMBO_1</IDNo>
      </titlStmt>
    </citation>
  </stdyDscr>
  <dataDscr>
    <var ID="V_RATING" name="rating" intrvl="discrete">
      <labl xml:lang="en">Satisfaction Rating</labl>
      <labl xml:lang="fr">Note de satisfaction</labl>
      <qstn><qstnLit xml:lang="en">How satisfied are you?</qstnLit></qstn>
      <catgry><catValu>1</catValu><labl>Low</labl></catgry>
      <catgry><catValu>2</catValu><labl>Medium</labl></catgry>
      <catgry><catValu>3</catValu><labl>High</labl></catgry>
      <catgry missing="Y"><catValu>99</catValu><labl>Refused</labl></catgry>
      <varFormat type="numeric"/>
    </var>
    <var ID="V_EXTRA" name="ddi_only_var" intrvl="contin">
      <labl xml:lang="en">DDI Only Variable</labl>
      <varFormat type="numeric"/>
    </var>
  </dataDscr>
</codeBook>
""",
        encoding="utf-8",
    )

    out_path = tmp_path / "combo.fair.json"

    # Step 1: Seed from QSV
    _, r1 = seed_schema(files["schema"], out_path)
    assert r1.enriched_existing is False

    # Step 2: Enrich the SAME .fair.json from DDI-Codebook
    merged_schema, r2 = seed_schema(
        xml_path,
        out_path,
        SeedingOptions(
            strategy=MergeStrategy.ENRICH,
            stats_format=StatsExportFormat.NONE,
            qa_profile="recommended",
        ),
    )
    assert r2.enriched_existing is True
    assert r2.variables_added == 1  # ddi_only_var
    assert r2.variables_updated == 1  # rating
    assert r2.total_variables == 6

    props = merged_schema.properties or {}
    # Preserved QSV columns remain intact
    assert "score" in props
    assert props["score"].minimum == 12.5
    # Enriched 'rating' gains bilingual fair:label and Question $defs ref while preserving QSV type & CodeList ref
    assert props["rating"].fair_label == {"en": "Satisfaction Rating", "fr": "Note de satisfaction"}
    assert merged_schema.fair_quality is not None

    # Link list contains QSV sidecar links preserved across merge
    hrefs = {lnk.href for lnk in (merged_schema.links or [])}
    assert "combo.stats.csv.data.jsonl" in hrefs
    assert "combo.csv" in hrefs

    # Test strict conflict detection when incoming DDI type disagrees with existing QSV type
    conflict_xml = tmp_path / "conflict.xml"
    conflict_xml.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<codeBook xmlns="ddi:codebook:2_5" version="2.5">
  <stdyDscr><citation><titlStmt><titl>Conflict Test</titl></titlStmt></citation></stdyDscr>
  <dataDscr>
    <var ID="V_SCORE" name="score" intrvl="discrete">
      <labl>Score as Text</labl>
      <varFormat type="character"/>
    </var>
  </dataDscr>
</codeBook>
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Type conflict"):
        seed_schema(
            conflict_xml,
            out_path,
            SeedingOptions(
                strategy=MergeStrategy.STRICT,
                stats_format=StatsExportFormat.NONE,
                qa_profile="none",
            ),
        )


def test_qsv_seeder_missing_sidecars_error(tmp_path: Path) -> None:
    bare_csv = tmp_path / "bare.csv"
    bare_csv.write_text("a,b\n1,2\n", encoding="utf-8")
    seeder = QsvSeeder(SeedingOptions(run_qsv=False))
    with pytest.raises(FileNotFoundError, match="No QSV metadata sidecars"):
        seeder.seed(bare_csv, output_path=tmp_path / "bare.fair.json")


@pytest.mark.skipif(not MONOREPO_SDC_DIR.is_dir(), reason="QSV sdc_test fixtures not present")
def test_qsv_seeder_real_sdc_bundle(tmp_path: Path) -> None:
    work_dir = tmp_path / "sdc"
    shutil.copytree(MONOREPO_SDC_DIR, work_dir)
    before = {p.name for p in work_dir.iterdir()}

    out_path = work_dir / "sdc_test.fair.json"
    schema, report = seed_schema(work_dir / "sdc_test.csv.schema.json", out_path)
    after = {p.name for p in work_dir.iterdir()}

    assert after - before == {"sdc_test.fair.json"}
    assert report.total_variables > 0
    assert (schema.properties or {}) != {}
    reloaded = DatasetSchema.from_file(out_path)
    assert reloaded.id is not None
