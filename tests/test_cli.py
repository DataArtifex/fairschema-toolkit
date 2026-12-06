"""Tests for the ``dartfx-fairschema`` Typer CLI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from typer.testing import CliRunner

from dartfx.fairschema.__about__ import __version__
from dartfx.fairschema.cli import app
from dartfx.fairschema.models import DatasetSchema

runner = CliRunner()

_SIMPLE_DDI_XML = """<?xml version="1.0" encoding="UTF-8"?>
<codeBook xmlns="ddi:codebook:2_5" version="2.5" ID="CLI_STUDY">
  <stdyDscr>
    <citation>
      <titlStmt>
        <titl xml:lang="en">CLI DDI Study</titl>
        <IDNo agency="org.test">CLI_1</IDNo>
      </titlStmt>
    </citation>
  </stdyDscr>
  <dataDscr>
    <var ID="V1" name="vote" intrvl="discrete">
      <labl xml:lang="en">Voted Last Election</labl>
      <catgry><catValu>1</catValu><labl>Yes</labl><catStat type="freq">55</catStat></catgry>
      <catgry><catValu>2</catValu><labl>No</labl><catStat type="freq">45</catStat></catgry>
      <varFormat type="numeric"/>
    </var>
    <var ID="V2" name="age" intrvl="contin">
      <labl>Age</labl>
      <sumStat type="mean">39.5</sumStat>
      <varFormat type="numeric"/>
    </var>
  </dataDscr>
</codeBook>
"""

_SIMPLE_QSV_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "CLI QSV Study",
    "type": "object",
    "properties": {
        "vote": {"type": "integer", "enum": [1, 2]},
        "income": {"type": ["number", "null"], "minimum": 0, "maximum": 500000},
    },
    "required": ["vote"],
}


def test_cli_version_flags() -> None:
    res1 = runner.invoke(app, ["--version"])
    assert res1.exit_code == 0
    assert __version__ in res1.stdout

    res2 = runner.invoke(app, ["version"])
    assert res2.exit_code == 0
    assert __version__ in res2.stdout


def test_cli_seed_ddi_defaults_and_reports(tmp_path: Path) -> None:
    xml_path = tmp_path / "cli_study.xml"
    xml_path.write_text(_SIMPLE_DDI_XML, encoding="utf-8")

    # Default --output derives cli_study.fair.json next to input, --report md writes .fair.report.md
    res = runner.invoke(app, ["seed", str(xml_path)])
    assert res.exit_code == 0, res.stdout + res.stderr

    fair_path = tmp_path / "cli_study.fair.json"
    report_md = tmp_path / "cli_study.fair.report.md"
    stats_csv = tmp_path / "cli_study.stats.csv"
    freq_csv = tmp_path / "cli_study.freq.csv"

    assert fair_path.is_file()
    assert report_md.is_file()
    assert stats_csv.is_file()
    assert freq_csv.is_file()
    assert "# FAIR Schema Seeding Report" in report_md.read_text(encoding="utf-8")

    # Run again with explicit --output, --agency, --version, --stats-format both, --report all
    out_custom = tmp_path / "custom" / "study.fair.json"
    res2 = runner.invoke(
        app,
        [
            "seed",
            str(xml_path),
            "--output",
            str(out_custom),
            "--agency",
            "fr.cdsp",
            "--version",
            "2.0.0",
            "--stats-format",
            "both",
            "--report",
            "all",
        ],
    )
    assert res2.exit_code == 0, res2.stdout + res2.stderr
    assert out_custom.is_file()
    assert (tmp_path / "custom" / "study.fair.report.md").is_file()
    assert (tmp_path / "custom" / "study.fair.report.json").is_file()
    assert (tmp_path / "custom" / "study.stats.parquet").is_file()

    loaded = DatasetSchema.from_file(out_custom)
    assert loaded.fair_version == "2.0.0"
    assert loaded.id == "urn:ddi:fr.cdsp:CLI_STUDY-study:2.0.0"


def test_cli_seed_enriches_existing_output_and_inspect(tmp_path: Path) -> None:
    qsv_schema = tmp_path / "survey.csv.schema.json"
    qsv_schema.write_text(json.dumps(_SIMPLE_QSV_SCHEMA, indent=2), encoding="utf-8")
    ddi_xml = tmp_path / "survey.xml"
    ddi_xml.write_text(_SIMPLE_DDI_XML, encoding="utf-8")
    out_fair = tmp_path / "survey.fair.json"

    # Step 1: Seed from QSV
    res1 = runner.invoke(app, ["seed", str(qsv_schema), "-o", str(out_fair), "--report", "none"])
    assert res1.exit_code == 0, res1.stdout + res1.stderr

    # Step 2: Enrich SAME --output file from DDI-C
    res2 = runner.invoke(
        app,
        ["seed", str(ddi_xml), "-o", str(out_fair), "--stats-format", "none", "--report", "json"],
    )
    assert res2.exit_code == 0, res2.stdout + res2.stderr

    report_payload = json.loads((tmp_path / "survey.fair.report.json").read_text(encoding="utf-8"))
    assert report_payload["enriched_existing"] is True
    assert report_payload["total_variables"] == 3  # vote + income (QSV) + age (DDI)

    # Step 3: --fresh overwrites from scratch rather than enriching
    res3 = runner.invoke(
        app,
        ["seed", str(ddi_xml), "-o", str(out_fair), "--fresh", "--stats-format", "none", "--report", "none"],
    )
    assert res3.exit_code == 0, res3.stdout + res3.stderr
    fresh_schema = DatasetSchema.from_file(out_fair)
    assert set((fresh_schema.properties or {}).keys()) == {"vote", "age"}

    # Step 4: Inspect command
    res_inspect = runner.invoke(app, ["inspect", str(out_fair)])
    assert res_inspect.exit_code == 0, res_inspect.stdout + res_inspect.stderr
    assert "FAIR Data Schema Summary" in res_inspect.stdout
    assert "vote" in res_inspect.stdout


def test_cli_seed_missing_file_returns_nonzero() -> None:
    res = runner.invoke(app, ["seed", "/tmp/definitely_missing_fairschema_file.xml"])
    assert res.exit_code != 0


def test_cli_seed_csv_with_moarstats(tmp_path: Path, monkeypatch: Any) -> None:
    import dartfx.qsv.cmd as qsv_cmd

    csv_path = tmp_path / "person.csv"
    csv_path.write_text("id,status\n1,active\n2,inactive\n", encoding="utf-8")
    called: list[str] = []

    class FakeIndex:
        def run(self, input_path: str) -> str:
            called.append("index")
            Path(f"{input_path}.idx").write_bytes(b"IDX")
            return ""

    class FakeStats:
        def __init__(self, **kwargs: Any) -> None:
            _ = kwargs

        def run(self, input_path: str) -> str:
            called.append("stats")
            p = Path(input_path)
            (p.parent / f"{p.stem}.stats.csv.data.jsonl").write_text(
                '{"field": "id", "type": "Integer", "min": "1", "max": "2", "nullcount": 0, "cardinality": 2}\n'
                '{"field": "status", "type": "String", "nullcount": 0, "cardinality": 2}\n',
                encoding="utf-8",
            )
            return ""

    class FakeMoarStats:
        def __init__(self, **kwargs: Any) -> None:
            assert kwargs == {"advanced": True}

        def run(self, input_path: str) -> str:
            _ = input_path
            called.append("moarstats")
            return ""

    class FakeSchema:
        def run(self, input_path: str) -> str:
            called.append("schema")
            p = Path(input_path)
            (p.parent / f"{p.name}.schema.json").write_text(
                json.dumps(
                    {
                        "$schema": "https://json-schema.org/draft/2020-12/schema",
                        "type": "object",
                        "properties": {
                            "id": {"type": "integer"},
                            "status": {"type": "string", "enum": ["active", "inactive"]},
                        },
                        "required": ["id", "status"],
                    }
                ),
                encoding="utf-8",
            )
            return ""

    class FakeFrequency:
        def __init__(self, **kwargs: Any) -> None:
            self.output = kwargs["output"]

        def run(self, input_path: str) -> str:
            _ = input_path
            called.append("frequency")
            Path(self.output).write_text("field,value,count,percentage\nstatus,active,1,50.0\n", encoding="utf-8")
            return ""

    monkeypatch.setattr(qsv_cmd, "Index", FakeIndex)
    monkeypatch.setattr(qsv_cmd, "Stats", FakeStats)
    monkeypatch.setattr(qsv_cmd, "MoarStats", FakeMoarStats)
    monkeypatch.setattr(qsv_cmd, "Schema", FakeSchema)
    monkeypatch.setattr(qsv_cmd, "Frequency", FakeFrequency)

    res = runner.invoke(app, ["seed", str(csv_path), "--moarstats", "--report", "none"])
    assert res.exit_code == 0, res.stdout + res.stderr
    assert called == ["index", "stats", "moarstats", "schema", "frequency"]
    fair_path = tmp_path / "person.fair.json"
    assert fair_path.is_file()
    loaded = DatasetSchema.from_file(fair_path)
    assert set((loaded.properties or {}).keys()) == {"id", "status"}
