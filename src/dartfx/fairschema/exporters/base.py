"""Base abstractions, configuration models, output path derivation, and reporting for FAIR schema exporters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from dartfx.fairschema.models import DatasetSchema
from dartfx.fairschema.seeders.base import IdStrategy, strip_compound_stem


class ExportFlavor(StrEnum):
    """Supported or recognized outbound metadata export flavors."""

    DDI_CODEBOOK = "ddi-c"
    DDI_LIFECYCLE = "ddi-l"
    DDI_CDI = "ddi-cdi"
    CROISSANT = "croissant"
    DCAT = "dcat"
    CDIF = "cdif"
    RO_CRATE = "ro-crate"


class DdiLifecycleVersion(StrEnum):
    """Target DDI-Lifecycle specification version."""

    DDI_3_3 = "3.3"
    DDI_4_0 = "4.0"


class DdiLifecycleFormat(StrEnum):
    """Serialization format for DDI-Lifecycle export."""

    XML = "xml"
    FRAGMENTS = "fragments"
    JSON = "json"
    JSONL = "jsonl"


class RdfSerializationFormat(StrEnum):
    """RDF serialization format for DDI-CDI and semantic web exports."""

    TURTLE = "turtle"
    JSON_LD = "json-ld"
    XML = "xml"
    NT = "nt"


class ExportOptions(BaseModel):
    """Configuration options controlling FAIR schema export."""

    flavor: ExportFlavor = ExportFlavor.DDI_CODEBOOK
    agency: str | None = None
    version: str | None = None
    identifier: str | None = None
    id_strategy: IdStrategy = IdStrategy.HIERARCHICAL
    default_language: str = "en"
    include_stats: bool = True
    pretty: bool = True
    urn_only: bool = False
    ddi_lifecycle_version: DdiLifecycleVersion = DdiLifecycleVersion.DDI_3_3
    ddi_lifecycle_format: DdiLifecycleFormat = DdiLifecycleFormat.XML
    rdf_format: RdfSerializationFormat = RdfSerializationFormat.TURTLE
    use_skos: bool = True
    validate_shacl: bool = False


class ExportReport(BaseModel):
    """Structured summary of an outbound FAIR schema export operation."""

    flavor: str
    source_path: str | None = None
    output_path: str | None = None
    agency: str | None = None
    version: str | None = None
    identifier: str | None = None
    urn: str | None = None
    total_variables: int = 0
    codelist_count: int = 0
    category_count: int = 0
    question_count: int = 0
    variable_group_count: int = 0
    physical_instance_count: int = 0
    statistics_hydrated: int = 0
    frequencies_hydrated: int = 0
    shacl_conforms: bool | None = None
    shacl_report_text: str | None = None
    warnings: list[str] = Field(default_factory=list)
    diagnostics: list[str] = Field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serialize the export report to a plain dictionary."""
        return self.model_dump(mode="json")

    def to_json(self, indent: int = 2) -> str:
        """Serialize the export report to formatted JSON."""
        return self.model_dump_json(indent=indent)

    def to_markdown(self) -> str:
        """Render the export report as a clean Markdown summary."""
        lines: list[str] = [
            "# FAIR Schema Export Report",
            "",
            "## Overview",
            "",
            f"- **Flavor:** `{self.flavor}`",
            f"- **Source:** `{self.source_path or '<in-memory>'}`",
        ]
        if self.output_path:
            lines.append(f"- **Output:** `{self.output_path}`")
        lines.extend(
            [
                f"- **Identity:** agency=`{self.agency or '-'}`, identifier=`{self.identifier or '-'}`, "
                f"version=`{self.version or '-'}`",
                f"- **URN:** `{self.urn or '-'}`",
                "",
                "## Exported Metadata Counts",
                "",
                "| Entity | Count |",
                "| :--- | ---: |",
                f"| Variables | {self.total_variables} |",
                f"| CodeLists | {self.codelist_count} |",
                f"| Categories | {self.category_count} |",
                f"| Questions | {self.question_count} |",
                f"| Variable Groups | {self.variable_group_count} |",
                f"| Physical Instances / Files | {self.physical_instance_count} |",
                f"| Summary Statistics Hydrated | {self.statistics_hydrated} |",
                f"| Category Frequencies Hydrated | {self.frequencies_hydrated} |",
            ]
        )

        if self.shacl_conforms is not None:
            status = "PASS" if self.shacl_conforms else "FAIL"
            lines.extend(["", "## SHACL Validation", "", f"- **Conforms:** **{status}**"])
            if self.shacl_report_text:
                lines.extend(["", "```text", self.shacl_report_text.strip(), "```"])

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


_RDF_SUFFIXES: dict[RdfSerializationFormat, str] = {
    RdfSerializationFormat.TURTLE: ".ddi-cdi.ttl",
    RdfSerializationFormat.JSON_LD: ".ddi-cdi.jsonld",
    RdfSerializationFormat.XML: ".ddi-cdi.rdf",
    RdfSerializationFormat.NT: ".ddi-cdi.nt",
}


def derive_export_output_path(
    input_path: Path,
    options: ExportOptions,
    output_path: Path | None = None,
) -> Path:
    """Resolve the target export output path from ``output_path`` or the input stem."""
    if output_path is not None:
        return Path(output_path)

    stem = strip_compound_stem(input_path)
    parent = input_path.parent

    if options.flavor == ExportFlavor.DDI_CODEBOOK:
        return parent / f"{stem}.ddi-c.xml"

    if options.flavor == ExportFlavor.DDI_LIFECYCLE:
        if options.ddi_lifecycle_version == DdiLifecycleVersion.DDI_3_3:
            return parent / f"{stem}.ddi-l.xml"
        fmt = options.ddi_lifecycle_format
        if fmt == DdiLifecycleFormat.JSONL:
            return parent / f"{stem}.ddi4.jsonl"
        if fmt == DdiLifecycleFormat.XML:
            return parent / f"{stem}.ddi4.xml"
        return parent / f"{stem}.ddi4.json"

    if options.flavor == ExportFlavor.DDI_CDI:
        return parent / f"{stem}{_RDF_SUFFIXES[options.rdf_format]}"

    if options.flavor == ExportFlavor.CROISSANT:
        return parent / f"{stem}.croissant.jsonld"
    if options.flavor == ExportFlavor.DCAT:
        return parent / f"{stem}.dcat.jsonld"
    if options.flavor == ExportFlavor.CDIF:
        return parent / f"{stem}.cdif.jsonld"
    if options.flavor == ExportFlavor.RO_CRATE:
        return parent / f"{stem}.ro-crate.jsonld"

    return parent / f"{stem}.{options.flavor.value}"


class BaseExporter(ABC):
    """Abstract base class for metadata exporters consuming a FAIR ``DatasetSchema``."""

    flavor: ExportFlavor

    def __init__(self, options: ExportOptions | None = None) -> None:
        self.options = options or ExportOptions()

    @abstractmethod
    def export(
        self,
        schema: DatasetSchema,
        *,
        source_path: Path | None = None,
        output_path: Path | None = None,
    ) -> tuple[str, ExportReport]:
        """Serialize ``schema`` into the target metadata format and return ``(payload, report)``."""
