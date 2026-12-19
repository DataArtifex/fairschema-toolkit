# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.1] - 2026-12-19

### Added
- Added `min_severity` filtering support to `validate_fairschema()` in `dartfx.fairschema.qa.runner`.

### Changed
- Updated built-in `recommended.yaml` QA profile rules.

## [0.3.0] - 2026-12-12

### Added
- Added `validate_fairschema() -> ValidationReport` in `dartfx.fairschema.qa` returning the shared `dartfx.utils.validation.ValidationReport` (JSON / Markdown).
- Added `dartfx-utils` dependency.

## [0.2.0] - 2026-12-06

### Added
- Documented `dartfx-crosswalk` (`dartfx-xwalk`) multi-specification crosswalk hub and `fairschema -> ddi-l` / `fairschema -> ddi-cdi` direct bridge delegation in `README.md`.

### Fixed
- Updated `pyproject.toml` optional/dev dependencies (`dartfx-ddi`, `dartfx-qsv`) to use Git URLs for clean CI resolution and narrowed `ConvertedQuestionItem | None` in `exporters/ddi_common.py` for `pyrefly`.

## [0.2.0] - 2026-11-16

### Added
- Outbound DDI exporters in `dartfx.fairschema.exporters` powered by `dartfx-ddi`:
  - `DdiCodebookExporter` (`ddi-c`): exports `.fair.json` to DDI-Codebook 2.6 XML with `#/$defs` code list and question expansion, `<valrng>` / `<invalrng>` separation, `missing="Y"` sentinels, and Polars CSV/Parquet summary/frequency sidecar hydration.
  - `DdiLifecycleExporter` (`ddi-l`): exports `.fair.json` to DDI-Lifecycle 3.3 XML/fragments and DDI 4.0 RC1 JSON, JSONL, and XML.
  - `DdiCdiExporter` (`ddi-cdi`): exports `.fair.json` to DDI-CDI 1.0 RDF (Turtle, JSON-LD, RDF/XML, N-Triples) supporting SKOS `ConceptScheme` or native CDI `CodeList`, Variable Cascade (`RepresentedVariable`, `ConceptualVariable`, `VariableRelationship`), `UnitType`/`Universe`/`Population`, and optional SHACL validation.
  - `create_exporter`, `export_schema`, `ExportOptions`, `ExportReport`, `ExportFlavor`, and `dartfx-fairschema export` Typer CLI command.
  - Built-in crosswalk/export readiness QA profiles (`ddi-c`, `ddi-l`, `ddi-cdi`, `croissant`, `dcat`) with new `ddi_urn`, `semver`, `valid_uri`, and `links_have_distribution` rule evaluators in `dartfx.fairschema.qa`.
  - Added integration and CLI test suite in `tests/test_exporters_ddi.py`.

## [0.1.0] - 2026-11-14

### Added
- Two-level Profile-Based Quality Assurance engine in `dartfx.fairschema.qa`:
  - Level 1 validation (`validate_level1_schema`) for JSON Schema Draft 2020-12 conformance, strict `fair:` keyword checks (`KNOWN_FAIR_KEYWORDS`), and internal `$ref` JSON Pointer resolution.
  - Level 2 declarative YAML QA profiles (`recommended`, `cdif`, `ai-ready`, `schema`) and custom YAML profile loading (`load_qa_profile`, `evaluate_qa_profile`, `evaluate_fair_schema`, `list_builtin_qa_profiles`, `get_builtin_qa_profile`) outputting `SchemaValidationReport` and `FairQualityAssessment` (`to_fair_quality_entry()`).
  - Inline code list deduplication and promotion helpers (`find_duplicate_inline_codelists`, `harmonize_inline_codelists`).
  - Wired QA evaluation into `QsvSeeder.seed()` (configurable via `SeedingOptions.qa_profile`) and added the `dartfx-fairschema qa` CLI command.
- Schema merging engine in `schema.py` (`merge_i18n_strings`, `merge_schema_nodes`, `merge_schemas`) supporting `enrich`, `overwrite`, and `strict` strategies.
- Metadata seeding architecture in `dartfx.fairschema.seeders`:
  - `BaseSeeder`, `SeedingOptions`, `SeedingReport` (`to_dict`, `to_json`, `to_markdown`), `detect_flavor`, `derive_fair_output_path`, and shared URN/ID helpers in `seeders/base.py`.
  - `CsvSeeder` (`seeders/csv.py`) powered by `dartfx-qsv`: profiles raw CSV files via `qsv index`, `stats -E --stats-jsonl --infer-dates --infer-boolean`, optional `moarstats --advanced` (`--moarstats`), `schema`, and `frequency` (without transpose) before delegating to `QsvSeeder`.
  - `DdiCodebookSeeder` (`seeders/ddi.py`) powered by `dartfx-ddi` and Polars: extracts all `CodeList` and deduplicated `QuestionItem` definitions to `$defs`, populates `fair:quality` from DDI-C QA profiles, preserves multilingual metadata, and writes `<sumStat>`/`<catStat>` sidecar CSV/Parquet files linked in root `links`.
  - `QsvSeeder` (`seeders/qsv.py`) powered by `dartfx-qsv`: discovers sibling `.schema.json`, `.pschema.json`, `.stats.*`, and `.freq.*` artifacts, infers representation/scale constraints, deduplicates code lists into `$defs`, and links existing sidecars without generating duplicate stats/frequency files.
  - Orchestration helpers `create_seeder` and `seed_schema`.
- Typer CLI (`dartfx-fairschema` in `cli.py`) with `seed`, `inspect`, and `version` commands, flavor auto-detection, `.fair.json` auto-enrichment, and Markdown/JSON seeding reports.
- Unit and integration test suites (`tests/test_seeder_ddi.py`, `tests/test_seeder_qsv.py`, `tests/test_cli.py`).

### Changed
- Bumped package version to `0.1.0` and added `polars`, `rich`, and `typer` dependencies plus optional `[ddi]`, `[qsv]`, and `[all]` extras in `pyproject.toml`.

## [0.0.1] - 2026-11-09

### Added
- Integrated Pydantic models based on the latest `fair-data-schema` specification:
  - `SchemaNode`: Core recursive model covering JSON Schema Draft 2020-12 and all FAIR annotations.
  - `DatasetSchema`: Root dataset schema with `$schema` dialect resolution and I/O helpers (`from_dict`, `from_json`, `from_file`, `to_file`).
  - Helper models: `TemporalCoverage`, `DatasetRelation`, `ChecksumObject`, `LinkDescriptionObject`.
  - Type aliases: `I18nString`, `I18nText`, `JsonType`.
- Modernized `FAIRAnnotation` to Pydantic `BaseModel` supporting all 42 FAIR vocabulary annotation properties and dynamic extensions.
- Expanded test suite covering schema serialization, deserialization, i18n metadata, and helper structures.

### Changed
- Renamed project from `dartfx-fairdataschema` to `fairschema-toolkit` (`dartfx-fairschema`).
- Added `pydantic>=2.10.0` to project dependencies.
