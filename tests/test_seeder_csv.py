"""Unit and integration tests for CSV metadata seeding via QSV profiling."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from dartfx.fairschema.seeders import (
    CsvSeeder,
    MetadataFlavor,
    SeedingOptions,
    create_seeder,
    detect_flavor,
    seed_schema,
)


def _write_sample_csv(target_dir: Path, stem: str = "person") -> Path:
    csv_path = target_dir / f"{stem}.csv"
    csv_path.write_text(
        "id,status,age,income\n1,active,30,50000.0\n2,inactive,45,75000.5\n3,active,28,\n",
        encoding="utf-8",
    )
    return csv_path


def _install_qsv_mocks(monkeypatch: pytest.MonkeyPatch, calls: list[tuple[str, dict[str, Any], str]]) -> None:
    """Patch ``dartfx.qsv.cmd`` classes to record invocations and emit realistic QSV artifacts."""
    import dartfx.qsv.cmd as qsv_cmd

    class FakeIndex:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

        def run(self, input_path: str) -> str:
            calls.append(("index", self.kwargs, input_path))
            Path(f"{input_path}.idx").write_bytes(b"IDX")
            return ""

    class FakeStats:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

        def run(self, input_path: str) -> str:
            calls.append(("stats", self.kwargs, input_path))
            p = Path(input_path)
            stem = p.stem
            stats_csv = p.parent / f"{stem}.stats.csv"
            stats_csv.write_text(
                "field,type,min,max,nullcount,cardinality\n"
                "id,Integer,1,3,0,3\n"
                "status,String,,,0,2\n"
                "age,Integer,28,45,0,3\n"
                "income,Float,50000.0,75000.5,1,2\n",
                encoding="utf-8",
            )
            stats_jsonl = p.parent / f"{stem}.stats.csv.data.jsonl"
            rows = [
                {"field": "id", "type": "Integer", "min": "1", "max": "3", "nullcount": 0, "cardinality": 3},
                {"field": "status", "type": "String", "nullcount": 0, "cardinality": 2},
                {"field": "age", "type": "Integer", "min": "28", "max": "45", "nullcount": 0, "cardinality": 3},
                {
                    "field": "income",
                    "type": "Float",
                    "min": "50000.0",
                    "max": "75000.5",
                    "nullcount": 1,
                    "cardinality": 2,
                },
            ]
            stats_jsonl.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            return ""

    class FakeMoarStats:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

        def run(self, input_path: str) -> str:
            calls.append(("moarstats", self.kwargs, input_path))
            return ""

    class FakeSchema:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

        def run(self, input_path: str) -> str:
            calls.append(("schema", self.kwargs, input_path))
            p = Path(input_path)
            schema_path = p.parent / f"{p.name}.schema.json"
            schema_payload = {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "title": p.stem,
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "status": {"type": "string", "enum": ["active", "inactive"]},
                    "age": {"type": "integer"},
                    "income": {"type": ["number", "null"]},
                },
                "required": ["id", "status", "age"],
            }
            schema_path.write_text(json.dumps(schema_payload, indent=2), encoding="utf-8")
            return ""

    class FakeFrequency:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

        def run(self, input_path: str) -> str:
            calls.append(("frequency", self.kwargs, input_path))
            out = self.kwargs.get("output")
            assert out is not None
            Path(out).write_text(
                "field,value,count,percentage\nstatus,active,2,66.67\nstatus,inactive,1,33.33\n",
                encoding="utf-8",
            )
            return ""

    monkeypatch.setattr(qsv_cmd, "Index", FakeIndex)
    monkeypatch.setattr(qsv_cmd, "Stats", FakeStats)
    monkeypatch.setattr(qsv_cmd, "MoarStats", FakeMoarStats)
    monkeypatch.setattr(qsv_cmd, "Schema", FakeSchema)
    monkeypatch.setattr(qsv_cmd, "Frequency", FakeFrequency)


def test_detect_flavor_standalone_csv_vs_qsv_bundle(tmp_path: Path) -> None:
    csv_path = _write_sample_csv(tmp_path)
    assert detect_flavor(csv_path) == MetadataFlavor.CSV
    assert detect_flavor(tmp_path) == MetadataFlavor.CSV

    # Once QSV artifacts exist alongside the CSV, auto-detection switches to QSV
    (tmp_path / "person.csv.schema.json").write_text('{"type": "object", "properties": {}}', encoding="utf-8")
    assert detect_flavor(csv_path) == MetadataFlavor.QSV
    assert detect_flavor(tmp_path) == MetadataFlavor.QSV


def test_csv_seeder_default_without_moarstats(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    csv_path = _write_sample_csv(tmp_path)
    calls: list[tuple[str, dict[str, Any], str]] = []
    _install_qsv_mocks(monkeypatch, calls)

    seeder = create_seeder(MetadataFlavor.CSV, SeedingOptions(agency="org.example", version="1.0.0"))
    assert isinstance(seeder, CsvSeeder)

    out_path = tmp_path / "person.fair.json"
    schema, report = seed_schema(csv_path, out_path, SeedingOptions(agency="org.example", version="1.0.0"))

    assert [name for name, _, _ in calls] == ["index", "stats", "schema", "frequency"]
    assert calls[1][1] == {
        "everything": True,
        "stats_jsonl": True,
        "infer_dates": True,
        "infer_boolean": True,
    }
    assert calls[3][1] == {
        "limit": 0,
        "unq_limit": 1,
        "output": str(tmp_path / "person.freq.csv"),
    }

    assert report.flavor == MetadataFlavor.CSV.value
    assert report.total_variables == 4
    assert report.deduplicated_codelist_count == 1
    assert schema.properties is not None
    assert schema.properties["status"].ref == "#/$defs/CL_status"
    assert schema.properties["income"].type == ["number", "null"]
    assert schema.properties["income"].minimum == 50000.0
    assert schema.properties["income"].maximum == 75000.5

    link_rels = {lnk.rel for lnk in (schema.links or [])}
    assert {"datafile", "statistics", "frequencies", "describedby"}.issubset(link_rels)
    assert not (tmp_path / "person.freqs.long.csv").exists()


def test_csv_seeder_with_moarstats_enabled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    csv_path = _write_sample_csv(tmp_path)
    calls: list[tuple[str, dict[str, Any], str]] = []
    _install_qsv_mocks(monkeypatch, calls)

    out_path = tmp_path / "person.fair.json"
    _schema, report = seed_schema(
        csv_path,
        out_path,
        SeedingOptions(flavor=MetadataFlavor.CSV, moarstats=True),
    )

    assert [name for name, _, _ in calls] == ["index", "stats", "moarstats", "schema", "frequency"]
    assert calls[2][1] == {"advanced": True}
    assert any("moarstats" in d for d in report.diagnostics)


def test_csv_seeder_validation_and_command_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seeder = CsvSeeder()

    with pytest.raises(FileNotFoundError):
        seeder.seed(tmp_path / "missing.csv")

    txt_path = tmp_path / "notes.txt"
    txt_path.write_text("hello", encoding="utf-8")
    with pytest.raises(ValueError, match="primary .csv"):
        seeder.seed(txt_path)

    csv_path = _write_sample_csv(tmp_path)
    import dartfx.qsv.cmd as qsv_cmd

    class FailingIndex:
        def run(self, input_path: str) -> str:
            raise subprocess.CalledProcessError(1, ["qsv", "index", input_path], stderr="boom")

    monkeypatch.setattr(qsv_cmd, "Index", FailingIndex)
    with pytest.raises(RuntimeError, match="qsv index.*boom"):
        seeder.seed(csv_path)
