# FAIR Schema Toolkit

[![Development Status](https://img.shields.io/badge/status-early%20release-orange.svg)](https://github.com/DataArtifex/fairschema-toolkit)
[![Documentation](https://img.shields.io/badge/docs-blue)](https://www.dataartifex.org/fairschema-toolkit/)
[![Ask DeepWiki](https://img.shields.io/badge/Ask%20DeepWiki-AI%20Docs-5C54E5)](https://deepwiki.com/DataArtifex/fairschema-toolkit)
[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)
[![Package Status](https://img.shields.io/badge/PyPI-not%20published-lightgrey)](https://github.com/DataArtifex/fairschema-toolkit)
[![CI](https://github.com/DataArtifex/fairschema-toolkit/actions/workflows/test.yml/badge.svg)](https://github.com/DataArtifex/fairschema-toolkit/actions/workflows/test.yml)
[![Code style: Ruff](https://img.shields.io/badge/code%20style-ruff-261230.svg?logo=ruff&logoColor=D7FF64)](https://github.com/astral-sh/ruff)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit)](https://github.com/pre-commit/pre-commit)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE.txt)
[![Contributor Covenant](https://img.shields.io/badge/Contributor%20Covenant-2.1-4baaaa.svg)](CODE_OF_CONDUCT.md)

**This project is in its early development stages. Stability is not guaranteed, and documentation is limited. We welcome your feedback and contributions.**

## Overview

FAIR Schema Toolkit (`dartfx-fairschema`) is a Python toolkit for working with FAIR Data JSON Schemas, semantic metadata, and annotations within the Data Artifex ecosystem. It provides models, utilities, and validation helpers for authoring, inspecting, and manipulating FAIR-annotated schemas.

## Bootstrapping a New Project

1. **Rename the Project**: If you are using this repository as a template, run the included rename script to set your project and package names:

```bash
./rename.sh "my-project-name" "my_package_name"
```

2. **Register with DeepWiki**: To ensure your documentation is indexed and discoverable by AI agents, register your new repository at [DeepWiki.com](https://deepwiki.com/).

## Installation

This project recommends using [uv](https://github.com/astral-sh/uv) for fast and reliable Python package management.

### Using uv (Recommended)

To set up the development environment with `uv`:

```bash
# Install dependencies and create virtual environment
uv sync
```

### Using Hatch

You can also use [Hatch](https://hatch.pypa.io/) directly:

```bash
# Run tests
hatch run test

# Enter the default shell
hatch shell
```

### Local Installation

For traditional installation:

```bash
pip install -e .
```

## Development

### Version Management
Versions are managed dynamically in `src/dartfx/fairschema/__about__.py`. You can use `hatch version` to view or bump the version.

### Secret Management
For local development, create a `.env` file in the root directory. This file is git-ignored and can be used to store local API keys or configuration. These are automatically loaded by the test suite.

### Running Tests
```bash
uv run pytest
```

### Building Documentation
```bash
hatch run docs:build
```

## Usage

### Core Schema Helpers

```python
from dartfx.fairschema import (
    annotate_property,
    extract_fair_annotations,
    is_fair_schema,
)

# Inspect a schema
is_fair = is_fair_schema({"$schema": "https://highvaluedata.net/fair-data-schema"})

# Annotate a property
property_schema = annotate_property(
    {"type": "number"},
    label="Temperature",
    measurement_unit="deg_C",
    concept="Air Temperature",
)
```

### Seeding & Enriching `.fair.json` Schemas

Install optional extras depending on metadata sources you want to ingest:

```bash
uv pip install "dartfx-fairschema[all]"   # installs dartfx-ddi and dartfx-qsv
```

Use the unified `dartfx-fairschema` CLI (`seed` auto-detects incoming flavor `csv` / `ddi-c` / `qsv` and automatically enriches if the target `.fair.json` already exists unless `--fresh` is passed):

```bash
# 1. Seed a FAIR schema directly from a CSV file (runs qsv index, stats, optional --moarstats, schema, frequency)
dartfx-fairschema seed person.csv --agency org.example --version 1.0.0 --moarstats

# 2. Seed a FAIR schema from an existing QSV bundle (links existing stats/frequencies without regenerating them)
dartfx-fairschema seed survey.csv.schema.json --output survey.fair.json --agency fr.cdsp --version 1.0.0

# 2. Enrich the same survey.fair.json with bilingual DDI-Codebook metadata, QA profile, and Polars stats/freq sidecars
dartfx-fairschema seed survey.xml --output survey.fair.json --stats-format parquet --report all

# 3. Inspect a generated .fair.json schema
dartfx-fairschema inspect survey.fair.json

# 4. Run Level 1 + Level 2 profile-based Quality Assurance (and stamp fair:quality)
dartfx-fairschema qa survey.fair.json --profile recommended --update-schema --report md

# 5. Export a .fair.json schema to DDI-Codebook 2.6, DDI-Lifecycle (3.3 / 4.0), or DDI-CDI 1.0
dartfx-fairschema export survey.fair.json --flavor ddi-c -o survey.ddi-c.xml
dartfx-fairschema export survey.fair.json --flavor ddi-l --ddi-version 3.3 -o survey.ddi-l.xml
dartfx-fairschema export survey.fair.json --flavor ddi-l --ddi-version 4.0 --ddi-format json -o survey.ddi4.json
dartfx-fairschema export survey.fair.json --flavor ddi-cdi --rdf-format turtle --validate-shacl -o survey.ddi-cdi.ttl
```

Or invoke seeding, QA, or DDI export programmatically from Python:

```python
from dartfx.fairschema import (
    ExportFlavor,
    ExportOptions,
    SeedingOptions,
    StatsExportFormat,
    evaluate_fair_schema,
    export_schema,
    seed_schema,
)

schema, report = seed_schema(
    "survey.xml",
    output_path="survey.fair.json",
    options=SeedingOptions(
        agency="fr.cdsp",
        version="1.0.0",
        stats_format=StatsExportFormat.BOTH,
        qa_profile="recommended",
    ),
)
print(report.to_markdown())

qa_report = evaluate_fair_schema(schema, profile="cdif", stamp_quality=True)
print(qa_report.to_markdown())

ddi_xml, export_report = export_schema(
    schema,
    output_path="survey.ddi-c.xml",
    options=ExportOptions(flavor=ExportFlavor.DDI_CODEBOOK),
)
print(export_report.to_markdown())
```

### Multi-Specification Crosswalks (`dartfx-crosswalk`)

For multi-specification conversions between `.fair.json` and DCAT, MLCommons Croissant (1.0 / 1.1), CDIF, Socrata, or DDI—including declarative loss/fidelity diagnostics and compatibility matrices—use [`dartfx-crosswalk`](https://github.com/DataArtifex/crosswalk-toolkit) (`dartfx-xwalk`). `dartfx-crosswalk` builds on `dartfx-fairschema` (keeping dependencies strictly acyclic) and delegates its `fairschema -> ddi-l` and `fairschema -> ddi-cdi` direct bridges to `dartfx-fairschema[ddi]`.

## Contributing

Contributions are welcome! Please see [CONTRIBUTING.md](./CONTRIBUTING.md) for guidelines and information on how to get started.

## Unified `ValidationReport` Entry Point

`validate_fairschema(data, *, profile="recommended", strict=False, include_profile=True, max_issues=200)` executes Level 1 (JSON Schema + strict `fair:` dialect + `$ref` pointers) and Level 2 (YAML QA profile) checks and returns a shared `dartfx.utils.validation.ValidationReport` (JSON / Markdown).
