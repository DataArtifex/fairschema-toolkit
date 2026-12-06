# Technical Implementation

This document describes the technical architecture and implementation details of `fairschema-toolkit` (`dartfx-fairschema`).

## Architecture Overview

`fairschema-toolkit` provides type-safe Pydantic models and functional utilities for inspecting, authoring, and manipulating FAIR-extended JSON Schemas based on the [FAIR Data JSON Schema](https://highvaluedata.net/fair-data-schema) specification.

```
fairschema-toolkit/
├── src/dartfx/fairschema/
│   ├── __about__.py        # Package version metadata (source of truth)
│   ├── __init__.py         # Public API exports
│   ├── cli.py              # Typer CLI (seed, inspect, qa, export, version)
│   ├── constants.py        # Dialect URIs, prefixes, and defaults
│   ├── exporters/          # Outbound standards exporters
│   │   ├── __init__.py     # Exporter factory (create_exporter) and orchestration (export_schema)
│   │   ├── base.py         # BaseExporter, ExportOptions, ExportReport, ExportFlavor, path helpers
│   │   ├── ddi_common.py   # Shared FAIR-to-DDI lifecycle extraction & Polars sidecar hydration
│   │   ├── ddi_codebook.py # DdiCodebookExporter (DDI-Codebook 2.6 XML)
│   │   ├── ddi_lifecycle.py# DdiLifecycleExporter (DDI-L 3.3 XML/fragments & DDI 4.0 JSON/JSONL/XML)
│   │   └── ddi_cdi.py      # DdiCdiExporter (DDI-CDI 1.0 RDF Turtle/JSON-LD, Cascade, SHACL)
│   ├── models.py           # Pydantic 2.x models (SchemaNode, DatasetSchema, FAIRAnnotation, helpers)
│   ├── py.typed            # PEP 561 typing marker
│   ├── qa/                 # Two-level validation & profile-based QA engine
│   │   ├── __init__.py     # Public QA exports
│   │   ├── models.py       # SchemaValidationReport, FairQualityAssessment, ProfileDefinition, QAFinding
│   │   ├── runner.py       # Level 1 validator, duplicate codelist detection, Level 2 YAML runner
│   │   └── builtin/        # Built-in YAML profiles (recommended, cdif, ai_ready, schema, ddi_c, ddi_l, ddi_cdi, croissant, dcat)
│   ├── schema.py           # Dialect inspection, annotation extraction, enrichment, and schema merging
│   └── seeders/
│       ├── __init__.py     # Seeder factory (create_seeder) and orchestration (seed_schema)
│       ├── base.py         # BaseSeeder, SeedingOptions, SeedingReport, detect_flavor, URN/path helpers
│       ├── csv.py          # CsvSeeder (runs qsv index/stats/moarstats/schema/frequency then delegates to QsvSeeder)
│       ├── ddi.py          # DdiCodebookSeeder (dartfx-ddi conversion, QA profile, Polars sidecars)
│       └── qsv.py          # QsvSeeder (dartfx-qsv bundle discovery, representation inference, linking, QA)
└── tests/
    ├── conftest.py         # Test fixtures and environment loading
    ├── test_cli.py         # CLI integration tests via typer.testing.CliRunner
    ├── test_exporters_ddi.py # DDI-Codebook, DDI-Lifecycle, and DDI-CDI exporter & CLI tests
    ├── test_fairschema.py  # Core model and annotation tests
    ├── test_qa.py          # Two-level QA, profile scoring, and codelist harmonization tests
    ├── test_seeder_csv.py  # CSV seeder QSV profiling pipeline and moarstats tests
    ├── test_seeder_ddi.py  # DDI-Codebook seeder, deduplication, QA, and sidecar tests
    └── test_seeder_qsv.py  # QSV seeder, representation inference, and two-step merge tests
```

## Core Models

### 1. `SchemaNode`
`SchemaNode` represents any node in a FAIR-extended JSON Schema. It implements:
- **Draft 2020-12 Vocabulary**: Core (`$id`, `$ref`, `$defs`), Metadata (`title`, `description`, `examples`, `links`), Validation (`type`, `enum`, `minimum`, `pattern`, etc.), Applicators (`properties`, `items`, `allOf`, `anyOf`, `oneOf`, etc.), Unevaluated properties/items, Format, and Content keywords.
- **FAIR Annotations**: Fields prefixed with `fair_` mapping directly to their `fair:` aliases (e.g., `fair_label` → `fair:label`, `fair_concept_ref` → `fair:conceptRef`, `fair_measurement_unit` → `fair:measurementUnit`, `fair_clamped` → `fair:clamped`).
- **Methods**:
  - `to_dict()`: Serializes node to JSON Schema dictionary with `fair:` keys, excluding nulls.
  - `to_json()`: Serializes node to formatted JSON string.
  - `fair_annotations`: Property extracting all `fair:` annotations into a `FAIRAnnotation` instance.

### 2. `DatasetSchema`
Subclass of `SchemaNode` representing the root schema of a FAIR dataset:
- Defaults `$schema` to the FAIR dialect URI (`https://highvaluedata.net/fair-data-schema/dev`).
- Factory methods:
  - `from_dict(data: dict[str, Any]) -> DatasetSchema`
  - `from_json(text: str) -> DatasetSchema`
  - `from_file(path: str | Path) -> DatasetSchema`
- Persistence method:
  - `to_file(path: str | Path, indent: int = 2) -> None`

### 3. `FAIRAnnotation`
A focused Pydantic `BaseModel` for working exclusively with FAIR metadata annotations:
- Supports all 42 FAIR vocabulary properties (`label`, `concept`, `conceptRef`, `measurementUnit`, `temporalCoverage`, `license`, `clamped`, `sentinel`, etc.).
- Accommodates unmodeled/custom extensions via `__pydantic_extra__` and the `extra` accessor property.
- Serializes cleanly back to `fair:` prefixed dictionaries via `to_dict()`.

### 4. Supporting Helper Models
- `TemporalCoverage`: ISO-8601 interval representation (`start`, `end`, `description`).
- `DatasetRelation`: Structured dataset and variable relationship links (`relationType`, `targetRef`, `sourceVariables`, `targetVariables`).
- `ChecksumObject`: Bit-level checksum metadata (`algorithm`, `algorithmRef`, `value`).
- `LinkDescriptionObject`: Hypermedia / distribution link descriptor following RFC 8288 and JSON Hyper-Schema with FAIR annotations (`href`, `rel`, `targetMediaType`, `fair:byteSize`, `fair:checksum`, `fair:compressFormat`).

## Utilities (`schema.py`)

- `is_fair_schema(schema)`: Tests whether a schema specifies the FAIR dialect URI or contains any `fair:` annotations. Accepts either dictionaries or `SchemaNode` instances.
- `extract_fair_annotations(schema_obj)`: Extracts all `fair:` annotations from a schema node into a `FAIRAnnotation` instance.
- `annotate_property(schema_node, ...)`: Pure functional helper that produces an enriched copy of a property or node dictionary with specified FAIR annotations.
- `merge_i18n_strings(existing, incoming, strategy, default_lang)`, `merge_schema_nodes(...)`, `merge_schemas(target, source, strategy)`: Multi-strategy (`enrich`, `overwrite`, `strict`) non-destructive merging across `I18nString`, `$defs`, `properties`, `links`, `fair:quality`, `fair:identifiers`, and `fair:contributors`.

## Seeding & Enrichment Engine (`seeders/`)

- **Flavor Auto-Detection (`seeders/base.py`)**: `detect_flavor()` sniffs file extensions, JSON/JSONL structures, and XML namespaces to dispatch `csv` (standalone `.csv` without existing QSV sidecars), `ddi-c`, `qsv`, or identify upcoming flavors (`ddi-l`, `ddi-cdi`, `croissant`).
- **CSV Seeder (`seeders/csv.py`)**:
  - Profiles a raw `.csv` file using `dartfx.qsv.cmd` (`index`, `stats -E --stats-jsonl --infer-dates --infer-boolean`, optional `moarstats --advanced`, `schema`, and `frequency --limit 0 --unq-limit 1` without transposing), then delegates to `QsvSeeder` to build and link the `.fair.json` schema.
- **DDI-Codebook Seeder (`seeders/ddi.py`)**:
  - Uses `dartfx.ddi.ddicodebook.converters.CodebookToLifecycleConverter` to parse DDI-C 2.5/2.6 XML and deduplicate repeated `CodeList` and `QuestionItem` definitions.
  - Extracts all `CodeList` and `QuestionItem` definitions into root `$defs`, linking variables via `$ref` or `allOf`, while marking missing values with `fair:sentinel`.
  - Runs `analyze_ddic_profile()` to record metadata QA results in root `fair:quality`.
  - Exports DDI `<sumStat>` and `<catStat>` empirical distributions to CSV/Parquet sidecar files via Polars and links them in root `links` rather than bloating `.fair.json`.
- **QSV Seeder (`seeders/qsv.py`)**:
  - Auto-discovers sibling QSV artifacts (`.schema.json`, `.pschema.json`, `.stats.*.jsonl`/`.csv`, `.freq.*.jsonl`/`.csv`) sharing the dataset stem and uses them to infer JSON types, nullability, bounds, lengths, formats, and `fair:measurementScale`.
  - Extracts and deduplicates all code lists (from `enum` or low-cardinality frequency tables) into `$defs` with sentinel detection.
  - Links existing CSV, stats, frequency, and schema files in root `links` without generating redundant stats or frequency files.
- **Reporting & CLI (`cli.py`)**:
  - `SeedingReport` and `ExportReport` export structured JSON (`to_json()`), dicts (`to_dict()`), and Markdown summaries (`to_markdown()`).
  - `dartfx-fairschema seed` writes `<stem>.fair.json` (auto-enriching existing output unless `--fresh` is passed) and optional `.fair.report.md` / `.fair.report.json`.
  - `dartfx-fairschema inspect` renders a Rich summary of any `.fair.json` file.
  - `dartfx-fairschema qa` executes two-level validation and profile scoring, optionally stamping root `fair:quality` (`--update-schema`) and writing Markdown/JSON reports.
  - `dartfx-fairschema export` converts `.fair.json` schemas to DDI-Codebook (`ddi-c`), DDI-Lifecycle (`ddi-l`), or DDI-CDI (`ddi-cdi`) with optional `.export.report.md`/`.json`.

## Outbound Exporters (`exporters/`)

- **Shared Intermediate Extraction (`exporters/ddi_common.py`)**: `schema_to_lifecycle_document()` translates root `DatasetSchema` metadata, `#/$defs` code lists and questions, `fair:classification` variable groups, hypermedia `links` physical files, and linked CSV/Parquet statistics/frequencies sidecars (via Polars, deduplicated across CSV/Parquet pairs) into a DDI `ConvertedLifecycleDocument` + `DdiExtractionBundle`.
- **DDI-Codebook 2.6 Exporter (`exporters/ddi_codebook.py`)**: `DdiCodebookExporter` constructs a `dartfx.ddi.ddicodebook.model.codeBookType` and serializes DDI-C 2.6 XML, re-expanding shared `#/$defs` `CodeList` and `QuestionItem` definitions onto each `<var>`, separating substantive/clamped ranges (`<valrng>`) from sentinel ranges (`<invalrng>`) and missing codes (`missing="Y"`), and hydrating `<sumStat>` and `<catStat>`.
- **DDI-Lifecycle Exporter (`exporters/ddi_lifecycle.py`)**: `DdiLifecycleExporter` delegates to `Ddi33XmlBuilder` (DDI 3.3 canonical XML or `<ddi:FragmentInstance>` streams) and `Ddi4ModelAssembler` (DDI 4.0 RC1 `ItemContainer` JSON, JSONL, or XML).
- **DDI-CDI 1.0 Exporter (`exporters/ddi_cdi.py`)**: `DdiCdiExporter` generates a DDI-CDI 1.0 resource graph via `codebook_to_cdif()` (supporting both SKOS `ConceptScheme`/`Concept` and native DDI-CDI `CodeList`/`CategorySet`/`Code`/`Category`/`Notation`), enriches `InstanceVariable` with `simpleUnitOfMeasure`, `uses_Concept`, `sameAs`, and `measures` (`UnitType`/`Universe`/`Population`), materializes explicit `RepresentedVariable` and `ConceptualVariable` cascade nodes linked by `VariableRelationship`, serializes to Turtle / JSON-LD / RDF-XML / N-Triples via `rdflib`, and optionally validates against `model_1_0_0.shacl.ttl` (`--validate-shacl`).

## Two-Level Quality Assurance (`qa/`)

- **Level 1 (`validate_level1_schema`)**: Validates JSON Schema Draft 2020-12 meta-schema conformance via `jsonschema`, verifies strict `fair:` annotation keyword names against `KNOWN_FAIR_KEYWORDS`, and resolves internal `$ref` JSON Pointers across nested schemas and `$defs`.
- **Level 2 (`evaluate_qa_profile` / `evaluate_fair_schema`)**: Executes declarative YAML profiles (`recommended`, `cdif`, `ai-ready`, `schema`, `ddi-c`, `ddi-l`, `ddi-cdi`, `croissant`, `dcat`, or custom YAML paths) across root context, variables (`properties` and nested `data-product` child tables), and `$defs` reuse — including DDI URN (`ddi_urn`), Semantic Versioning (`semver`), persistent URI (`valid_uri`), and distribution link (`links_have_distribution`) checks — producing dimension scores, actionable findings with JSON Pointer locations, an A–F quality grade (`calculate_quality_grade`), and `FairQualityAssessment.to_fair_quality_entry()` records compatible with root `fair:quality`.
- **Codelist Harmonization (`find_duplicate_inline_codelists`, `harmonize_inline_codelists`)**: Detects duplicated inline `enum` / `oneOf` code lists across variables and promotes them into shared root `$defs` entries linked via `$ref` or `allOf`.
