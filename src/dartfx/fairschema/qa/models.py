"""Pydantic models for two-level FAIR Schema validation and profile-based Quality Assurance."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field


class QASeverity(StrEnum):
    """Severity tier for a quality assurance finding."""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class QAProfileId(StrEnum):
    """Built-in FAIR Data JSON Schema quality assurance profiles."""

    RECOMMENDED = "recommended"
    CDIF = "cdif"
    AI_READY = "ai-ready"
    SCHEMA = "schema"
    DDI_C = "ddi-c"
    DDI_L = "ddi-l"
    DDI_CDI = "ddi-cdi"
    CROISSANT = "croissant"
    DCAT = "dcat"


class ProfileMetadata(BaseModel):
    """Metadata describing a FAIR Schema QA profile."""

    id: str = Field(description="Unique profile identifier, e.g. 'recommended', 'cdif', or 'ai-ready'.")
    name: str = Field(description="Human-readable title of the profile.")
    description: str | None = Field(default=None, description="Detailed explanation of the profile's purpose.")
    version: str = Field(default="1.0", description="Profile version.")
    target_standard: str = Field(default="FAIR Data JSON Schema", description="Target specification.")


class ProfileRule(BaseModel):
    """A single declarative constraint rule within a FAIR Schema QA profile."""

    id: str = Field(description="Unique rule identifier, e.g. 'context.missing_id'.")
    dimension: str = Field(description="Quality dimension key (e.g. 'discovery', 'data_dictionary').")
    scope: Literal["root", "property", "def", "schema"] = Field(
        default="root",
        description="Evaluation scope for the rule.",
    )
    target: str = Field(description="Target keyword(s) (pipe-separated alternatives) or specialized check name.")
    rule: Annotated[
        Literal[
            "required",
            "recommended",
            "optional",
            "min_coverage",
            "no_inline_duplicate_enums",
            "numeric_unit",
            "coded_sentinel",
            "links_have_checksum",
            "ddi_urn",
            "semver",
            "valid_uri",
            "links_have_distribution",
        ],
        Field(description="Rule evaluation mode."),
    ] = "recommended"
    min_coverage: float | None = Field(
        default=None,
        description="Minimum percentage coverage (0.0 to 100.0) across target items for 'min_coverage' rules.",
    )
    when: str | None = Field(
        default=None,
        description="Optional precondition filter (e.g. 'numeric', 'coded', 'has_links').",
    )
    severity: QASeverity = Field(default=QASeverity.WARNING, description="Issue severity when violated.")
    message: str = Field(description="Human-readable issue message when rule condition is violated.")
    remediation: str | None = Field(default=None, description="Actionable guidance for resolving the issue.")


class ProfileDefinition(BaseModel):
    """Complete FAIR Schema QA profile definition containing metadata, dimensions, and rules."""

    profile: ProfileMetadata
    dimensions: dict[str, str] = Field(default_factory=dict)
    rules: list[ProfileRule] = Field(default_factory=list)


class QualityDimensionScore(BaseModel):
    """Quality score for a specific FAIR metadata dimension."""

    dimension: str
    label: str
    score: float = 100.0
    status: str = "pass"  # "pass", "review", "action_needed"
    passed_checks: int = 0
    total_checks: int = 0


class QAFinding(BaseModel):
    """A quality assurance finding or profile rule violation."""

    rule_id: str
    message: str
    severity: QASeverity
    location: str = "#"
    dimension: str = "general"
    remediation: str | None = None


def calculate_quality_grade(score: float) -> tuple[str, str]:
    """Return ``(grade, status)`` for a quality score between 0.0 and 100.0."""
    if score >= 80.0:
        return "A", "pass"
    if score >= 65.0:
        return "B", "pass"
    if score >= 50.0:
        return "C", "warning"
    if score >= 35.0:
        return "D", "warning"
    return "F", "fail"


class FairQualityAssessment(BaseModel):
    """Level 2 profile-based semantic quality assessment for a FAIR Data Schema."""

    profile_id: str = "recommended"
    profile_name: str = "FAIR Data Stewardship Best Practices"
    overall_score: float = 100.0
    grade: str = "A"
    status: str = "pass"
    total_rules_checked: int = 0
    errors_count: int = 0
    warnings_count: int = 0
    infos_count: int = 0
    dimensions: dict[str, QualityDimensionScore] = Field(default_factory=dict)
    findings: list[QAFinding] = Field(default_factory=list)

    def to_fair_quality_entry(self) -> dict[str, Any]:
        """Serialize into the dictionary structure stored in root ``fair:quality``."""
        return {
            "type": "fair-schema-qa-profile",
            "profileId": self.profile_id,
            "profileName": self.profile_name,
            "overallScore": round(self.overall_score, 2),
            "grade": self.grade,
            "status": self.status,
            "totalRulesChecked": self.total_rules_checked,
            "errorsCount": self.errors_count,
            "warningsCount": self.warnings_count,
            "infosCount": self.infos_count,
            "dimensions": {
                dim_key: {
                    "dimension": dim.dimension,
                    "label": dim.label,
                    "score": round(dim.score, 2),
                    "status": dim.status,
                    "passedChecks": dim.passed_checks,
                    "totalChecks": dim.total_checks,
                }
                for dim_key, dim in self.dimensions.items()
            },
            "findings": [
                {
                    "ruleId": f.rule_id,
                    "severity": f.severity.value,
                    "message": f.message,
                    "location": f.location,
                    "dimension": f.dimension,
                    "remediation": f.remediation,
                }
                for f in self.findings
            ],
        }


class DuplicateCodeListGroup(BaseModel):
    """A group of variables sharing identical inline ``enum`` or ``oneOf`` value sets."""

    signature: str
    variable_paths: list[str]
    sample_codes: list[Any] = Field(default_factory=list)


class SchemaValidationReport(BaseModel):
    """Combined Level 1 (structural/dialect/pointer) and Level 2 (profile QA) report."""

    valid: bool = True
    schema_errors: list[str] = Field(default_factory=list)
    strict_keyword_errors: list[str] = Field(default_factory=list)
    pointer_errors: list[str] = Field(default_factory=list)
    quality: FairQualityAssessment | None = None

    def to_markdown(self) -> str:
        """Render the two-level validation and QA report as Markdown."""
        lines: list[str] = [
            "# FAIR Schema Validation & QA Report",
            "",
            "## Level 1: Structural, Dialect & Pointer Validation",
            "",
            f"- **Valid:** `{'Yes' if self.valid else 'No'}`",
            f"- **Schema Errors:** {len(self.schema_errors)}",
            f"- **Strict `fair:` Keyword Errors:** {len(self.strict_keyword_errors)}",
            f"- **Internal `$ref` / Cascade Pointer Errors:** {len(self.pointer_errors)}",
        ]

        all_l1 = [
            *[(msg, "Schema") for msg in self.schema_errors],
            *[(msg, "Strict Keyword") for msg in self.strict_keyword_errors],
            *[(msg, "Pointer") for msg in self.pointer_errors],
        ]
        if all_l1:
            lines.extend(["", "### Level 1 Errors", ""])
            for msg, kind in all_l1:
                lines.append(f"- **[{kind}]** {msg}")

        if self.quality is not None:
            q = self.quality
            lines.extend(
                [
                    "",
                    "## Level 2: Profile-Based Semantic QA",
                    "",
                    f"- **Profile:** `{q.profile_id}` ({q.profile_name})",
                    f"- **Grade:** **{q.grade}** (`{q.overall_score:.1f}%`, status=`{q.status}`)",
                    f"- **Checks:** {q.total_rules_checked} "
                    f"(errors={q.errors_count}, warnings={q.warnings_count}, infos={q.infos_count})",
                ]
            )
            if q.dimensions:
                lines.extend(
                    [
                        "",
                        "### Dimensions",
                        "",
                        "| Dimension | Score | Checks | Status |",
                        "| :--- | ---: | ---: | :--- |",
                    ]
                )
                for dim in q.dimensions.values():
                    lines.append(
                        f"| {dim.label} | {dim.score:.1f}% | {dim.passed_checks}/{dim.total_checks} | `{dim.status}` |"
                    )
            if q.findings:
                lines.extend(
                    [
                        "",
                        "### Findings",
                        "",
                        "| Severity | Rule | Location | Message |",
                        "| :--- | :--- | :--- | :--- |",
                    ]
                )
                for finding in q.findings:
                    lines.append(
                        f"| `{finding.severity.value}` | `{finding.rule_id}` | "
                        f"`{finding.location}` | {finding.message} |"
                    )

        lines.append("")
        return "\n".join(lines)
