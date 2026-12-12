"""Tests for two-level FAIR Schema validation, profile QA evaluation, codelist harmonization, and CLI."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from dartfx.fairschema.cli import app
from dartfx.fairschema.models import DatasetSchema
from dartfx.fairschema.qa import (
    QAProfileId,
    evaluate_fair_schema,
    find_duplicate_inline_codelists,
    harmonize_inline_codelists,
    list_builtin_qa_profiles,
    validate_level1_schema,
)

runner = CliRunner()


def _rich_fair_schema() -> dict[str, object]:
    return {
        "$schema": "https://highvaluedata.net/fair-data-schema/dev",
        "$id": "https://example.org/schemas/wellbeing-2024",
        "title": "Wellbeing Microdata 2024",
        "description": "National wellbeing survey microdata.",
        "fair:resourceType": "dataset",
        "fair:version": "1.0.0",
        "fair:license": "CC-BY-4.0",
        "fair:licenseRef": "https://spdx.org/licenses/CC-BY-4.0",
        "fair:contributors": [
            {
                "name": "National Data Institute",
                "type": "Organization",
                "role": "DataCollector",
                "contributorRef": "https://ror.org/012345678",
                "roleRef": "https://highvaluedata.net/fair-data-schema/cv/contributor-roles-v1#DataCollector",
            }
        ],
        "fair:unitType": "Person",
        "fair:universe": "Resident adults 18+",
        "fair:temporalCoverage": {"start": "2024-01-01", "end": "2024-12-31"},
        "fair:spatialCoverage": "Belgium",
        "links": [
            {
                "href": "https://example.org/data/wellbeing.parquet",
                "rel": "enclosure",
                "targetMediaType": "application/vnd.apache.parquet",
                "fair:checksum": {
                    "algorithm": "SHA256",
                    "value": "a" * 64,
                },
            }
        ],
        "$defs": {
            "YesNoDomain": {
                "title": "Yes/No with explicit sentinel",
                "type": "integer",
                "oneOf": [
                    {"const": 1, "title": "Yes"},
                    {"const": 2, "title": "No"},
                    {"const": 99, "title": "Refused", "fair:sentinel": True},
                ],
            }
        },
        "type": "object",
        "properties": {
            "age": {
                "title": "Respondent Age",
                "description": "Age in completed years.",
                "type": "integer",
                "minimum": 18,
                "fair:measurementUnit": "years",
                "fair:concept": "Age",
                "fair:conceptRef": "https://www.wikidata.org/wiki/Q185836",
            },
            "satisfied": {
                "title": "Life Satisfaction Binary",
                "description": "Whether respondent reports overall satisfaction.",
                "$ref": "#/$defs/YesNoDomain",
                "fair:concept": "Satisfaction",
            },
        },
    }


def test_level1_validation_catches_schema_strict_and_pointer_errors() -> None:
    valid = _rich_fair_schema()
    s_errs, k_errs, p_errs = validate_level1_schema(valid, strict=True)
    assert s_errs == []
    assert k_errs == []
    assert p_errs == []

    # Invalid Draft 2020-12 type + unknown fair: key + broken internal pointer
    broken = {
        "$schema": "https://highvaluedata.net/fair-data-schema/dev",
        "title": "Broken",
        "fair:unknownKeyword": "oops",
        "type": "object",
        "properties": {
            "bad_var": {
                "type": "not-a-json-type",
                "fair:variableRef": "#/$defs/DOES_NOT_EXIST",
            }
        },
    }
    s_errs, k_errs, p_errs = validate_level1_schema(broken, strict=True)
    assert len(s_errs) >= 1
    assert len(k_errs) == 1
    assert "fair:unknownKeyword" in k_errs[0]
    assert len(p_errs) == 1
    assert "#/$defs/DOES_NOT_EXIST" in p_errs[0]

    # Non-strict mode skips unknown fair: keywords
    _, k_errs_nonstrict, _ = validate_level1_schema(broken, strict=False)
    assert k_errs_nonstrict == []


def test_level2_profiles_and_stamp_quality() -> None:
    profiles = list_builtin_qa_profiles()
    profile_ids = {p.profile.id for p in profiles}
    assert {"recommended", "cdif", "ai-ready", "schema"} <= profile_ids

    rich_schema = DatasetSchema.from_dict(_rich_fair_schema())
    for prof in (QAProfileId.RECOMMENDED, QAProfileId.CDIF, QAProfileId.AI_READY):
        rep = evaluate_fair_schema(rich_schema, profile=prof.value, stamp_quality=True)
        assert rep.valid is True
        assert rep.quality is not None
        assert rep.quality.grade == "A"
        assert rep.quality.overall_score >= 90.0

    # Stamping multiple profiles keeps one entry per profileId without duplicates
    assert rich_schema.fair_quality is not None
    assert len(rich_schema.fair_quality) == 3
    evaluate_fair_schema(rich_schema, profile="recommended", stamp_quality=True)
    assert len(rich_schema.fair_quality) == 3

    # Minimal incomplete schema receives actionable findings with JSON Pointers
    sparse = {
        "$schema": "https://highvaluedata.net/fair-data-schema/dev",
        "type": "object",
        "properties": {
            "v1": {"type": "integer", "enum": [1, 2, 99]},
            "v2": {"type": "integer", "enum": [1, 2, 99]},
            "v3": {"type": "number"},
        },
    }
    sparse_rep = evaluate_fair_schema(sparse, profile="cdif")
    assert sparse_rep.valid is True
    assert sparse_rep.quality is not None
    assert sparse_rep.quality.grade in {"D", "F"}
    rule_ids = {f.rule_id for f in sparse_rep.quality.findings}
    assert "cdif.required_id" in rule_ids
    assert "cdif.required_license" in rule_ids
    assert "cdif.coded_sentinel" in rule_ids
    assert "cdif.duplicate_inline_enums" in rule_ids
    assert "# FAIR Schema Validation & QA Report" in sparse_rep.to_markdown()


def test_nested_data_product_qa_and_codelist_harmonization() -> None:
    nested = {
        "$schema": "https://highvaluedata.net/fair-data-schema/dev",
        "title": "Nested Census",
        "type": "object",
        "properties": {
            "persons": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "q_a": {"type": "integer", "enum": [1, 2, 99]},
                        "q_b": {"type": "integer", "enum": [1, 2, 99]},
                    },
                },
            }
        },
    }
    dups = find_duplicate_inline_codelists(nested, min_occurrences=2)
    assert len(dups) == 1
    assert set(dups[0].variable_paths) == {
        "#/properties/persons/items/properties/q_a",
        "#/properties/persons/items/properties/q_b",
    }

    harmonized, extracted = harmonize_inline_codelists(nested, min_occurrences=2)
    assert extracted == 1
    assert harmonized.defs is not None
    def_key = next(iter(harmonized.defs.keys()))
    def_node = harmonized.defs[def_key]
    assert def_node.one_of is not None
    # Sentinel 99 should be automatically flagged as fair:sentinel: True
    assert any(item.const == 99 and item.fair_sentinel is True for item in def_node.one_of)

    persons_props = harmonized.properties["persons"].items.properties  # type: ignore[union-attr]
    assert persons_props["q_a"].ref == f"#/$defs/{def_key}"
    assert persons_props["q_b"].ref == f"#/$defs/{def_key}"


def test_cli_qa_command(tmp_path: Path) -> None:
    schema_path = tmp_path / "wellbeing.fair.json"
    schema_path.write_text(json.dumps(_rich_fair_schema(), indent=2), encoding="utf-8")

    res = runner.invoke(
        app,
        ["qa", str(schema_path), "--profile", "cdif", "--update-schema", "--report", "all"],
    )
    assert res.exit_code == 0, res.stdout + res.stderr
    assert "FAIR Schema Two-Level QA" in res.stdout
    assert (tmp_path / "wellbeing.fair.qa.md").is_file()
    assert (tmp_path / "wellbeing.fair.qa.json").is_file()

    reloaded = DatasetSchema.from_file(schema_path)
    assert reloaded.fair_quality is not None
    assert reloaded.fair_quality[0]["profileId"] == "cdif"

    # Broken schema exits non-zero
    bad_path = tmp_path / "bad.fair.json"
    bad_path.write_text(json.dumps({"fair:badKey": 1, "$ref": "#/$defs/Missing"}), encoding="utf-8")
    res_bad = runner.invoke(app, ["qa", str(bad_path)])
    assert res_bad.exit_code == 1


def test_export_crosswalk_readiness_profiles(tmp_path: Path) -> None:
    profiles = list_builtin_qa_profiles()
    profile_ids = {p.profile.id for p in profiles}
    assert {"ddi-c", "ddi-l", "ddi-cdi", "croissant", "dcat"} <= profile_ids

    # Rich schema with DDI URN + SemVer + links passes all export readiness profiles with Grade A
    rich = _rich_fair_schema()
    rich["$id"] = "urn:ddi:org.example:wellbeing_2024:1.0.0"
    rich["fair:structureType"] = "wide"
    rich_schema = DatasetSchema.from_dict(rich)

    for prof in (
        QAProfileId.DDI_C,
        QAProfileId.DDI_L,
        QAProfileId.DDI_CDI,
        QAProfileId.CROISSANT,
        QAProfileId.DCAT,
    ):
        rep = evaluate_fair_schema(rich_schema, profile=prof.value)
        assert rep.valid is True
        assert rep.quality is not None
        assert rep.quality.grade == "A", f"{prof.value} got {rep.quality.grade}: {rep.quality.findings}"

    # Schema missing DDI URN, SemVer, and distribution links triggers targeted export readiness findings
    incomplete = {
        "$schema": "https://highvaluedata.net/fair-data-schema/dev",
        "$id": "local-relative-id",
        "title": "Incomplete Export Schema",
        "fair:version": "v1",
        "type": "object",
        "properties": {
            "x": {"type": "number"},
        },
    }

    ddil_rep = evaluate_fair_schema(incomplete, profile="ddi-l")
    assert ddil_rep.quality is not None
    ddil_rules = {f.rule_id for f in ddil_rep.quality.findings}
    assert "ddil.ddi_urn" in ddil_rules
    assert "ddil.semver" in ddil_rules
    assert "ddil.var_label_100" in ddil_rules

    ddicdi_rep = evaluate_fair_schema(incomplete, profile="ddi-cdi")
    assert ddicdi_rep.quality is not None
    ddicdi_rules = {f.rule_id for f in ddicdi_rep.quality.findings}
    assert "ddicdi.valid_id" in ddicdi_rules
    assert "ddicdi.ddi_urn" in ddicdi_rules
    assert "ddicdi.numeric_unit" in ddicdi_rules

    croissant_rep = evaluate_fair_schema(incomplete, profile="croissant")
    assert croissant_rep.quality is not None
    croissant_rules = {f.rule_id for f in croissant_rep.quality.findings}
    assert "croissant.required_description" in croissant_rules
    assert "croissant.required_license" in croissant_rules
    assert "croissant.links_distribution" in croissant_rules

    dcat_rep = evaluate_fair_schema(incomplete, profile="dcat")
    assert dcat_rep.quality is not None
    dcat_rules = {f.rule_id for f in dcat_rep.quality.findings}
    assert "dcat.valid_id" in dcat_rules
    assert "dcat.required_publisher" in dcat_rules
    assert "dcat.links_distribution" in dcat_rules

    # Verify CLI qa command accepts new export profile
    schema_path = tmp_path / "incomplete.fair.json"
    schema_path.write_text(json.dumps(incomplete, indent=2), encoding="utf-8")
    res_cli = runner.invoke(app, ["qa", str(schema_path), "--profile", "ddi-l"])
    assert res_cli.exit_code == 0, res_cli.stdout + res_cli.stderr
    assert "ddi-l" in res_cli.stdout


def test_validate_fairschema_unified_report() -> None:
    from dartfx.fairschema.qa import validate_fairschema
    from dartfx.utils.validation import ValidationReport

    report = validate_fairschema(_rich_fair_schema(), profile="recommended")
    assert isinstance(report, ValidationReport)
    assert report.spec == "fairschema@1.0"
    assert report.profile == "recommended"
    assert report.summary.valid is True
    assert report.summary.score is not None
    assert report.summary.grade in {"A", "B", "C", "D", "F"}
    assert "Validation Report" in report.to_markdown()

    # Schema-only mode skips profile rules
    schema_only = validate_fairschema(_rich_fair_schema(), include_profile=False)
    assert schema_only.summary.profile_conforms is None
    assert schema_only.summary.score is None

    # Invalid JSON string fails Level 1
    bad = validate_fairschema("{not valid json")
    assert bad.summary.valid is False
    assert bad.summary.errors_count == 1
