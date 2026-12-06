"""Typer CLI for ``dartfx-fairschema`` metadata seeding, enrichment, and inspection."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from dartfx.fairschema.__about__ import __version__
from dartfx.fairschema.exporters import (
    DdiLifecycleFormat,
    DdiLifecycleVersion,
    ExportFlavor,
    ExportOptions,
    ExportReport,
    RdfSerializationFormat,
    derive_export_output_path,
    export_schema,
)
from dartfx.fairschema.models import DatasetSchema
from dartfx.fairschema.seeders import (
    IdStrategy,
    MergeStrategy,
    MetadataFlavor,
    SeedingOptions,
    SeedingReport,
    StatsExportFormat,
    derive_fair_output_path,
    seed_schema,
)

app = typer.Typer(
    name="dartfx-fairschema",
    help="Seed and enrich FAIR Data Schemas (.fair.json) from DDI, QSV, and other metadata sources.",
    no_args_is_help=True,
)
console = Console()
err_console = Console(stderr=True)


class ReportFormat(StrEnum):
    """Output format for seeding reports."""

    MD = "md"
    JSON = "json"
    ALL = "all"
    NONE = "none"


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"dartfx-fairschema {__version__}")
        raise typer.Exit()


@app.callback()
def main_callback(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            callback=_version_callback,
            is_eager=True,
            help="Show the dartfx-fairschema CLI version and exit.",
        ),
    ] = False,
) -> None:
    """FAIR Schema Toolkit command-line interface."""
    _ = version


def _derive_report_stem(output_path: Path) -> Path:
    name = output_path.name
    if name.lower().endswith(".fair.json"):
        return output_path.parent / name[: -len(".fair.json")]
    return output_path.parent / output_path.stem


def _write_reports(report: SeedingReport, output_path: Path, report_format: ReportFormat) -> list[Path]:
    written: list[Path] = []
    if report_format == ReportFormat.NONE:
        return written

    stem_path = _derive_report_stem(output_path)
    if report_format in (ReportFormat.MD, ReportFormat.ALL):
        md_path = Path(f"{stem_path}.fair.report.md")
        md_path.write_text(report.to_markdown(), encoding="utf-8")
        written.append(md_path)
    if report_format in (ReportFormat.JSON, ReportFormat.ALL):
        json_path = Path(f"{stem_path}.fair.report.json")
        json_path.write_text(report.to_json() + "\n", encoding="utf-8")
        written.append(json_path)
    return written


def _render_seed_summary(report: SeedingReport, output_path: Path, report_paths: list[Path]) -> None:
    mode_label = f"Enriched existing ({report.strategy})" if report.enriched_existing else "Created new schema"
    summary_table = Table(show_header=False, box=None, padding=(0, 2))
    summary_table.add_column("Field", style="bold cyan")
    summary_table.add_column("Value")

    summary_table.add_row("Flavor", report.flavor)
    summary_table.add_row("Mode", mode_label)
    summary_table.add_row("Output", str(output_path))
    summary_table.add_row(
        "Variables",
        f"{report.total_variables} (+{report.variables_added} added, {report.variables_updated} updated)",
    )
    summary_table.add_row(
        "CodeLists ($defs)",
        f"{report.deduplicated_codelist_count} extracted "
        f"({report.codelist_duplicates_removed} duplicates removed, {report.codelist_reduction_pct:.1f}%)",
    )
    if report.raw_question_count > 0 or report.deduplicated_question_count > 0:
        summary_table.add_row(
            "Questions ($defs)",
            f"{report.deduplicated_question_count} extracted "
            f"({report.question_duplicates_removed} duplicates removed, {report.question_reduction_pct:.1f}%)",
        )
    if report.qa_grade is not None:
        score_txt = f"{report.qa_score:.1f}%" if report.qa_score is not None else "-"
        summary_table.add_row("QA Profile", f"{report.qa_profile} -> Grade {report.qa_grade} ({score_txt})")
    if report.sidecar_files:
        summary_table.add_row("Sidecars", str(len(report.sidecar_files)) + " linked")
    if report.conflicts:
        summary_table.add_row("Conflicts", str(len(report.conflicts)))
    for rp in report_paths:
        summary_table.add_row("Report", str(rp))

    console.print(Panel(summary_table, title="FAIR Schema Seeding Complete", border_style="green"))


@app.command()
def seed(
    input_path: Annotated[
        Path,
        typer.Argument(
            help="Source metadata or data path (DDI-Codebook XML, QSV schema/stats/pschema/CSV, or directory)."
        ),
    ],
    output: Annotated[
        Path | None,
        typer.Option(
            "--output",
            "-o",
            help="Target .fair.json path (defaults to <input_stem>.fair.json; enriches if file already exists).",
        ),
    ] = None,
    flavor: Annotated[
        MetadataFlavor,
        typer.Option("--flavor", "-f", help="Incoming metadata flavor (auto-detected by default)."),
    ] = MetadataFlavor.AUTO,
    strategy: Annotated[
        MergeStrategy,
        typer.Option("--strategy", help="Merge strategy when enriching an existing .fair.json file."),
    ] = MergeStrategy.ENRICH,
    agency: Annotated[
        str | None,
        typer.Option("--agency", help="Agency identifier for URN generation (e.g., org.example)."),
    ] = None,
    schema_version: Annotated[
        str | None,
        typer.Option("--version", help="Dataset/schema semantic version (e.g., 1.0.0)."),
    ] = None,
    identifier: Annotated[
        str | None,
        typer.Option("--identifier", help="Explicit dataset identifier override for URN generation."),
    ] = None,
    id_strategy: Annotated[
        IdStrategy,
        typer.Option("--id-strategy", help="URN identifier generation strategy."),
    ] = IdStrategy.HIERARCHICAL,
    lang: Annotated[
        str,
        typer.Option("--lang", help="Default ISO 639-1 language code for untagged text."),
    ] = "en",
    no_dedup: Annotated[
        bool,
        typer.Option("--no-dedup", help="Disable CodeList and QuestionItem deduplication into $defs."),
    ] = False,
    stats_format: Annotated[
        StatsExportFormat,
        typer.Option("--stats-format", help="Export format for DDI summary statistics/frequencies sidecars."),
    ] = StatsExportFormat.CSV,
    stats_dir: Annotated[
        Path | None,
        typer.Option("--stats-dir", help="Directory for exported DDI statistics/frequency sidecars."),
    ] = None,
    qa_profile: Annotated[
        str,
        typer.Option(
            "--qa-profile",
            help="DDI-Codebook QA profile (recommended, cdif, schema, custom YAML path, or 'none').",
        ),
    ] = "recommended",
    run_qsv: Annotated[
        bool,
        typer.Option("--run-qsv", help="Run QSV CLI commands if sidecars are missing on a CSV input."),
    ] = False,
    moarstats: Annotated[
        bool,
        typer.Option("--moarstats", help="Run 'qsv moarstats --advanced' when seeding from a CSV file."),
    ] = False,
    fresh: Annotated[
        bool,
        typer.Option("--fresh", help="Overwrite target .fair.json from scratch instead of enriching if it exists."),
    ] = False,
    report: Annotated[
        ReportFormat,
        typer.Option("--report", help="Seeding report output format written next to the schema."),
    ] = ReportFormat.MD,
) -> None:
    """Seed a new `.fair.json` schema or enrich an existing one from external metadata."""
    options = SeedingOptions(
        flavor=flavor,
        strategy=strategy,
        agency=agency,
        version=schema_version,
        identifier=identifier,
        id_strategy=id_strategy,
        default_language=lang,
        deduplicate=not no_dedup,
        harmonize_questions=not no_dedup,
        stats_format=stats_format,
        stats_dir=stats_dir,
        qa_profile=qa_profile,
        run_qsv=run_qsv,
        moarstats=moarstats,
        fresh=fresh,
    )

    try:
        resolved_output = derive_fair_output_path(input_path, output)
        _schema, seed_report = seed_schema(input_path, resolved_output, options)
        written_reports = _write_reports(seed_report, resolved_output, report)
    except (FileNotFoundError, ValueError, ImportError, NotImplementedError, RuntimeError) as exc:
        err_console.print(f"[bold red]Error:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    _render_seed_summary(seed_report, resolved_output, written_reports)


@app.command()
def inspect(
    schema_path: Annotated[
        Path,
        typer.Argument(help="Path to an existing .fair.json schema file to inspect."),
    ],
) -> None:
    """Inspect a FAIR Data Schema (.fair.json) and summarize variables, `$defs`, QA, and links."""
    if not schema_path.is_file():
        err_console.print(f"[bold red]Error:[/bold red] Schema file not found: '{schema_path}'")
        raise typer.Exit(code=1)

    try:
        schema = DatasetSchema.from_file(schema_path)
    except Exception as exc:
        err_console.print(f"[bold red]Error reading schema:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    props = schema.properties or {}
    defs = schema.defs or {}
    links = schema.links or []
    quality = schema.fair_quality or []

    info = Table(show_header=False, box=None, padding=(0, 2))
    info.add_column("Key", style="bold cyan")
    info.add_column("Value")
    info.add_row("File", str(schema_path))
    info.add_row("$id", schema.id or "-")
    info.add_row("Title", str(schema.title) if schema.title is not None else "-")
    info.add_row("Variables", str(len(props)))
    info.add_row("Definitions ($defs)", str(len(defs)))
    info.add_row("Links", str(len(links)))
    if quality:
        first_q = quality[0]
        grade = first_q.get("grade", "-")
        score = first_q.get("overallScore", "-")
        info.add_row("Quality (fair:quality)", f"Grade {grade} ({score}%) [{first_q.get('profileId', '-')}]")

    console.print(Panel(info, title="FAIR Data Schema Summary", border_style="blue"))

    if props:
        var_table = Table(title="Variables", show_lines=False)
        var_table.add_column("Name", style="bold")
        var_table.add_column("Type")
        var_table.add_column("Scale")
        var_table.add_column("Refs ($defs)")

        for name, node in list(props.items())[:25]:
            refs: list[str] = []
            if node.ref:
                refs.append(node.ref)
            if node.all_of:
                refs.extend(sub.ref for sub in node.all_of if sub.ref)
            var_table.add_row(
                name,
                str(node.type) if node.type is not None else "-",
                str(node.fair_measurement_scale) if node.fair_measurement_scale is not None else "-",
                ", ".join(refs) if refs else "-",
            )
        console.print(var_table)


@app.command()
def qa(
    schema_path: Annotated[
        Path,
        typer.Argument(help="Path to a .fair.json schema file to validate and evaluate."),
    ],
    profile: Annotated[
        str,
        typer.Option(
            "--profile",
            "-p",
            help=(
                "Level 2 QA profile (recommended, cdif, ai-ready, schema, "
                "ddi-c, ddi-l, ddi-cdi, croissant, dcat, or custom YAML path)."
            ),
        ),
    ] = "recommended",
    strict: Annotated[
        bool,
        typer.Option("--strict/--no-strict", help="Reject unrecognized 'fair:' keywords during Level 1 validation."),
    ] = True,
    update_schema: Annotated[
        bool,
        typer.Option("--update-schema", help="Write the Level 2 QA result back into root 'fair:quality'."),
    ] = False,
    report: Annotated[
        ReportFormat,
        typer.Option("--report", help="Optional QA report format written alongside the schema."),
    ] = ReportFormat.NONE,
) -> None:
    """Run two-level validation (Level 1 schema/pointers + Level 2 QA profile) on a .fair.json file."""
    if not schema_path.is_file():
        err_console.print(f"[bold red]Error:[/bold red] Schema file not found: '{schema_path}'")
        raise typer.Exit(code=1)

    from dartfx.fairschema.qa import evaluate_fair_schema

    try:
        schema = DatasetSchema.from_file(schema_path)
        qa_report = evaluate_fair_schema(
            schema,
            profile=profile,
            strict=strict,
            stamp_quality=update_schema,
        )
    except Exception as exc:
        err_console.print(f"[bold red]Error running QA:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    if update_schema:
        schema.to_file(schema_path)

    if report != ReportFormat.NONE:
        stem_path = _derive_report_stem(schema_path)
        if report in (ReportFormat.MD, ReportFormat.ALL):
            Path(f"{stem_path}.fair.qa.md").write_text(qa_report.to_markdown(), encoding="utf-8")
        if report in (ReportFormat.JSON, ReportFormat.ALL):
            Path(f"{stem_path}.fair.qa.json").write_text(qa_report.model_dump_json(indent=2) + "\n", encoding="utf-8")

    summary = Table(show_header=False, box=None, padding=(0, 2))
    summary.add_column("Check", style="bold cyan")
    summary.add_column("Result")
    l1_badge = "[green]PASS[/green]" if qa_report.valid else "[red]FAIL[/red]"
    summary.add_row("Level 1 (Schema & Pointers)", l1_badge)
    if qa_report.quality is not None:
        q = qa_report.quality
        summary.add_row("Level 2 Profile", f"{q.profile_id} ({q.profile_name})")
        summary.add_row("Quality Grade", f"[bold]{q.grade}[/bold] ({q.overall_score:.1f}% · {q.status})")
        summary.add_row("Findings", f"errors={q.errors_count}, warnings={q.warnings_count}, infos={q.infos_count}")

    border = "green" if qa_report.valid else "red"
    console.print(Panel(summary, title="FAIR Schema Two-Level QA", border_style=border))

    if qa_report.quality is not None and qa_report.quality.dimensions:
        dim_table = Table(title="Quality Dimensions", show_lines=False)
        dim_table.add_column("Dimension", style="bold")
        dim_table.add_column("Score", justify="right")
        dim_table.add_column("Checks", justify="right")
        dim_table.add_column("Status")
        for dim in qa_report.quality.dimensions.values():
            dim_table.add_row(dim.label, f"{dim.score:.1f}%", f"{dim.passed_checks}/{dim.total_checks}", dim.status)
        console.print(dim_table)

    if qa_report.quality is not None and qa_report.quality.findings:
        f_table = Table(title="QA Findings", show_lines=False)
        f_table.add_column("Severity")
        f_table.add_column("Rule")
        f_table.add_column("Location")
        f_table.add_column("Message")
        for finding in qa_report.quality.findings[:25]:
            f_table.add_row(finding.severity.value, finding.rule_id, finding.location, finding.message)
        console.print(f_table)

    if not qa_report.valid:
        for err in [*qa_report.schema_errors, *qa_report.strict_keyword_errors, *qa_report.pointer_errors]:
            err_console.print(f"[red]L1 Error:[/red] {err}")
        raise typer.Exit(code=1)


def _write_export_reports(report: ExportReport, output_path: Path, report_format: ReportFormat) -> list[Path]:
    written: list[Path] = []
    if report_format == ReportFormat.NONE:
        return written

    stem_path = output_path.parent / output_path.stem
    if report_format in (ReportFormat.MD, ReportFormat.ALL):
        md_path = Path(f"{stem_path}.export.report.md")
        md_path.write_text(report.to_markdown(), encoding="utf-8")
        written.append(md_path)
    if report_format in (ReportFormat.JSON, ReportFormat.ALL):
        json_path = Path(f"{stem_path}.export.report.json")
        json_path.write_text(report.to_json() + "\n", encoding="utf-8")
        written.append(json_path)
    return written


def _render_export_summary(report: ExportReport, output_path: Path, report_paths: list[Path]) -> None:
    summary_table = Table(show_header=False, box=None, padding=(0, 2))
    summary_table.add_column("Field", style="bold cyan")
    summary_table.add_column("Value")

    summary_table.add_row("Flavor", report.flavor)
    summary_table.add_row("Output", str(output_path))
    summary_table.add_row("URN", report.urn or "-")
    summary_table.add_row("Variables", str(report.total_variables))
    summary_table.add_row("CodeLists", f"{report.codelist_count} ({report.category_count} categories)")
    if report.question_count > 0:
        summary_table.add_row("Questions", str(report.question_count))
    if report.variable_group_count > 0:
        summary_table.add_row("Variable Groups", str(report.variable_group_count))
    if report.statistics_hydrated > 0 or report.frequencies_hydrated > 0:
        summary_table.add_row(
            "Hydrated Stats",
            f"{report.statistics_hydrated} summary, {report.frequencies_hydrated} frequencies",
        )
    if report.shacl_conforms is not None:
        badge = "[green]PASS[/green]" if report.shacl_conforms else "[yellow]WARN (Non-conforming)[/yellow]"
        summary_table.add_row("SHACL Validation", badge)
    for rp in report_paths:
        summary_table.add_row("Report", str(rp))

    console.print(Panel(summary_table, title="FAIR Schema Export Complete", border_style="green"))


@app.command()
def export(
    schema_path: Annotated[
        Path,
        typer.Argument(help="Path to the input .fair.json schema file."),
    ],
    flavor: Annotated[
        ExportFlavor,
        typer.Option("--flavor", "-f", help="Target export flavor (ddi-c, ddi-l, ddi-cdi)."),
    ] = ExportFlavor.DDI_CODEBOOK,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Target output file path (auto-derived from input stem if omitted)."),
    ] = None,
    agency: Annotated[
        str | None,
        typer.Option("--agency", help="Agency identifier override for DDI URNs (e.g., org.example)."),
    ] = None,
    schema_version: Annotated[
        str | None,
        typer.Option("--version", help="Semantic version override for DDI URNs (e.g., 1.0.0)."),
    ] = None,
    identifier: Annotated[
        str | None,
        typer.Option("--identifier", help="Explicit dataset identifier override for DDI URNs."),
    ] = None,
    id_strategy: Annotated[
        IdStrategy,
        typer.Option("--id-strategy", help="URN identifier generation strategy."),
    ] = IdStrategy.HIERARCHICAL,
    lang: Annotated[
        str,
        typer.Option("--lang", help="Default ISO 639-1 language code for untagged text."),
    ] = "en",
    ddi_version: Annotated[
        DdiLifecycleVersion,
        typer.Option("--ddi-version", help="DDI-Lifecycle version (3.3 or 4.0) when --flavor ddi-l."),
    ] = DdiLifecycleVersion.DDI_3_3,
    ddi_format: Annotated[
        DdiLifecycleFormat,
        typer.Option("--ddi-format", help="DDI-Lifecycle output format (xml, fragments, json, jsonl)."),
    ] = DdiLifecycleFormat.XML,
    rdf_format: Annotated[
        RdfSerializationFormat,
        typer.Option("--rdf-format", help="RDF serialization format (turtle, json-ld, xml, nt) when --flavor ddi-cdi."),
    ] = RdfSerializationFormat.TURTLE,
    skos: Annotated[
        bool,
        typer.Option("--skos/--no-skos", help="Use SKOS ConceptSchemes (or native DDI-CDI CodeLists) in ddi-cdi."),
    ] = True,
    validate_shacl: Annotated[
        bool,
        typer.Option("--validate-shacl", help="Run DDI-CDI SHACL validation during --flavor ddi-cdi export."),
    ] = False,
    include_stats: Annotated[
        bool,
        typer.Option("--include-stats/--no-stats", help="Hydrate linked CSV/Parquet stats and frequency sidecars."),
    ] = True,
    report: Annotated[
        ReportFormat,
        typer.Option("--report", help="Optional export report format written next to the exported file."),
    ] = ReportFormat.NONE,
) -> None:
    """Export a FAIR Data Schema (.fair.json) to DDI-Codebook, DDI-Lifecycle, or DDI-CDI."""
    if not schema_path.is_file():
        err_console.print(f"[bold red]Error:[/bold red] Schema file not found: '{schema_path}'")
        raise typer.Exit(code=1)

    options = ExportOptions(
        flavor=flavor,
        agency=agency,
        version=schema_version,
        identifier=identifier,
        id_strategy=id_strategy,
        default_language=lang,
        include_stats=include_stats,
        ddi_lifecycle_version=ddi_version,
        ddi_lifecycle_format=ddi_format,
        rdf_format=rdf_format,
        use_skos=skos,
        validate_shacl=validate_shacl,
    )

    try:
        resolved_output = derive_export_output_path(schema_path, options, output)
        _payload, exp_report = export_schema(schema_path, resolved_output, options)
        written_reports = _write_export_reports(exp_report, resolved_output, report)
    except (FileNotFoundError, ValueError, ImportError, NotImplementedError, RuntimeError) as exc:
        err_console.print(f"[bold red]Error:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    _render_export_summary(exp_report, resolved_output, written_reports)


@app.command()
def version() -> None:
    """Print the installed dartfx-fairschema version."""
    console.print(f"dartfx-fairschema {__version__}")


if __name__ == "__main__":
    app()
