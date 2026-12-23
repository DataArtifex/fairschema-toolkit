"""Base abstractions, configuration models, flavor detection, and reporting for FAIR schema seeders."""

from __future__ import annotations

import os
import re
import uuid
from abc import ABC, abstractmethod
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from dartfx.fairschema.models import DatasetSchema
from dartfx.fairschema.schema import merge_schemas
from dartfx.utils import xml as ET


class MetadataFlavor(StrEnum):
    """Supported or recognized incoming metadata flavors."""

    AUTO = "auto"
    CSV = "csv"
    DDI_CODEBOOK = "ddi-c"
    QSV = "qsv"
    DDI_LIFECYCLE = "ddi-l"
    DDI_CDI = "ddi-cdi"
    CROISSANT = "croissant"


class MergeStrategy(StrEnum):
    """Strategy for merging seeded metadata into an existing FAIR schema."""

    ENRICH = "enrich"
    OVERWRITE = "overwrite"
    STRICT = "strict"


class IdStrategy(StrEnum):
    """Identifier generation strategy for DDI URNs and schema identifiers."""

    HIERARCHICAL = "hierarchical"
    UUID = "uuid"
    RANDOM = "random"


class StatsExportFormat(StrEnum):
    """Sidecar export format for summary statistics and frequency distributions."""

    CSV = "csv"
    PARQUET = "parquet"
    BOTH = "both"
    NONE = "none"


class SeedingOptions(BaseModel):
    """Configuration options controlling schema seeding and enrichment."""

    flavor: MetadataFlavor = MetadataFlavor.AUTO
    strategy: MergeStrategy = MergeStrategy.ENRICH
    agency: str | None = None
    version: str | None = None
    identifier: str | None = None
    id_strategy: IdStrategy = IdStrategy.HIERARCHICAL
    default_language: str = "en"
    deduplicate: bool = True
    harmonize_questions: bool = True
    stats_format: StatsExportFormat = StatsExportFormat.CSV
    stats_dir: Path | None = None
    qa_profile: str | None = "recommended"
    run_qsv: bool = False
    moarstats: bool = False
    fresh: bool = False
    max_enum_cardinality: int = 50
    include_fields: list[str] | None = None
    exclude_fields: list[str] = Field(default_factory=list)
    relative_links: bool = True


class SeedingReport(BaseModel):
    """Structured summary of a schema seeding or enrichment operation."""

    flavor: str
    source_path: str
    output_path: str | None = None
    strategy: str = MergeStrategy.ENRICH.value
    enriched_existing: bool = False
    agency: str | None = None
    version: str | None = None
    identifier: str | None = None
    total_variables: int = 0
    variables_added: int = 0
    variables_updated: int = 0
    raw_codelist_count: int = 0
    deduplicated_codelist_count: int = 0
    codelist_duplicates_removed: int = 0
    codelist_reduction_pct: float = 0.0
    raw_question_count: int = 0
    deduplicated_question_count: int = 0
    question_duplicates_removed: int = 0
    question_reduction_pct: float = 0.0
    inferred_types: dict[str, int] = Field(default_factory=dict)
    qa_profile: str | None = None
    qa_grade: str | None = None
    qa_score: float | None = None
    qa_status: str | None = None
    sidecar_files: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    conflicts: list[str] = Field(default_factory=list)
    diagnostics: list[str] = Field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serialize the seeding report to a plain dictionary."""
        return self.model_dump(mode="json")

    def to_json(self, indent: int = 2) -> str:
        """Serialize the seeding report to formatted JSON."""
        return self.model_dump_json(indent=indent)

    def to_markdown(self) -> str:
        """Render the seeding report as a clean Markdown summary."""
        lines: list[str] = [
            "# FAIR Schema Seeding Report",
            "",
            "## Overview",
            "",
            f"- **Flavor:** `{self.flavor}`",
            f"- **Source:** `{self.source_path}`",
        ]
        if self.output_path:
            lines.append(f"- **Output:** `{self.output_path}`")
        mode = "Enriched existing schema" if self.enriched_existing else "Created new schema"
        lines.extend(
            [
                f"- **Mode:** {mode} (`strategy={self.strategy}`)",
                f"- **Identity:** agency=`{self.agency or '-'}`, identifier=`{self.identifier or '-'}`, "
                f"version=`{self.version or '-'}`",
                "",
                "## Variables & Deduplication",
                "",
                "| Metric | Count |",
                "| :--- | ---: |",
                f"| Total Variables in Schema | {self.total_variables} |",
                f"| Variables Added | {self.variables_added} |",
                f"| Variables Updated | {self.variables_updated} |",
                f"| Raw CodeLists | {self.raw_codelist_count} |",
                f"| Extracted `$defs` CodeLists | {self.deduplicated_codelist_count} |",
                f"| Duplicate CodeLists Removed | {self.codelist_duplicates_removed} "
                f"({self.codelist_reduction_pct:.1f}%) |",
                f"| Raw Questions | {self.raw_question_count} |",
                f"| Extracted `$defs` Questions | {self.deduplicated_question_count} |",
                f"| Duplicate Questions Removed | {self.question_duplicates_removed} "
                f"({self.question_reduction_pct:.1f}%) |",
            ]
        )

        if self.inferred_types:
            lines.extend(["", "## Value Types", "", "| JSON Type | Count |", "| :--- | ---: |"])
            for jtype, count in sorted(self.inferred_types.items()):
                lines.append(f"| `{jtype}` | {count} |")

        if self.qa_profile or self.qa_grade is not None or self.qa_score is not None:
            lines.extend(["", "## Quality Assessment (`fair:quality`)", ""])
            if self.qa_profile:
                lines.append(f"- **Profile:** `{self.qa_profile}`")
            if self.qa_grade:
                lines.append(f"- **Grade:** **{self.qa_grade}**")
            if self.qa_score is not None:
                lines.append(f"- **Score:** {self.qa_score:.1f}%")
            if self.qa_status:
                lines.append(f"- **Status:** `{self.qa_status}`")

        if self.sidecar_files:
            lines.extend(["", "## Linked Sidecar Resources", ""])
            for sidecar in self.sidecar_files:
                lines.append(f"- `{sidecar}`")

        if self.conflicts:
            lines.extend(["", "## Merge Conflicts", ""])
            for conflict in self.conflicts:
                lines.append(f"- {conflict}")

        if self.warnings:
            lines.extend(["", "## Warnings", ""])
            for warning in self.warnings:
                lines.append(f"- {warning}")

        if self.diagnostics:
            lines.extend(["", "## Diagnostics", ""])
            for diag in self.diagnostics:
                lines.append(f"- {diag}")

        lines.append("")
        return "\n".join(lines)


_COMPOUND_STEM_SUFFIXES: tuple[str, ...] = (
    ".stats.csv.data.jsonl",
    ".freq.csv.data.jsonl",
    ".stats.csv.jsonl",
    ".freq.csv.jsonl",
    ".stats.jsonl",
    ".freq.jsonl",
    ".csv.schema.json",
    ".tsv.schema.json",
    ".pschema.json",
    ".schema.json",
    ".stats.csv",
    ".freqs.csv",
    ".freq.csv",
    ".ddi.xml",
    ".fair.json",
)


def sanitize_identifier(value: str, fallback: str = "id") -> str:
    """Convert an arbitrary string into a clean NCName-safe identifier."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip()).strip("_.-")
    if not cleaned:
        return fallback
    if not cleaned[0].isalpha() and cleaned[0] != "_":
        cleaned = f"_{cleaned}"
    return cleaned


def make_urn(
    agency: str | None = None,
    identifier: str = "dataset",
    version: str | None = None,
    id_strategy: IdStrategy | str = IdStrategy.HIERARCHICAL,
) -> str:
    """Generate a DDI-style URN using hierarchical, deterministic UUID, or random identification."""
    strategy = IdStrategy(id_strategy) if isinstance(id_strategy, str) else id_strategy
    clean_agency = (agency or "").strip() or "org.example"
    clean_version = (version or "").strip() or "1.0.0"
    if strategy == IdStrategy.RANDOM:
        ident = str(uuid.uuid4())
    elif strategy == IdStrategy.UUID:
        ident = str(uuid.uuid5(uuid.NAMESPACE_URL, f"urn:ddi:{clean_agency}:{identifier}:{clean_version}"))
    else:
        ident = sanitize_identifier(identifier)
    return f"urn:ddi:{clean_agency}:{ident}:{clean_version}"


def strip_compound_stem(path: Path) -> str:
    """Return the logical dataset stem stripped of known QSV/DDI/FAIR compound suffixes."""
    name = path.name
    lower_name = name.lower()
    for suffix in _COMPOUND_STEM_SUFFIXES:
        if lower_name.endswith(suffix):
            return name[: -len(suffix)]
    return path.stem


def derive_fair_output_path(input_path: Path, output_path: Path | None = None) -> Path:
    """Resolve the target `.fair.json` output path from `--output` or the input stem."""
    if output_path is not None:
        return Path(output_path)
    stem = strip_compound_stem(input_path)
    return input_path.parent / f"{stem}.fair.json"


def _peek_xml_flavor(xml_path: Path) -> MetadataFlavor:
    """Inspect XML root tag and namespace to distinguish DDI-Codebook, DDI-L, and DDI-CDI."""
    try:
        for _event, elem in ET.iterparse(xml_path, events=("start",)):
            tag = elem.tag
            ns = ""
            local = tag
            if tag.startswith("{") and "}" in tag:
                ns, local = tag[1:].split("}", 1)
            ns_lower = ns.lower()
            local_lower = local.lower()
            if "ddi:codebook" in ns_lower or "icpsr.umich.edu/ddi" in ns_lower or local_lower == "codebook":
                return MetadataFlavor.DDI_CODEBOOK
            if (
                "ddi:instance" in ns_lower
                or "ddi:lifecycle" in ns_lower
                or local_lower
                in {
                    "ddiinstance",
                    "studyunit",
                    "fragmentinstance",
                }
            ):
                return MetadataFlavor.DDI_LIFECYCLE
            if "ddi-cdi" in ns_lower or "ddicdi" in ns_lower or "cdi" in local_lower:
                return MetadataFlavor.DDI_CDI
            break
    except (ET.ParseError, ET.XMLSecurityError) as exc:
        raise ValueError(f"Failed to parse XML file '{xml_path}' for flavor detection: {exc}") from exc

    raise ValueError(f"Unrecognized XML metadata flavor in '{xml_path}'.")


def _peek_json_flavor(json_path: Path) -> MetadataFlavor:
    """Inspect JSON/JSONL content or filename conventions to detect metadata flavor."""
    import json

    name_lower = json_path.name.lower()
    if name_lower.endswith(".fair.json"):
        raise ValueError(f"'{json_path}' is already a FAIR schema (.fair.json), not a seeding source.")

    if name_lower.endswith(
        (
            ".csv.schema.json",
            ".tsv.schema.json",
            ".pschema.json",
            ".stats.csv.data.jsonl",
            ".stats.csv.jsonl",
            ".freq.csv.data.jsonl",
            ".freq.csv.jsonl",
        )
    ):
        return MetadataFlavor.QSV

    try:
        with json_path.open("r", encoding="utf-8") as f:
            raw_text = f.read(8192).strip()
    except OSError as exc:
        raise ValueError(f"Failed to read '{json_path}' for flavor detection: {exc}") from exc

    if not raw_text:
        raise ValueError(f"Cannot detect flavor of empty file '{json_path}'.")

    # Handle JSONL by checking the first JSON line
    first_line = raw_text.splitlines()[0].strip()
    try:
        data = json.loads(raw_text) if json_path.suffix.lower() != ".jsonl" else json.loads(first_line)
    except json.JSONDecodeError:
        try:
            data = json.loads(first_line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON content in '{json_path}': {exc}") from exc

    if isinstance(data, dict):
        context = data.get("@context")
        if (isinstance(context, str) and "croissant" in context.lower()) or (
            isinstance(context, dict) and any("croissant" in str(v).lower() for v in context.values())
        ):
            return MetadataFlavor.CROISSANT
        if "fields" in data and isinstance(data["fields"], dict):
            return MetadataFlavor.QSV
        if "properties" in data and isinstance(data["properties"], dict) and "$schema" in data:
            if "highvaluedata.net/fair-data-schema" in str(data.get("$schema", "")):
                raise ValueError(f"'{json_path}' is already a FAIR schema, not a seeding source.")
            return MetadataFlavor.QSV
        if "field" in data and ("cardinality" in data or "type" in data):
            return MetadataFlavor.QSV
        if "ddi_cdi" in data or "DDI-CDI" in str(data.get("@type", "")):
            return MetadataFlavor.DDI_CDI

    raise ValueError(f"Unrecognized JSON/JSONL metadata flavor in '{json_path}'.")


def _has_sibling_qsv_artifacts(csv_path: Path) -> bool:
    """Return True when QSV metadata sidecars already exist alongside `csv_path`."""
    base_dir = csv_path.parent
    stem = strip_compound_stem(csv_path)
    candidates = (
        f"{stem}.csv.schema.json",
        f"{stem}.tsv.schema.json",
        f"{stem}.schema.json",
        f"{stem}.csv.pschema.json",
        f"{stem}.tsv.pschema.json",
        f"{stem}.pschema.json",
        f"{stem}.stats.csv.data.jsonl",
        f"{stem}.stats.tsv.data.jsonl",
        f"{stem}.stats.csv.jsonl",
        f"{stem}.stats.jsonl",
        f"{stem}.stats.csv",
        f"{stem}.freq.csv.data.jsonl",
        f"{stem}.freq.tsv.data.jsonl",
        f"{stem}.freq.csv.jsonl",
        f"{stem}.freq.jsonl",
        f"{stem}.freq.csv",
        f"{stem}.freqs.csv",
    )
    return any((base_dir / name).is_file() for name in candidates)


def detect_flavor(input_path: Path) -> MetadataFlavor:
    """Auto-detect the incoming metadata flavor from file extensions and lightweight content sniffing."""
    path = Path(input_path)
    if not path.exists():
        raise FileNotFoundError(f"Input path does not exist: '{path}'")

    if path.is_dir():
        has_qsv = any(
            next(path.glob(pat), None) is not None
            for pat in (
                "*.schema.json",
                "*.pschema.json",
                "*.stats.*.jsonl",
                "*.freq.*.jsonl",
                "*.stats.csv",
                "*.freq.csv",
                "*.freqs.csv",
            )
        )
        if has_qsv:
            return MetadataFlavor.QSV
        if next(path.glob("*.csv"), None) is not None:
            return MetadataFlavor.CSV
        xml_files = sorted(path.glob("*.xml"))
        if xml_files:
            return _peek_xml_flavor(xml_files[0])
        raise ValueError(f"Could not detect metadata flavor inside directory '{path}'.")

    suffix = path.suffix.lower()
    name_lower = path.name.lower()

    if suffix == ".xml":
        return _peek_xml_flavor(path)
    if name_lower.endswith((".stats.csv", ".freq.csv", ".freqs.csv")) or suffix in {".tsv", ".parquet"}:
        return MetadataFlavor.QSV
    if suffix == ".csv":
        return MetadataFlavor.QSV if _has_sibling_qsv_artifacts(path) else MetadataFlavor.CSV
    if suffix in {".json", ".jsonl"}:
        return _peek_json_flavor(path)

    raise ValueError(f"Unsupported input file extension for flavor detection: '{path}'")


class BaseSeeder(ABC):
    """Abstract base class for metadata seeders producing or enriching `DatasetSchema`."""

    flavor: MetadataFlavor

    def __init__(self, options: SeedingOptions | None = None) -> None:
        self.options = options or SeedingOptions()

    @abstractmethod
    def seed(
        self,
        source_path: Path,
        existing_schema: DatasetSchema | None = None,
        *,
        output_path: Path | None = None,
    ) -> tuple[DatasetSchema, SeedingReport]:
        """Seed a new schema or enrich `existing_schema` from `source_path`."""

    def _finalize_schema(
        self,
        incoming_schema: DatasetSchema,
        existing_schema: DatasetSchema | None,
        report: SeedingReport,
    ) -> DatasetSchema:
        """Merge `incoming_schema` into `existing_schema` when present, updating report counts."""
        incoming_props = incoming_schema.properties or {}
        if existing_schema is None or self.options.fresh:
            report.enriched_existing = False
            report.variables_added = len(incoming_props)
            report.variables_updated = 0
            report.total_variables = len(incoming_props)
            return incoming_schema

        existing_props = existing_schema.properties or {}
        merged, conflicts = merge_schemas(
            existing_schema,
            incoming_schema,
            strategy=self.options.strategy.value,
        )
        merged_props = merged.properties or {}

        added = sum(1 for key in incoming_props if key not in existing_props)
        updated = sum(1 for key in incoming_props if key in existing_props)

        report.enriched_existing = True
        report.variables_added = added
        report.variables_updated = updated
        report.total_variables = len(merged_props)
        report.conflicts.extend(conflicts)
        return merged

    def _format_link_href(self, target_path: Path, output_path: Path | None) -> str:
        """Format a sidecar or data file href relative to `output_path` when requested."""
        if self.options.relative_links and output_path is not None:
            try:
                rel = os.path.relpath(target_path.resolve(), output_path.resolve().parent)
                return Path(rel).as_posix()
            except ValueError:
                return str(target_path)
        return str(target_path)
