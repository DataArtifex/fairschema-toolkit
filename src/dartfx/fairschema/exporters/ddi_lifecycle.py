"""Outbound DDI-Lifecycle (3.3 XML / Fragments & 4.0 RC1 JSON / JSONL / XML) exporter."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from dartfx.fairschema.exporters.base import (
    BaseExporter,
    DdiLifecycleFormat,
    DdiLifecycleVersion,
    ExportFlavor,
    ExportOptions,
    ExportReport,
)
from dartfx.fairschema.exporters.ddi_common import schema_to_lifecycle_document
from dartfx.fairschema.models import DatasetSchema


def _import_ddi_serializers() -> tuple[Any, Any]:
    """Import ``Ddi33XmlBuilder`` and ``Ddi4ModelAssembler`` from ``dartfx-ddi``."""
    try:
        from dartfx.ddi.ddicodebook.converters.serializers import Ddi4ModelAssembler, Ddi33XmlBuilder
    except ImportError as exc:
        raise ImportError(
            "DDI-Lifecycle export requires 'dartfx-ddi'. Install with 'uv pip install dartfx-fairschema[ddi]'."
        ) from exc
    return Ddi33XmlBuilder, Ddi4ModelAssembler


class DdiLifecycleExporter(BaseExporter):
    """Export a FAIR ``DatasetSchema`` to DDI-Lifecycle 3.3 or DDI 4.0 RC1 formats."""

    flavor = ExportFlavor.DDI_LIFECYCLE

    def __init__(self, options: ExportOptions | None = None) -> None:
        super().__init__(options)

    def to_lifecycle_document(
        self,
        schema: DatasetSchema,
        *,
        source_path: Path | None = None,
    ) -> tuple[Any, ExportReport]:
        """Convert ``schema`` to an intermediate ``ConvertedLifecycleDocument`` and ``ExportReport``."""
        bundle = schema_to_lifecycle_document(schema, self.options, source_path=source_path)
        return bundle.document, bundle.report

    def to_ddi33_xml(
        self,
        schema: DatasetSchema,
        *,
        source_path: Path | None = None,
    ) -> tuple[str, ExportReport]:
        """Serialize ``schema`` to a canonical DDI-Lifecycle 3.3 ``<ddi:DDIInstance>`` XML string."""
        ddi33_cls, _ = _import_ddi_serializers()
        doc, report = self.to_lifecycle_document(schema, source_path=source_path)
        builder = ddi33_cls(doc, urn_only=self.options.urn_only)
        return builder.to_ddi_instance_xml(pretty=self.options.pretty), report

    def to_ddi33_fragments(
        self,
        schema: DatasetSchema,
        *,
        source_path: Path | None = None,
    ) -> tuple[list[str], ExportReport]:
        """Serialize ``schema`` to DDI-Lifecycle 3.3 ``<ddi:FragmentInstance>`` XML strings."""
        ddi33_cls, _ = _import_ddi_serializers()
        doc, report = self.to_lifecycle_document(schema, source_path=source_path)
        builder = ddi33_cls(doc, urn_only=self.options.urn_only)
        return builder.to_fragment_stream(pretty=self.options.pretty), report

    def to_ddi4(
        self,
        schema: DatasetSchema,
        *,
        source_path: Path | None = None,
    ) -> tuple[Any, ExportReport]:
        """Build a strongly-typed DDI 4.0 RC1 ``StudyUnit`` model from ``schema``."""
        _, ddi4_cls = _import_ddi_serializers()
        doc, report = self.to_lifecycle_document(schema, source_path=source_path)
        assembler = ddi4_cls(doc)
        return assembler.assemble(), report

    def export(
        self,
        schema: DatasetSchema,
        *,
        source_path: Path | None = None,
        output_path: Path | None = None,
    ) -> tuple[str, ExportReport]:
        """Serialize ``schema`` to the configured DDI-Lifecycle version and format."""
        ddi33_cls, ddi4_cls = _import_ddi_serializers()
        doc, report = self.to_lifecycle_document(schema, source_path=source_path)
        if output_path is not None:
            report.output_path = str(output_path)

        if self.options.ddi_lifecycle_version == DdiLifecycleVersion.DDI_3_3:
            builder = ddi33_cls(doc, urn_only=self.options.urn_only)
            if self.options.ddi_lifecycle_format == DdiLifecycleFormat.FRAGMENTS:
                fragments = builder.to_fragment_stream(pretty=self.options.pretty)
                return "\n".join(fragments), report
            if self.options.ddi_lifecycle_format in (DdiLifecycleFormat.JSON, DdiLifecycleFormat.JSONL):
                report.warnings.append(
                    f"DDI-Lifecycle 3.3 does not support '{self.options.ddi_lifecycle_format.value}' natively; "
                    "exporting canonical 3.3 XML instead."
                )
            return builder.to_ddi_instance_xml(pretty=self.options.pretty), report

        assembler = ddi4_cls(doc)
        fmt = self.options.ddi_lifecycle_format

        def _json_default(obj: Any) -> Any:
            if isinstance(obj, Decimal):
                return float(obj)
            raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")

        if fmt == DdiLifecycleFormat.JSONL:
            items = assembler.iter_resource_dicts()
            lines = [json.dumps(item, ensure_ascii=False, default=_json_default) for item in items]
            return "\n".join(lines) + ("\n" if lines else ""), report
        if fmt == DdiLifecycleFormat.XML:
            return assembler.to_xml(), report
        if fmt == DdiLifecycleFormat.FRAGMENTS:
            report.warnings.append("DDI 4.0 'fragments' format maps to JSONL resource stream.")
            items = assembler.iter_resource_dicts()
            lines = [json.dumps(item, ensure_ascii=False, default=_json_default) for item in items]
            return "\n".join(lines) + ("\n" if lines else ""), report
        container = assembler.assemble_container()
        return container.to_json(indent=2 if self.options.pretty else None), report
