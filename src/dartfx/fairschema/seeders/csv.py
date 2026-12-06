"""CSV metadata seeder that runs QSV analysis commands and delegates to :class:`QsvSeeder`."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

from dartfx.fairschema.models import DatasetSchema
from dartfx.fairschema.seeders.base import (
    BaseSeeder,
    MetadataFlavor,
    SeedingReport,
    strip_compound_stem,
)
from dartfx.fairschema.seeders.qsv import QsvSeeder


def _resolve_csv_path(source_path: Path) -> Path:
    """Resolve a primary ``.csv`` file from a file or directory path."""
    path = Path(source_path)
    if not path.exists():
        raise FileNotFoundError(f"CSV source path does not exist: '{path}'")

    if path.is_dir():
        candidates = sorted(
            p for p in path.glob("*.csv") if not p.name.lower().endswith((".stats.csv", ".freq.csv", ".freqs.csv"))
        )
        if not candidates:
            raise FileNotFoundError(f"No primary CSV file found inside directory '{path}'.")
        if len(candidates) > 1:
            names = ", ".join(p.name for p in candidates)
            raise ValueError(f"Multiple CSV files found in '{path}' ({names}); pass an explicit CSV file path.")
        return candidates[0]

    if path.suffix.lower() != ".csv" or path.name.lower().endswith((".stats.csv", ".freq.csv", ".freqs.csv")):
        raise ValueError(f"CsvSeeder requires a primary .csv data file, got '{path}'.")

    return path


def _run_step(step_name: str, fn: Callable[[], str]) -> str:
    """Execute a QSV CLI step and surface stderr/stdout clearly on failure."""
    try:
        return fn()
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or str(exc)).strip()
        raise RuntimeError(f"QSV command '{step_name}' failed (exit {exc.returncode}): {detail}") from exc


class CsvSeeder(BaseSeeder):
    """Seeder that profiles a CSV file with ``qsv`` and seeds/enriches a FAIR schema.

    Pipeline (via ``dartfx.qsv.cmd``):
    1. ``qsv index <csv>``
    2. ``qsv stats -E --stats-jsonl --infer-dates --infer-boolean <csv>``
    3. ``qsv moarstats --advanced <csv>`` (optional, when ``options.moarstats`` is ``True``)
    4. ``qsv schema <csv>``
    5. ``qsv frequency --limit 0 --unq-limit 1 --output <stem>.freq.csv <csv>``
    """

    flavor: MetadataFlavor = MetadataFlavor.CSV

    def seed(
        self,
        source_path: Path,
        existing_schema: DatasetSchema | None = None,
        *,
        output_path: Path | None = None,
    ) -> tuple[DatasetSchema, SeedingReport]:
        """Run QSV profiling on ``source_path`` and seed or enrich a ``DatasetSchema``."""
        try:
            from dartfx.qsv.cmd import Frequency, Index, MoarStats, Schema, Stats
        except ImportError as exc:
            raise ImportError(
                "CsvSeeder requires 'dartfx-qsv'. Install with: pip install 'dartfx-fairschema[qsv]'"
            ) from exc

        csv_path = _resolve_csv_path(source_path)
        stem = strip_compound_stem(csv_path)
        freq_csv_path = csv_path.parent / f"{stem}.freq.csv"
        csv_arg = str(csv_path)

        csv_diagnostics: list[str] = []

        _run_step("qsv index", lambda: Index().run(csv_arg))
        csv_diagnostics.append(f"Executed qsv index on '{csv_path.name}'")

        _run_step(
            "qsv stats",
            lambda: Stats(
                everything=True,
                stats_jsonl=True,
                infer_dates=True,
                infer_boolean=True,
            ).run(csv_arg),
        )
        csv_diagnostics.append("Executed qsv stats -E --stats-jsonl --infer-dates --infer-boolean")

        if self.options.moarstats:
            _run_step("qsv moarstats", lambda: MoarStats(advanced=True).run(csv_arg))
            csv_diagnostics.append("Executed qsv moarstats --advanced")

        _run_step("qsv schema", lambda: Schema().run(csv_arg))
        csv_diagnostics.append("Executed qsv schema")

        _run_step(
            "qsv frequency",
            lambda: Frequency(limit=0, unq_limit=1, output=str(freq_csv_path)).run(csv_arg),
        )
        csv_diagnostics.append(f"Executed qsv frequency -> '{freq_csv_path.name}'")

        schema, report = QsvSeeder(options=self.options).seed(
            csv_path,
            existing_schema,
            output_path=output_path,
        )
        report.flavor = self.flavor.value
        report.diagnostics = [*csv_diagnostics, *report.diagnostics]
        return schema, report
