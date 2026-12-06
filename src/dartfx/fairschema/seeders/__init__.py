"""Metadata seeders and enrichment pipelines for generating FAIR Data Schemas."""

from __future__ import annotations

from pathlib import Path

from dartfx.fairschema.models import DatasetSchema
from dartfx.fairschema.seeders.base import (
    BaseSeeder,
    IdStrategy,
    MergeStrategy,
    MetadataFlavor,
    SeedingOptions,
    SeedingReport,
    StatsExportFormat,
    derive_fair_output_path,
    detect_flavor,
    make_urn,
    sanitize_identifier,
    strip_compound_stem,
)
from dartfx.fairschema.seeders.csv import CsvSeeder
from dartfx.fairschema.seeders.ddi import DdiCodebookSeeder
from dartfx.fairschema.seeders.qsv import QsvSeeder


def create_seeder(
    flavor: MetadataFlavor | str,
    options: SeedingOptions | None = None,
) -> BaseSeeder:
    """Instantiate the appropriate seeder for a given metadata flavor."""
    resolved = MetadataFlavor(flavor) if isinstance(flavor, str) else flavor
    if resolved == MetadataFlavor.CSV:
        return CsvSeeder(options=options)
    if resolved == MetadataFlavor.DDI_CODEBOOK:
        return DdiCodebookSeeder(options=options)
    if resolved == MetadataFlavor.QSV:
        return QsvSeeder(options=options)
    raise NotImplementedError(
        f"Metadata flavor '{resolved.value}' is recognized but does not yet have a seeder implementation."
    )


def seed_schema(
    input_path: Path | str,
    output_path: Path | str | None = None,
    options: SeedingOptions | None = None,
    *,
    write_output: bool = True,
) -> tuple[DatasetSchema, SeedingReport]:
    """Auto-detect input flavor, seed or enrich a `.fair.json` schema, and optionally write it."""
    opts = options or SeedingOptions()
    src = Path(input_path)
    out = derive_fair_output_path(src, Path(output_path) if output_path is not None else None)
    flavor = detect_flavor(src) if opts.flavor == MetadataFlavor.AUTO else opts.flavor

    existing_schema: DatasetSchema | None = None
    if out.exists() and not opts.fresh:
        existing_schema = DatasetSchema.from_file(out)

    seeder = create_seeder(flavor, opts)
    schema, report = seeder.seed(src, existing_schema, output_path=out)
    report.output_path = str(out)

    if write_output:
        out.parent.mkdir(parents=True, exist_ok=True)
        schema.to_file(out)

    return schema, report


__all__ = [
    "BaseSeeder",
    "CsvSeeder",
    "DdiCodebookSeeder",
    "IdStrategy",
    "MergeStrategy",
    "MetadataFlavor",
    "QsvSeeder",
    "SeedingOptions",
    "SeedingReport",
    "StatsExportFormat",
    "create_seeder",
    "derive_fair_output_path",
    "detect_flavor",
    "make_urn",
    "sanitize_identifier",
    "seed_schema",
    "strip_compound_stem",
]
