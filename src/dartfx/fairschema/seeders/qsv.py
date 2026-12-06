"""QSV metadata seeder powered by ``dartfx-qsv`` artifacts (schema, pschema, stats, frequencies)."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dartfx.fairschema.models import (
    DatasetSchema,
    JsonType,
    LinkDescriptionObject,
    SchemaNode,
)
from dartfx.fairschema.seeders.base import (
    BaseSeeder,
    MetadataFlavor,
    SeedingOptions,
    SeedingReport,
    make_urn,
    sanitize_identifier,
    strip_compound_stem,
)

_INT_LITERAL_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)$")
_SENTINEL_TEXT_TOKENS: frozenset[str] = frozenset(
    {
        "",
        "na",
        "n/a",
        "null",
        "none",
        "nan",
        "dk",
        "don't know",
        "dont know",
        "refused",
        "missing",
        "unknown",
        "skipped",
        "inapplicable",
        ".",
        "-",
    }
)
_SENTINEL_CODE_TOKENS: frozenset[str] = frozenset(
    {"-999", "-99", "-98", "-9", "-8", "-7", "99", "999", "9999", "99999"}
)


@dataclass
class _QsvBundlePaths:
    base_dir: Path
    stem: str
    data_path: Path | None = None
    schema_path: Path | None = None
    pschema_path: Path | None = None
    stats_jsonl_path: Path | None = None
    stats_csv_path: Path | None = None
    freq_jsonl_path: Path | None = None
    freq_csv_path: Path | None = None


def _first_existing(base_dir: Path, candidates: list[str]) -> Path | None:
    for name in candidates:
        p = base_dir / name
        if p.is_file():
            return p
    return None


def _discover_qsv_bundle(source_path: Path) -> _QsvBundlePaths:
    """Resolve sibling QSV data/schema/pschema/stats/frequency paths from an input path."""
    path = Path(source_path)
    if not path.exists():
        raise FileNotFoundError(f"QSV source path does not exist: '{path}'")

    if path.is_dir():
        schema_candidates = sorted(path.glob("*.schema.json"))
        pschema_candidates = sorted(path.glob("*.pschema.json"))
        data_candidates = sorted([*path.glob("*.csv"), *path.glob("*.tsv"), *path.glob("*.parquet")])
        # Avoid treating .stats.csv / .freq.csv as primary raw data if possible
        primary_data = [p for p in data_candidates if not p.name.lower().endswith((".stats.csv", ".freq.csv"))]
        anchor = (
            schema_candidates[0]
            if schema_candidates
            else (pschema_candidates[0] if pschema_candidates else (primary_data[0] if primary_data else None))
        )
        if anchor is None:
            if not data_candidates:
                raise FileNotFoundError(f"No QSV artifacts or CSV files found inside directory '{path}'.")
            anchor = data_candidates[0]
        base_dir = path
        stem = strip_compound_stem(anchor)
    else:
        base_dir = path.parent
        stem = strip_compound_stem(path)

    data_path = _first_existing(base_dir, [f"{stem}.csv", f"{stem}.tsv", f"{stem}.parquet"])
    schema_path = _first_existing(
        base_dir,
        [f"{stem}.csv.schema.json", f"{stem}.tsv.schema.json", f"{stem}.schema.json"],
    )
    pschema_path = _first_existing(
        base_dir,
        [f"{stem}.csv.pschema.json", f"{stem}.tsv.pschema.json", f"{stem}.pschema.json"],
    )
    stats_jsonl_path = _first_existing(
        base_dir,
        [
            f"{stem}.stats.csv.data.jsonl",
            f"{stem}.stats.tsv.data.jsonl",
            f"{stem}.stats.csv.jsonl",
            f"{stem}.stats.jsonl",
        ],
    )
    stats_csv_path = _first_existing(base_dir, [f"{stem}.stats.csv"])
    freq_jsonl_path = _first_existing(
        base_dir,
        [
            f"{stem}.freq.csv.data.jsonl",
            f"{stem}.freq.tsv.data.jsonl",
            f"{stem}.freq.csv.jsonl",
            f"{stem}.freq.jsonl",
        ],
    )
    freq_csv_path = _first_existing(base_dir, [f"{stem}.freq.csv", f"{stem}.freqs.csv"])

    # Honor explicit non-standard filename passed by caller
    if path.is_file():
        lower = path.name.lower()
        if lower.endswith(".pschema.json"):
            pschema_path = path
        elif lower.endswith(".schema.json"):
            schema_path = path
        elif ".stats." in lower and lower.endswith(".jsonl"):
            stats_jsonl_path = path
        elif lower.endswith(".stats.csv"):
            stats_csv_path = path
        elif ".freq." in lower and lower.endswith(".jsonl"):
            freq_jsonl_path = path
        elif lower.endswith((".freq.csv", ".freqs.csv")):
            freq_csv_path = path
        elif path.suffix.lower() in {".csv", ".tsv", ".parquet"}:
            data_path = path

    return _QsvBundlePaths(
        base_dir=base_dir,
        stem=stem,
        data_path=data_path,
        schema_path=schema_path,
        pschema_path=pschema_path,
        stats_jsonl_path=stats_jsonl_path,
        stats_csv_path=stats_csv_path,
        freq_jsonl_path=freq_jsonl_path,
        freq_csv_path=freq_csv_path,
    )


def _is_sentinel_value(value: Any) -> bool:
    """Detect common missing-value / sentinel markers in QSV categories."""
    if value is None:
        return True
    s = str(value).strip()
    if s.lower() in _SENTINEL_TEXT_TOKENS:
        return True
    return s in _SENTINEL_CODE_TOKENS


def _normalize_qsv_type(raw_type: str | list[str] | None) -> tuple[JsonType | None, bool]:
    """Normalize a QSV schema or stats/Polars type string into `(base_json_type, is_nullable)`."""
    if raw_type is None:
        return None, False

    items = [raw_type] if isinstance(raw_type, str) else list(raw_type)
    nullable = any(str(t).lower() == "null" for t in items)
    non_null = [str(t) for t in items if str(t).lower() != "null"]
    if not non_null:
        return None, nullable

    first = non_null[0].strip().lower()
    if first in {"integer", "int", "int8", "int16", "int32", "int64", "uint8", "uint16", "uint32", "uint64"}:
        return "integer", nullable
    if first in {"number", "float", "float32", "float64", "decimal"} or first.startswith("decimal"):
        return "number", nullable
    if first in {"boolean", "bool"}:
        return "boolean", nullable
    if first in {"array", "list"}:
        return "array", nullable
    if first in {"object", "struct"}:
        return "object", nullable
    if first in {"string", "utf8", "str", "date", "datetime", "time", "categorical"} or first.startswith("datetime"):
        return "string", nullable
    return "string", nullable


def _infer_format_from_types(stat_type: str | None, polars_dtype: str | None) -> str | None:
    """Infer JSON Schema string `format` from QSV stats or Polars dtype."""
    for candidate in (stat_type, polars_dtype):
        if not candidate:
            continue
        low = candidate.strip().lower()
        if low == "date":
            return "date"
        if low.startswith("datetime"):
            return "date-time"
        if low == "time":
            return "time"
    return None


def _parse_numeric_bound(raw_val: str | None, base_type: JsonType | None) -> float | int | None:
    if raw_val is None:
        return None
    s = raw_val.strip()
    if not s:
        return None
    try:
        if base_type == "integer" and _INT_LITERAL_RE.fullmatch(s):
            return int(s)
        val = float(s)
        if base_type == "integer" and val.is_integer():
            return int(val)
        return val
    except ValueError:
        return None


def _coerce_code_const(raw_val: Any, base_type: JsonType | None) -> Any:
    """Coerce a code value to match the column's numeric type cleanly when applicable."""
    if raw_val is None:
        return None
    if isinstance(raw_val, bool):
        return raw_val
    if isinstance(raw_val, (int, float)):
        return raw_val
    s = str(raw_val)
    stripped = s.strip()
    if base_type == "integer" and _INT_LITERAL_RE.fullmatch(stripped):
        return int(stripped)
    if base_type == "number":
        try:
            return float(stripped)
        except ValueError:
            return s
    return s


def _codelist_signature(items: list[tuple[Any, bool]]) -> str:
    """Compute canonical SHA-256 fingerprint for deduplicating QSV code lists."""
    canonical = sorted((type(val).__name__, str(val), sentinel) for val, sentinel in items)
    payload = json.dumps(canonical, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _media_type_for_path(path: Path) -> str:
    lower = path.name.lower()
    if lower.endswith(".jsonl") or lower.endswith(".ndjson"):
        return "application/x-ndjson"
    if lower.endswith(".json"):
        return "application/json"
    if lower.endswith(".csv"):
        return "text/csv"
    if lower.endswith(".tsv"):
        return "text/tab-separated-values"
    if lower.endswith(".parquet"):
        return "application/vnd.apache.parquet"
    return "application/octet-stream"


class QsvSeeder(BaseSeeder):
    """Seed or enrich a FAIR ``DatasetSchema`` from QSV schema/pschema/stats/frequency files."""

    flavor = MetadataFlavor.QSV

    def __init__(self, options: SeedingOptions | None = None) -> None:
        super().__init__(options)

    def seed(
        self,
        source_path: Path,
        existing_schema: DatasetSchema | None = None,
        *,
        output_path: Path | None = None,
    ) -> tuple[DatasetSchema, SeedingReport]:
        """Load QSV metadata files, infer representations, deduplicate code lists, and link sidecars."""
        try:
            from dartfx.qsv.model import (
                CsvDataFile,
                QsvFrequencyField,
                QsvFrequencyFile,
                QsvFrequencyItem,
                QsvPolarsSchemaFile,
                QsvSchemaFile,
                QsvSchemaProperty,
                QsvStatsDataModel,
                Repository,
            )
        except ImportError as exc:
            raise ImportError(
                "QSV seeding requires 'dartfx-qsv'. Install with 'uv pip install dartfx-fairschema[qsv]'."
            ) from exc

        bundle = _discover_qsv_bundle(source_path)

        agency = self.options.agency or "org.example"
        version = self.options.version or "1.0.0"
        identifier = self.options.identifier or sanitize_identifier(bundle.stem)
        dataset_urn = make_urn(agency, identifier, version, self.options.id_strategy)

        report = SeedingReport(
            flavor=self.flavor.value,
            source_path=str(source_path),
            output_path=str(output_path) if output_path else None,
            strategy=self.options.strategy.value,
            agency=agency,
            version=version,
            identifier=identifier,
        )

        # Build dummy DataFile wrapper for dartfx.qsv Pydantic models
        anchor_name = bundle.data_path.name if bundle.data_path else f"{bundle.stem}.csv"
        repo = Repository(root=str(bundle.base_dir))
        datafile = CsvDataFile(repository=repo, name=anchor_name)

        schema_file: QsvSchemaFile | None = None
        pschema_fields: dict[str, str] = {}
        stats_by_field: dict[str, QsvStatsDataModel] = {}
        freq_by_field: dict[str, QsvFrequencyField] = {}

        if bundle.schema_path is not None:
            with bundle.schema_path.open("r", encoding="utf-8") as f:
                raw_schema = json.load(f)
            schema_file = QsvSchemaFile(
                datafile=datafile,
                schema_version=raw_schema.get("$schema", "https://json-schema.org/draft/2020-12/schema"),
                title=raw_schema.get("title"),
                description=raw_schema.get("description"),
                type=raw_schema.get("type", "object"),
                properties={k: QsvSchemaProperty(**v) for k, v in raw_schema.get("properties", {}).items()},
                required=raw_schema.get("required", []),
            )

        if bundle.pschema_path is not None:
            with bundle.pschema_path.open("r", encoding="utf-8") as f:
                raw_pschema = json.load(f)
            pschema_obj = QsvPolarsSchemaFile(
                datafile=datafile,
                fields=raw_pschema.get("fields", {}),
                metadata=raw_pschema.get("metadata"),
            )
            pschema_fields = dict(pschema_obj.fields)

        if bundle.stats_jsonl_path is not None:
            with bundle.stats_jsonl_path.open("r", encoding="utf-8") as f:
                for line in f:
                    stripped = line.strip()
                    if not stripped:
                        continue
                    payload = json.loads(stripped)
                    if isinstance(payload, dict) and "field" in payload:
                        model = QsvStatsDataModel.model_validate(payload)
                        stats_by_field[model.field] = model
        elif bundle.stats_csv_path is not None:
            with bundle.stats_csv_path.open("r", encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    field_name = row.get("field")
                    if not field_name:
                        continue
                    cleaned = {
                        k: (0 if k in {"nullcount", "cardinality"} and v == "" else (None if v == "" else v))
                        for k, v in row.items()
                    }
                    model = QsvStatsDataModel.model_validate(cleaned)
                    stats_by_field[model.field] = model

        if bundle.freq_jsonl_path is not None:
            with bundle.freq_jsonl_path.open("r", encoding="utf-8") as f:
                for idx, line in enumerate(f):
                    stripped = line.strip()
                    if not stripped:
                        continue
                    payload = json.loads(stripped)
                    if idx == 0 and isinstance(payload, dict) and "field" not in payload:
                        continue
                    if isinstance(payload, dict) and "field" in payload:
                        freq_obj = QsvFrequencyField(**payload)
                        freq_by_field[freq_obj.field] = freq_obj
        elif bundle.freq_csv_path is not None:
            grouped: dict[str, list[QsvFrequencyItem]] = {}
            with bundle.freq_csv_path.open("r", encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    field_name = row.get("field")
                    if not field_name:
                        continue
                    grouped.setdefault(field_name, []).append(
                        QsvFrequencyItem(
                            value=row.get("value", ""),
                            count=int(row.get("count") or 0),
                            percentage=float(row.get("percentage") or 0.0),
                        )
                    )
            for fname, items in grouped.items():
                freq_by_field[fname] = QsvFrequencyField(field=fname, cardinality=len(items), frequencies=items)

        # Optional explicit QSV CLI execution ONLY when requested and artifacts are missing
        if self.options.run_qsv and bundle.data_path is not None:
            from dartfx.qsv.cmd import Frequency, Schema, Stats
            from dartfx.qsv.utils import _populate_frequency_file

            if schema_file is None:
                schema_json = Schema(stdout=True).run(str(bundle.data_path))
                raw_schema = json.loads(schema_json)
                schema_file = QsvSchemaFile(
                    datafile=datafile,
                    properties={k: QsvSchemaProperty(**v) for k, v in raw_schema.get("properties", {}).items()},
                    required=raw_schema.get("required", []),
                    title=raw_schema.get("title"),
                    description=raw_schema.get("description"),
                )
            if not stats_by_field:
                stats_csv_out = Stats(infer_dates=True, infer_boolean=True).run(str(bundle.data_path))
                import io

                for row in csv.DictReader(io.StringIO(stats_csv_out.strip())):
                    cleaned = {
                        k: (
                            0
                            if k in {"nullcount", "cardinality"} and v == ""
                            else (None if v == "" and k != "field" else v)
                        )
                        for k, v in row.items()
                    }
                    model = QsvStatsDataModel.model_validate(cleaned)
                    stats_by_field[model.field] = model
            if not freq_by_field:
                freq_json_out = Frequency(limit=0, unq_limit=1, json=True).run(str(bundle.data_path))
                tmp_freq = QsvFrequencyFile(datafile=datafile)
                _populate_frequency_file(tmp_freq, json.loads(freq_json_out))
                for ff in tmp_freq.data:
                    freq_by_field[ff.field] = ff

        if schema_file is None and not pschema_fields and not stats_by_field and not freq_by_field:
            raise FileNotFoundError(
                f"No QSV metadata sidecars (.schema.json, .pschema.json, .stats.*, .freq.*) found for '{source_path}'. "
                "Generate them with qsv first or pass '--run-qsv'."
            )

        # Preserve column order across available sources
        ordered_cols: list[str] = []
        seen_cols: set[str] = set()
        for source_keys in (
            list(schema_file.properties.keys()) if schema_file else [],
            list(pschema_fields.keys()),
            list(stats_by_field.keys()),
            list(freq_by_field.keys()),
        ):
            for col in source_keys:
                if col not in seen_cols:
                    seen_cols.add(col)
                    ordered_cols.append(col)

        include_set = set(self.options.include_fields) if self.options.include_fields else None
        exclude_set = set(self.options.exclude_fields)

        defs: dict[str, SchemaNode] = {}
        sig_to_def_key: dict[str, str] = {}
        used_def_keys: set[str] = set()
        properties: dict[str, SchemaNode] = {}
        required_cols: list[str] = list(schema_file.required) if schema_file else []
        required_set: set[str] = set(required_cols)
        type_counter: Counter[str] = Counter()

        raw_codelist_count = 0
        duplicates_removed = 0

        for col in ordered_cols:
            if include_set is not None and col not in include_set:
                continue
            if col in exclude_set:
                continue

            prop = schema_file.properties.get(col) if schema_file else None
            polars_dtype = pschema_fields.get(col)
            stat = stats_by_field.get(col)
            freq = freq_by_field.get(col)

            # Determine JSON type and nullability
            base_type, is_nullable = _normalize_qsv_type(prop.type if prop else None)
            if base_type is None:
                base_type, stat_nullable = _normalize_qsv_type(stat.type if stat else polars_dtype)
                is_nullable = is_nullable or stat_nullable

            if stat is not None:
                if stat.nullcount > 0:
                    is_nullable = True
                    if col in required_set:
                        required_set.discard(col)
                elif schema_file is None or not schema_file.required:
                    required_set.add(col)

            json_type: JsonType | list[JsonType] | None = None
            if base_type is not None:
                type_counter[base_type] += 1
                if is_nullable:
                    nullable_types: list[JsonType] = [base_type, "null"]
                    json_type = nullable_types
                else:
                    json_type = base_type

            # Extract CodeList values from prop.enum or eligible low-cardinality frequency distribution
            raw_code_values: list[Any] | None = None
            if prop is not None and prop.enum is not None:
                raw_code_values = [val for val in prop.enum if val is not None]
            elif freq is not None and 1 <= freq.cardinality <= self.options.max_enum_cardinality:
                if (
                    base_type in {"string", "integer"}
                    and len(freq.frequencies) == freq.cardinality
                    and all(not item.value.startswith("Other (") for item in freq.frequencies)
                    and (
                        stat is None
                        or stat.uniqueness_ratio is None
                        or stat.uniqueness_ratio < 0.9
                        or freq.cardinality <= 10
                    )
                ):
                    raw_code_values = [item.value for item in freq.frequencies if item.value != ""]

            cl_ref: str | None = None
            if raw_code_values:
                raw_codelist_count += 1
                coerced_pairs: list[tuple[Any, bool]] = []
                for raw_val in raw_code_values:
                    coerced = _coerce_code_const(raw_val, base_type)
                    coerced_pairs.append((coerced, _is_sentinel_value(coerced)))

                sig = _codelist_signature(coerced_pairs)
                if self.options.deduplicate and sig in sig_to_def_key:
                    def_key = sig_to_def_key[sig]
                    duplicates_removed += 1
                else:
                    base_def_key = sanitize_identifier(f"CL_{col}")
                    def_key = base_def_key
                    suffix_idx = 2
                    while def_key in used_def_keys:
                        def_key = f"{base_def_key}_{suffix_idx}"
                        suffix_idx += 1
                    used_def_keys.add(def_key)
                    if self.options.deduplicate:
                        sig_to_def_key[sig] = def_key

                    one_of_items = [
                        SchemaNode(
                            const=val,
                            title=str(val),
                            fair_sentinel=True if is_sent else None,
                        )
                        for val, is_sent in coerced_pairs
                    ]
                    cl_urn = make_urn(agency, def_key, version, self.options.id_strategy)
                    defs[def_key] = SchemaNode(
                        title=f"CodeList for {col}",
                        fair_identifiers=[{"identifier": cl_urn, "scheme": "ddi:urn"}],
                        one_of=one_of_items,
                    )
                cl_ref = f"#/$defs/{def_key}"

            # Representation bounds & constraints (never store raw stats)
            fmt = (
                prop.format
                if prop and prop.format
                else _infer_format_from_types(stat.type if stat else None, polars_dtype)
            )
            minimum: float | None = prop.minimum if prop and prop.minimum is not None else None
            maximum: float | None = prop.maximum if prop and prop.maximum is not None else None
            if minimum is None and stat is not None and base_type in {"integer", "number"}:
                bound = _parse_numeric_bound(stat.min, base_type)
                minimum = float(bound) if bound is not None else None
            if maximum is None and stat is not None and base_type in {"integer", "number"}:
                bound = _parse_numeric_bound(stat.max, base_type)
                maximum = float(bound) if bound is not None else None

            min_length = (
                prop.min_length
                if prop and prop.min_length is not None
                else (stat.min_length if stat is not None and base_type == "string" else None)
            )
            max_length = (
                prop.max_length
                if prop and prop.max_length is not None
                else (stat.max_length if stat is not None and base_type == "string" else None)
            )
            pattern = prop.pattern if prop else None

            if cl_ref is not None or base_type in {"boolean", "string"}:
                measurement_scale = "interval" if fmt in {"date", "date-time", "time"} else "nominal"
            elif base_type == "integer":
                measurement_scale = "interval"
            elif base_type == "number":
                measurement_scale = "ratio"
            else:
                measurement_scale = None

            var_urn = make_urn(agency, f"{identifier}_{sanitize_identifier(col)}", version, self.options.id_strategy)

            properties[col] = SchemaNode(
                title=col,
                description=prop.description if prop else None,
                type=json_type,
                format=fmt,
                minimum=minimum,
                maximum=maximum,
                min_length=min_length,
                max_length=max_length,
                pattern=pattern,
                ref=cl_ref,
                fair_identifiers=[{"identifier": var_urn, "scheme": "ddi:urn"}],
                fair_instance_variable_ref=var_urn,
                fair_measurement_scale=measurement_scale,
            )

        # Preserve original column ordering for required list
        final_required = [c for c in ordered_cols if c in required_set and c in properties]

        # Link existing external data & QSV sidecar files (never create new stats/freq files)
        links: list[LinkDescriptionObject] = []
        link_candidates: list[tuple[Path | None, str, str]] = [
            (bundle.data_path, "datafile", "Source tabular data file"),
            (bundle.stats_jsonl_path, "statistics", "QSV variable summary statistics (JSONL)"),
            (bundle.stats_csv_path, "statistics", "QSV variable summary statistics (CSV)"),
            (bundle.freq_jsonl_path, "frequencies", "QSV frequency distribution (JSONL)"),
            (bundle.freq_csv_path, "frequencies", "QSV frequency distribution (CSV)"),
            (bundle.pschema_path, "describedby", "QSV Polars schema"),
            (bundle.schema_path, "describedby", "QSV inferred JSON Schema"),
        ]
        for sidecar_path, rel_name, link_title in link_candidates:
            if sidecar_path is None or not sidecar_path.is_file():
                continue
            href = self._format_link_href(sidecar_path, output_path)
            links.append(
                LinkDescriptionObject(
                    href=href,
                    rel=rel_name,
                    target_media_type=_media_type_for_path(sidecar_path),
                    title=link_title,
                    fair_byte_size=sidecar_path.stat().st_size,
                )
            )
            if rel_name in {"statistics", "frequencies", "describedby"}:
                report.sidecar_files.append(str(sidecar_path))

        report.raw_codelist_count = raw_codelist_count
        report.deduplicated_codelist_count = len(defs)
        report.codelist_duplicates_removed = duplicates_removed
        report.codelist_reduction_pct = (
            round((duplicates_removed / raw_codelist_count) * 100.0, 2) if raw_codelist_count > 0 else 0.0
        )
        report.inferred_types = dict(type_counter)

        incoming_schema = DatasetSchema(
            id=dataset_urn,
            title=(schema_file.title if schema_file and schema_file.title else bundle.stem),
            description=schema_file.description if schema_file else None,
            type="object",
            defs=defs or None,
            properties=properties or None,
            required=final_required or None,
            links=links or None,
            fair_resource_type="dataset",
            fair_structure_type="tabular",
            fair_identifiers=[{"identifier": dataset_urn, "scheme": "ddi:urn"}],
            fair_version=version,
        )

        final_schema = self._finalize_schema(incoming_schema, existing_schema, report)

        qa_pref = self.options.qa_profile
        if qa_pref and qa_pref.lower() != "none":
            from dartfx.fairschema.qa import evaluate_fair_schema

            try:
                qa_report = evaluate_fair_schema(final_schema, profile=qa_pref, stamp_quality=True)
            except (ValueError, Exception):
                qa_report = evaluate_fair_schema(final_schema, profile="recommended", stamp_quality=True)
            if qa_report.quality is not None:
                report.qa_profile = qa_report.quality.profile_id
                report.qa_grade = qa_report.quality.grade
                report.qa_score = qa_report.quality.overall_score
                report.qa_status = qa_report.quality.status

        return final_schema, report
