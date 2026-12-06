"""Outbound metadata exporters converting FAIR Data Schemas to DDI and external standards."""

from __future__ import annotations

from pathlib import Path

from dartfx.fairschema.exporters.base import (
    BaseExporter,
    DdiLifecycleFormat,
    DdiLifecycleVersion,
    ExportFlavor,
    ExportOptions,
    ExportReport,
    RdfSerializationFormat,
    derive_export_output_path,
)
from dartfx.fairschema.exporters.ddi_cdi import DdiCdiExporter
from dartfx.fairschema.exporters.ddi_codebook import DdiCodebookExporter
from dartfx.fairschema.exporters.ddi_lifecycle import DdiLifecycleExporter
from dartfx.fairschema.models import DatasetSchema


def create_exporter(
    flavor: ExportFlavor | str,
    options: ExportOptions | None = None,
) -> BaseExporter:
    """Instantiate the appropriate exporter for a given outbound metadata flavor."""
    resolved = ExportFlavor(flavor) if isinstance(flavor, str) else flavor
    opts = options.model_copy(update={"flavor": resolved}) if options is not None else ExportOptions(flavor=resolved)

    if resolved == ExportFlavor.DDI_CODEBOOK:
        return DdiCodebookExporter(options=opts)
    if resolved == ExportFlavor.DDI_LIFECYCLE:
        return DdiLifecycleExporter(options=opts)
    if resolved == ExportFlavor.DDI_CDI:
        return DdiCdiExporter(options=opts)

    raise NotImplementedError(
        f"Export flavor '{resolved.value}' is recognized but does not yet have an exporter implementation."
    )


def export_schema(
    input_or_schema: Path | str | DatasetSchema,
    output_path: Path | str | None = None,
    options: ExportOptions | None = None,
    *,
    write_output: bool = True,
) -> tuple[str, ExportReport]:
    """Load a FAIR ``DatasetSchema`` (or use an instance), export it, and optionally write output to disk."""
    opts = options or ExportOptions()
    source_path: Path | None = None
    if isinstance(input_or_schema, DatasetSchema):
        schema = input_or_schema
    else:
        source_path = Path(input_or_schema)
        schema = DatasetSchema.from_file(source_path)

    resolved_out: Path | None = None
    if output_path is not None:
        resolved_out = Path(output_path)
    elif write_output and source_path is not None:
        resolved_out = derive_export_output_path(source_path, opts)

    exporter = create_exporter(opts.flavor, opts)
    payload, report = exporter.export(
        schema,
        source_path=source_path,
        output_path=resolved_out,
    )

    if write_output:
        if resolved_out is None:
            raise ValueError("output_path is required when write_output=True for an in-memory DatasetSchema.")
        resolved_out.parent.mkdir(parents=True, exist_ok=True)
        resolved_out.write_text(payload, encoding="utf-8")
        report.output_path = str(resolved_out)

    return payload, report


__all__ = [
    "BaseExporter",
    "DdiCdiExporter",
    "DdiCodebookExporter",
    "DdiLifecycleExporter",
    "DdiLifecycleFormat",
    "DdiLifecycleVersion",
    "ExportFlavor",
    "ExportOptions",
    "ExportReport",
    "RdfSerializationFormat",
    "create_exporter",
    "derive_export_output_path",
    "export_schema",
]
