from __future__ import annotations

import re
from typing import Any
from uuid import UUID, uuid4

import numpy as np
import pandas as pd
from fastapi import HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.config import Settings
from app.models.enums import UserRole
from app.models.user import User
from app.services.audit_service import log_audit
from app.services.medical_column_service import read_medical_frame as read_source_dataframe
from app.synthmed.models import SynthMedComparison
from app.synthmed.schemas import (
    SynthMedComparisonChart,
    SynthMedComparisonClinical,
    SynthMedComparisonColumnMetric,
    SynthMedComparisonListItem,
    SynthMedComparisonResponse,
    SynthMedComparisonSummary,
)
from app.synthmed.services import (
    clinical_reference_service,
    comparison_reporting,
    medical_schema_service,
    versioning_service,
)
from app.synthmed.services.dataset_service import (
    analyse_dataframe,
    dump_json,
    json_safe,
)
from app.synthmed.services.source_service import (
    ensure_generated_access,
    ensure_source_access,
    get_generated,
    get_source,
)
from app.synthmed.services.storage_service import SynthMedStorageService

METHOD = "Source vs generated distribution comparison (documented representation normalization)"
CATEGORICAL_KINDS = {"categorical", "boolean", "datetime"}
MISSING_CATEGORY = "(missing)"
BOOLEAN_LITERALS = {"true": "true", "false": "false"}
INTERVAL_PATTERN = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*[-–—]\s*(-?\d+(?:\.\d+)?)\s*$")
INTERVAL_INCLUSIVITY = "closed [lower, upper] (lower <= value <= upper)"
ORDINAL_MAX_CATEGORIES = 10
NORMALIZATION_RULES = [
    "Missing values are treated as a single '(missing)' category in distribution distances; "
    "missing, mapped and unmapped value counts are reported separately alongside missingness percentage-point deltas.",
    "Numeric interval labels in the source (for example '40-49') are closed intervals [lower, upper] with "
    "inclusive endpoints. Source intervals must be strictly disjoint (overlapping or touching bounds are rejected). "
    "A generated numeric value is mapped only when it falls in exactly one source interval; normalization is "
    "applied only when 100% of non-missing generated values map successfully, otherwise the raw comparison "
    "is retained and every mapped, unmapped and missing count is still reported.",
    "Boolean literal spellings are case-folded ('True'/'true' and 'False'/'false') because CSV exporters "
    "may differ in casing; no other category names are merged.",
    "Low-cardinality ordered numeric text columns (for example deg-malig with levels 1, 2, 3; at most "
    "10 distinct ordered levels) are compared as ordinal categories using categorical total variation distance. "
    "This preserves every discrete level and its frequency instead of collapsing ordered grades into a "
    "continuous Kolmogorov-Smirnov CDF distance.",
    "Higher-cardinality finite numeric columns are treated as numerical for distance selection "
    "(Kolmogorov-Smirnov distance); interval labels and boolean literals remain categorical.",
    "Interval normalization measures category-level distribution only; variation of numeric values inside "
    "an interval is not captured by this categorical distance.",
    "Overall similarity is the unweighted mean of column-level distribution similarities over compared "
    "columns with a computable distance; each compared column is counted exactly once.",
]
LIMITATIONS = [
    "Distribution similarity is descriptive only and does not establish clinical validity.",
    "100% normalized similarity means observed category/numeric distributions match after the documented "
    "representation normalization; it does not mean record-level identity, clinical validity, or privacy safety.",
    "Raw unnormalized similarity is reported alongside normalized similarity so representation alignment "
    "effects remain visible; neither value is a clinical or privacy guarantee.",
    "Identifier-style columns are excluded during generation and may legitimately be absent from synthetic output.",
    "Only approved columns shared by both files are included in the overall similarity average; "
    "inspect compared and skipped columns before interpreting scores.",
    "Interval normalization compares source interval categories against generated values mapped into those "
    "intervals; it does not evaluate within-interval numeric accuracy or clinical correctness.",
    "No differential privacy mechanism or re-identification guarantee is implied by this comparison.",
    "Condition satisfaction, statistical similarity, data quality and privacy risk are reported separately.",
    "Clinical classifications describe configured reference checks, not clinical validity or fitness for care.",
]


def _iso(value: Any) -> str:
    if not value:
        return ""
    if getattr(value, "tzinfo", None) is not None:
        value = value.replace(tzinfo=None)
    return value.isoformat()


def _validate_id(value: str, label: str) -> str:
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError) as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{label} not found.") from error


def _round(value: float | None, digits: int = 4) -> float | None:
    if value is None:
        return None
    number = float(value)
    if not np.isfinite(number):
        return None
    return round(number, digits)


def _kind_map(frame: pd.DataFrame) -> dict[str, str]:
    return {item["name"]: str(item["kind"]) for item in analyse_dataframe(frame)["columns"]}


def _missing_map(frame: pd.DataFrame) -> dict[str, float]:
    return {item["name"]: float(item["missingPercentage"]) for item in analyse_dataframe(frame)["columns"]}


def _distinct_value_count(series: pd.Series, kind: str) -> int:
    """Distinct non-missing values consistent with the distance calculation for this column kind."""
    if kind == "numerical":
        return int(np.unique(_numeric_values(series)).size)
    return int(_categorical_values(series).nunique())


def _numeric_values(series: pd.Series) -> np.ndarray:
    converted = pd.to_numeric(series, errors="coerce")
    return converted.dropna().astype(float).to_numpy()


def _is_numeric_text_column(series: pd.Series) -> bool:
    """True when every non-missing trimmed value is a finite number (CSV text encoding)."""
    values = _categorical_values(series)
    if values.empty:
        return False
    parsed = pd.to_numeric(values, errors="coerce")
    return bool(parsed.notna().all() and np.isfinite(parsed.astype(float).to_numpy()).all())


def _is_ordinal_categorical_pair(original: pd.Series, synthetic: pd.Series) -> bool:
    """True for low-cardinality ordered numeric levels (e.g. tumour grade 1, 2, 3).

    Such columns are discrete ordinal categories rather than continuous measurements, so
    category-level total variation distance is used instead of a continuous KS distance.
    """
    real = _categorical_values(original)
    generated = _categorical_values(synthetic)
    if real.empty and generated.empty:
        return False
    if not (_is_numeric_text_column(original) and _is_numeric_text_column(synthetic)):
        return False
    return int(pd.concat([real, generated]).nunique()) <= ORDINAL_MAX_CATEGORIES


def _categorical_values(series: pd.Series) -> pd.Series:
    values = series.dropna().astype("string").str.strip()
    return values[values != ""]


def _categorical_proportions(series: pd.Series) -> dict[str, float]:
    """Category proportions over all rows, with missing/blank values in one explicit category."""
    total = int(len(series))
    if total == 0:
        return {}
    cleaned = series.astype("string").str.strip()
    cleaned = cleaned.mask(cleaned.isna() | (cleaned == ""), MISSING_CATEGORY)
    counts = cleaned.value_counts()
    return {str(category): float(count) / total for category, count in counts.items()}


def _numeric_stats(series: pd.Series) -> dict[str, Any]:
    values = _numeric_values(series)
    if values.size == 0:
        return {"count": 0, "mean": None, "stdDev": None, "min": None, "median": None, "max": None}
    return json_safe(
        {
            "count": int(values.size),
            "mean": float(np.mean(values)),
            "stdDev": float(np.std(values, ddof=0)),
            "min": float(np.min(values)),
            "median": float(np.median(values)),
            "max": float(np.max(values)),
        }
    )


def _categorical_stats(series: pd.Series) -> dict[str, Any]:
    values = _categorical_values(series)
    total = int(values.size)
    counts = values.value_counts().head(10)
    return json_safe(
        {
            "count": total,
            "uniqueCount": int(values.nunique()),
            "topValues": [
                {
                    "value": str(value),
                    "count": int(count),
                    "percentage": _round(count / total * 100, 2) if total else 0.0,
                }
                for value, count in counts.items()
            ],
        }
    )


def _ks_distance(original: pd.Series, synthetic: pd.Series) -> float | None:
    real = np.sort(_numeric_values(original))
    generated = np.sort(_numeric_values(synthetic))
    if real.size == 0 or generated.size == 0:
        return None
    combined = np.concatenate([real, generated])
    real_cdf = np.searchsorted(real, combined, side="right") / real.size
    synthetic_cdf = np.searchsorted(generated, combined, side="right") / generated.size
    return _round(float(np.max(np.abs(real_cdf - synthetic_cdf))))


def _total_variation_distance(original: pd.Series, synthetic: pd.Series) -> float | None:
    real_counts = _categorical_proportions(original)
    synthetic_counts = _categorical_proportions(synthetic)
    if not real_counts and not synthetic_counts:
        return None
    categories = set(real_counts) | set(synthetic_counts)
    distance = 0.5 * sum(
        abs(real_counts.get(category, 0.0) - synthetic_counts.get(category, 0.0))
        for category in categories
    )
    return _round(distance)


def _parse_source_intervals(series: pd.Series) -> list[tuple[float, float, str]] | None:
    """Return strictly non-overlapping (lower, upper, label) intervals from a categorical column."""
    categories = sorted(set(_categorical_values(series).tolist()))
    if not categories:
        return None
    intervals: list[tuple[float, float, str]] = []
    for label in categories:
        match = INTERVAL_PATTERN.match(label)
        if match is None:
            return None
        lower, upper = float(match.group(1)), float(match.group(2))
        if lower > upper:
            return None
        intervals.append((lower, upper, label))
    intervals.sort(key=lambda item: (item[0], item[1]))
    for previous, current in zip(intervals, intervals[1:], strict=False):
        if current[0] <= previous[1]:
            # Overlapping intervals would make numeric-to-interval mapping ambiguous.
            return None
    return intervals


def _clean_series(series: pd.Series) -> pd.Series:
    return series.astype("string").str.strip()


def _fold_boolean_case(series: pd.Series) -> pd.Series:
    cleaned = _clean_series(series)
    lowered = cleaned.str.lower()
    return lowered.where(lowered.isin(BOOLEAN_LITERALS), cleaned)


def _normalize_categorical_pair(
    original: pd.Series, synthetic: pd.Series
) -> tuple[pd.Series, pd.Series, dict[str, Any] | None]:
    """Align equivalent representations without mutating either input frame.

    Missing values are preserved in both returned series so they remain part of the distance.
    Returns (normalized_original, normalized_synthetic, normalization_details).
    """
    raw_original = _clean_series(original)
    raw_synthetic = _clean_series(synthetic)
    intervals = _parse_source_intervals(original)
    synthetic_numeric = pd.to_numeric(raw_synthetic, errors="coerce")
    present = raw_synthetic.notna() & (raw_synthetic != "")
    fully_numeric = bool((~present).all() or synthetic_numeric[present].notna().all())

    if (
        intervals
        and fully_numeric
        and bool(present.any())
        and _parse_source_intervals(raw_synthetic[present]) is None
    ):
        mapped: list[str | pd.NA] = []
        unmapped = 0
        missing_values = 0
        for position, value in raw_synthetic.items():
            if pd.isna(value) or value == "":
                missing_values += 1
                mapped.append(pd.NA)
                continue
            number = float(synthetic_numeric.loc[position])
            if not np.isfinite(number):
                unmapped += 1
                mapped.append(pd.NA)
                continue
            matches = [label for lower, upper, label in intervals if lower <= number <= upper]
            if len(matches) == 1:
                mapped.append(matches[0])
            else:
                unmapped += 1
                mapped.append(pd.NA)
        mapped_values = int(present.sum()) - unmapped
        bounds = [
            {"label": label, "lower": lower, "upper": upper, "inclusive": True}
            for lower, upper, label in intervals
        ]
        shared_details = {
            "type": "numeric_to_source_interval",
            "sourceRepresentation": "source numeric interval categories",
            "syntheticRepresentation": "generated numeric values mapped into source intervals",
            "intervals": [label for _, _, label in intervals],
            "intervalBounds": bounds,
            "inclusivity": INTERVAL_INCLUSIVITY,
            "mappingRule": "Each non-missing generated value must fall inside exactly one strictly disjoint source interval.",
            "mappedValues": mapped_values,
            "unmappedValues": unmapped,
            "missingValues": missing_values,
            "totalSyntheticValues": int(len(raw_synthetic)),
        }
        if unmapped == 0:
            normalized_synthetic = pd.Series(mapped, index=raw_synthetic.index, dtype="string")
            details = {
                **shared_details,
                "applied": True,
                "rule": (
                    "Each generated numeric value was mapped to the unique non-overlapping source interval "
                    "containing it (closed interval, both endpoints inclusive); 100% of non-missing generated "
                    "values mapped successfully."
                ),
                "caveat": "Category-level distribution only; within-interval numeric variation is not scored.",
            }
            return raw_original, normalized_synthetic, details
        details = {
            **shared_details,
            "applied": False,
            "rawComparisonRetained": True,
            "reason": (
                f"{unmapped} generated numeric value(s) did not fall inside any source interval; "
                "raw comparison retained. No values were silently discarded."
            ),
        }
        return raw_original, raw_synthetic, details

    original_folded = _fold_boolean_case(original)
    synthetic_folded = _fold_boolean_case(synthetic)
    changed = bool(not raw_original.equals(original_folded) or not raw_synthetic.equals(synthetic_folded))
    if changed:
        return (
            original_folded,
            synthetic_folded,
            {
                "applied": True,
                "type": "boolean_case_fold",
                "rule": "Exact 'true'/'false' literals case-folded to lowercase; other categories unchanged.",
                "mappedValues": int((raw_original.str.lower().isin(BOOLEAN_LITERALS)).sum()),
                "unmappedValues": 0,
                "missingValues": int((raw_synthetic.isna() | (raw_synthetic == "")).sum()),
            },
        )
    return raw_original, raw_synthetic, None


def _numeric_chart(column: str, original: pd.Series, synthetic: pd.Series) -> dict[str, Any] | None:
    real = _numeric_values(original)
    generated = _numeric_values(synthetic)
    if real.size == 0 and generated.size == 0:
        return None
    combined = np.concatenate([real, generated]) if real.size and generated.size else (real if real.size else generated)
    if combined.size == 0 or not np.isfinite(combined).all():
        return None

    low = float(np.min(combined))
    high = float(np.max(combined))
    if low == high:
        points = [
            {
                "bucket": f"{low:.4g}",
                "original": int(real.size),
                "synthetic": int(generated.size),
            }
        ]
        return json_safe({"column": column, "kind": "numerical", "title": f"{column} distribution", "points": points})

    bins = int(min(12, max(4, np.sqrt(combined.size))))
    edges = np.histogram_bin_edges(combined, bins=bins)
    real_counts, _ = np.histogram(real, bins=edges)
    synthetic_counts, _ = np.histogram(generated, bins=edges)
    points = [
        {
            "bucket": f"{edges[index]:.4g}–{edges[index + 1]:.4g}",
            "original": int(real_counts[index]),
            "synthetic": int(synthetic_counts[index]),
        }
        for index in range(len(edges) - 1)
    ]
    return json_safe({"column": column, "kind": "numerical", "title": f"{column} distribution", "points": points})


def _categorical_chart(column: str, original: pd.Series, synthetic: pd.Series) -> dict[str, Any] | None:
    real = _categorical_values(original)
    generated = _categorical_values(synthetic)
    real_counts = real.value_counts().to_dict()
    synthetic_counts = generated.value_counts().to_dict()
    categories = sorted(
        set(real_counts) | set(synthetic_counts),
        key=lambda value: int(real_counts.get(value, 0)) + int(synthetic_counts.get(value, 0)),
        reverse=True,
    )[:10]
    if not categories:
        return None
    points = [
        {
            "category": str(category),
            "original": _round(int(real_counts.get(category, 0)) / real.size * 100, 2) if real.size else 0.0,
            "synthetic": (
                _round(int(synthetic_counts.get(category, 0)) / generated.size * 100, 2) if generated.size else 0.0
            ),
        }
        for category in categories
    ]
    return json_safe({"column": column, "kind": "categorical", "title": f"{column} categories", "points": points})


def _clinical_check_summary(validation: dict[str, Any], profile: str) -> dict[str, Any]:
    """Count actually evaluated clinical checks; never treat unavailable checks as passing."""
    evaluated = 0
    passed = 0
    failed = 0
    not_evaluated = 0
    details: list[dict[str, Any]] = []

    for variable in validation.get("variables") or []:
        reference = variable.get("reference") or {}
        counts = variable.get("counts") or {}
        if not reference.get("available"):
            not_evaluated += 1
            details.append(
                {
                    "name": str(variable.get("column") or "clinical variable"),
                    "status": "Not evaluated",
                    "reason": "No documented reference interval available.",
                }
            )
            continue
        evaluated += 1
        failures = int(counts.get("invalid", 0)) + int(counts.get("implausible", 0))
        if profile == "NormalRange":
            failures += int(counts.get("abnormal_plausible", 0)) + int(counts.get("unverified", 0))
        if failures > 0:
            failed += 1
            details.append(
                {"name": str(variable.get("column") or "clinical variable"), "status": "Failed", "failedRecords": failures}
            )
        else:
            passed += 1
            details.append({"name": str(variable.get("column") or "clinical variable"), "status": "Passed"})

    for check in validation.get("relationshipChecks") or []:
        if check.get("unavailable") or int(check.get("applicableRecords", 0) or 0) == 0:
            not_evaluated += 1
            details.append(
                {
                    "name": str(check.get("name") or "relationship check"),
                    "status": "Not evaluated",
                    "reason": str(check.get("reason") or "Required columns not present."),
                }
            )
            continue
        evaluated += 1
        if int(check.get("failedRecords", 0) or 0) > 0:
            failed += 1
            details.append(
                {"name": str(check.get("name") or "relationship check"), "status": "Failed", "failedRecords": int(check["failedRecords"])}
            )
        else:
            passed += 1
            details.append({"name": str(check.get("name") or "relationship check"), "status": "Passed"})

    disease_checks = validation.get("diseaseChecks") or {}
    for check in disease_checks.get("checks") or []:
        if check.get("unavailable"):
            not_evaluated += 1
            details.append(
                {
                    "name": str(check.get("name") or "disease check"),
                    "status": "Not evaluated",
                    "reason": str(check.get("reason") or "Required context not present."),
                }
            )
            continue
        evaluated += 1
        if int(check.get("failedRecords", 0) or 0) > 0:
            failed += 1
            details.append(
                {"name": str(check.get("name") or "disease check"), "status": "Failed", "failedRecords": int(check["failedRecords"])}
            )
        else:
            passed += 1
            details.append({"name": str(check.get("name") or "disease check"), "status": "Passed"})

    return json_safe(
        {
            "evaluatedChecks": evaluated,
            "passedChecks": passed,
            "failedChecks": failed,
            "notEvaluatedChecks": not_evaluated,
            "checks": details,
            "warningExplanations": [str(item) for item in validation.get("warnings") or []],
            "clinicalValidityAssessed": evaluated > 0,
        }
    )


def _clinical_comparison(
    source_frame: pd.DataFrame,
    synthetic_frame: pd.DataFrame,
    metadata: dict[str, Any],
) -> dict[str, Any] | None:
    profile = str(metadata.get("generationProfile") or "Standard")
    if profile == "Standard" and not metadata.get("clinicalValidation"):
        return None
    from app.synthmed.services.generation_service import _public_clinical_report

    variables = metadata.get("clinicalVariables") or []
    overrides = metadata.get("referenceOverrides") or []
    disease_rules = metadata.get("diseaseRules") or []
    source_validation = clinical_reference_service.validate_clinical_records(
        source_frame,
        generation_profile=profile,
        clinical_variables=variables,
        overrides=overrides,
        disease_rules=disease_rules,
    )
    synthetic_validation = clinical_reference_service.validate_clinical_records(
        synthetic_frame,
        generation_profile=profile,
        clinical_variables=variables,
        overrides=overrides,
        disease_rules=disease_rules,
    )
    source_public = _public_clinical_report(source_validation)
    synthetic_public = _public_clinical_report(synthetic_validation)
    source_summary = _clinical_check_summary(source_public, profile)
    synthetic_summary = _clinical_check_summary(synthetic_public, profile)
    return json_safe(
        {
            "generationProfile": profile,
            "sourceMedicalProfile": medical_schema_service.profile_medical_schema(source_frame),
            "syntheticMedicalProfile": medical_schema_service.profile_medical_schema(synthetic_frame),
            "sourceValidation": source_public,
            "syntheticValidation": synthetic_public,
            "sourceCheckSummary": source_summary,
            "syntheticCheckSummary": synthetic_summary,
            "clinicalValidityAssessed": bool(
                source_summary["clinicalValidityAssessed"] or synthetic_summary["clinicalValidityAssessed"]
            ),
            "schemaValidation": metadata.get("schemaValidation") or {},
            "rejectionSampling": metadata.get("rejectionSampling") or {},
            "sourcePreservation": metadata.get("sourcePreservation") or {},
            "limitations": clinical_reference_service.CLINICAL_LIMITATIONS,
        }
    )


def build_comparison_report(
    source_frame: pd.DataFrame,
    synthetic_frame: pd.DataFrame,
    source_name: str,
    generated_name: str,
    generated_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    source_kinds = _kind_map(source_frame)
    synthetic_kinds = _kind_map(synthetic_frame)
    source_missing = _missing_map(source_frame)
    synthetic_missing = _missing_map(synthetic_frame)

    shared = [column for column in source_frame.columns if column in synthetic_frame.columns]
    if not shared:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The original and synthetic datasets have no columns in common.",
        )

    # Only approved columns shared by both datasets enter the comparison or its average.
    approved = list((generated_metadata or {}).get("approvedOutputColumns") or shared)
    comparison_columns = [column for column in approved if column in shared]

    columns: list[dict[str, Any]] = []
    charts: list[dict[str, Any]] = []
    normalizations: dict[str, Any] = {}
    numeric_similarities: list[float] = []
    categorical_similarities: list[float] = []
    all_similarities: list[float] = []
    raw_similarities: list[float] = []
    skipped_columns: list[dict[str, str]] = []
    missingness_values: list[float] = []

    for column in comparison_columns:
        source_kind = source_kinds.get(column, "unknown")
        synthetic_kind = synthetic_kinds.get(column, "unknown")
        source_series = source_frame[column]
        synthetic_series = synthetic_frame[column]
        ordinal_pair = source_kind == "categorical" and synthetic_kind == "categorical" and _is_ordinal_categorical_pair(
            source_series, synthetic_series
        )
        numeric_text_pair = (
            source_kind == "categorical"
            and synthetic_kind == "categorical"
            and not ordinal_pair
            and _is_numeric_text_column(source_series)
            and _is_numeric_text_column(synthetic_series)
        )
        if numeric_text_pair:
            source_kind = "numerical (inferred from numeric text)"
            synthetic_kind = "numerical (inferred from numeric text)"
            effective_source_kind = "numerical"
            effective_synthetic_kind = "numerical"
        else:
            effective_source_kind = source_kind
            effective_synthetic_kind = synthetic_kind
        item: dict[str, Any] = {
            "name": column,
            "sourceKind": source_kind,
            "syntheticKind": synthetic_kind,
            "shared": True,
            "similarity": None,
            "rawSimilarity": None,
            "metric": "",
            "metricRationale": "",
            "normalization": None,
            "sourceMissingPercentage": _round(source_missing.get(column, 0.0), 2),
            "syntheticMissingPercentage": _round(synthetic_missing.get(column, 0.0), 2),
            "sourceUniqueCount": _distinct_value_count(source_series, effective_source_kind),
            "syntheticUniqueCount": _distinct_value_count(synthetic_series, effective_synthetic_kind),
            "normalizedSourceUniqueCount": _distinct_value_count(source_series, effective_source_kind),
            "normalizedSyntheticUniqueCount": _distinct_value_count(synthetic_series, effective_synthetic_kind),
            "sourceStats": {},
            "syntheticStats": {},
        }
        missingness_values.append(
            abs(float(source_missing.get(column, 0.0)) - float(synthetic_missing.get(column, 0.0)))
        )

        if effective_source_kind == "numerical" and effective_synthetic_kind == "numerical":
            distance = _ks_distance(source_series, synthetic_series)
            similarity = None if distance is None else _round(1.0 - distance)
            item.update(
                {
                    "similarity": similarity,
                    "rawSimilarity": similarity,
                    "metric": "1 − Kolmogorov-Smirnov distance",
                    "metricRationale": (
                        "Continuous numeric column (finite numeric values with more than 10 distinct levels): "
                        "Kolmogorov-Smirnov distance compares empirical cumulative distributions."
                    ),
                    "sourceStats": _numeric_stats(source_series),
                    "syntheticStats": _numeric_stats(synthetic_series),
                }
            )
            if similarity is not None:
                numeric_similarities.append(float(similarity))
                all_similarities.append(float(similarity))
                raw_similarities.append(float(similarity))
            else:
                skipped_columns.append({"column": column, "reason": "No computable numeric values in both datasets."})
            chart = _numeric_chart(column, source_series, synthetic_series)
            if chart:
                charts.append(chart)
        elif effective_source_kind in CATEGORICAL_KINDS and effective_synthetic_kind in CATEGORICAL_KINDS:
            raw_distance = _total_variation_distance(source_series, synthetic_series)
            raw_similarity = None if raw_distance is None else _round(1.0 - raw_distance)
            normalized_source, normalized_synthetic, normalization = _normalize_categorical_pair(
                source_series, synthetic_series
            )
            distance = _total_variation_distance(normalized_source, normalized_synthetic)
            similarity = None if distance is None else _round(1.0 - distance)
            metric = "1 − categorical total variation distance (including missing category)"
            rationale = "Categorical total variation distance with missing values in one explicit category."
            if ordinal_pair:
                metric += "; ordinal discrete levels"
                rationale = (
                    "Ordinal column with at most 10 ordered numeric levels: total variation distance over exact "
                    "categories is used instead of continuous Kolmogorov-Smirnov distance so every discrete "
                    "level and its frequency is scored directly."
                )
            if normalization and normalization.get("applied"):
                if normalization["type"] == "numeric_to_source_interval":
                    metric += "; generated numeric values normalized to source intervals"
                    rationale += " Closed, disjoint source intervals (inclusive bounds) align generated numeric values."
                elif normalization["type"] == "boolean_case_fold":
                    metric += "; boolean literal casing normalized"
                    rationale += " Only exact 'true'/'false' literal casing is folded."
            if normalization:
                normalizations[column] = normalization
            item.update(
                {
                    "similarity": similarity,
                    "rawSimilarity": raw_similarity,
                    "metric": metric,
                    "metricRationale": rationale,
                    "normalization": normalization,
                    "normalizedSourceUniqueCount": _distinct_value_count(normalized_source, effective_source_kind),
                    "normalizedSyntheticUniqueCount": _distinct_value_count(normalized_synthetic, effective_synthetic_kind),
                    "sourceStats": _categorical_stats(source_series),
                    "syntheticStats": _categorical_stats(synthetic_series),
                }
            )
            if similarity is not None:
                categorical_similarities.append(float(similarity))
                all_similarities.append(float(similarity))
                if raw_similarity is not None:
                    raw_similarities.append(float(raw_similarity))
            else:
                skipped_columns.append({"column": column, "reason": "No values available in both datasets."})
            chart = _categorical_chart(column, normalized_source, normalized_synthetic)
            if chart:
                charts.append(chart)
        else:
            item["metric"] = "Column kinds differ; no distribution distance computed."
            skipped_columns.append(
                {"column": column, "reason": f"Column kinds differ ({source_kind} vs {synthetic_kind})."}
            )
            item["sourceStats"] = (
                _numeric_stats(source_series)
                if effective_source_kind == "numerical"
                else _categorical_stats(source_series)
            )
            item["syntheticStats"] = (
                _numeric_stats(synthetic_series)
                if effective_synthetic_kind == "numerical"
                else _categorical_stats(synthetic_series)
            )
        columns.append(item)

    summary: dict[str, Any] = {
        "sourceRows": int(len(source_frame)),
        "syntheticRows": int(len(synthetic_frame)),
        "rowDifference": int(len(synthetic_frame) - len(source_frame)),
        "sourceColumns": int(len(source_frame.columns)),
        "syntheticColumns": int(len(synthetic_frame.columns)),
        "sharedColumns": int(len(shared)),
        "onlySourceColumns": json_safe(
            [column for column in source_frame.columns if column not in synthetic_frame.columns]
        ),
        "onlySyntheticColumns": json_safe(
            [column for column in synthetic_frame.columns if column not in source_frame.columns]
        ),
        "comparedColumns": comparison_columns,
        "comparedColumnCount": len(comparison_columns),
        "evaluatedColumnCount": len(all_similarities),
        "skippedColumns": skipped_columns,
        "overallSimilarity": _round(float(np.mean(all_similarities)) if all_similarities else None),
        "rawOverallSimilarity": _round(float(np.mean(raw_similarities)) if raw_similarities else None),
        "numericSimilarity": _round(float(np.mean(numeric_similarities)) if numeric_similarities else None),
        "categoricalSimilarity": _round(float(np.mean(categorical_similarities)) if categorical_similarities else None),
        "missingnessDeltaPercentage": _round(float(np.mean(missingness_values)) if missingness_values else None),
    }

    return json_safe(
        {
            "method": METHOD,
            "sourceName": source_name,
            "generatedName": generated_name,
            "summary": summary,
            "columns": columns,
            "charts": charts,
            "comparisonNormalization": {
                "applied": bool(any(entry.get("applied") for entry in normalizations.values())),
                "rules": NORMALIZATION_RULES,
                "columns": normalizations,
                "intervalInclusivity": INTERVAL_INCLUSIVITY,
                "ordinalPolicy": (
                    f"Numeric text columns with at most {ORDINAL_MAX_CATEGORIES} distinct ordered levels use "
                    "categorical total variation distance over exact levels, not continuous KS distance."
                ),
                "overallFormula": "mean(1 − distribution distance) over evaluated compared columns, each counted once",
            },
            "limitations": LIMITATIONS,
            "generatedMetadata": generated_metadata or {},
            "clinical": _clinical_comparison(source_frame, synthetic_frame, generated_metadata or {}),
        }
    )


def refresh_stored_comparison(db: Session, row: SynthMedComparison, settings: Settings) -> dict[str, Any]:
    """Recompute a saved comparison report from its immutable source/generated files.

    Preserves the comparison row (id, name, timestamp, history) and dataset files;
    only the stored comparison report JSON and summary_score are updated.
    """
    source = get_source(db, row.source_dataset_id)
    generated = get_generated(db, row.generated_dataset_id)
    storage = SynthMedStorageService(settings)
    source_frame = read_source_dataframe(storage.resolve_source(source.stored_path), source.file_format)
    synthetic_frame = read_source_dataframe(storage.resolve_generated(generated.stored_path), generated.file_format)
    from app.synthmed.services.generation_service import generation_metadata

    report = comparison_reporting.enrich_comparison_report(
        db,
        build_comparison_report(
            source_frame,
            synthetic_frame,
            source.dataset_name,
            generated.dataset_name,
            generation_metadata(db, generated.id),
        ),
        generated.id,
        comparison_id=str(row.id),
        comparison_name=row.name or "",
        created_at=_iso(row.created_at),
    )
    if row.file_path:
        _, relative_path = storage.save_report(
            str(row.id), "comparison_report.json", dump_json(report), overwrite=True
        )
        row.file_path = relative_path
    row.report_json = report
    row.summary_score = report["summary"].get("overallSimilarity")
    row.method = METHOD
    db.add(row)
    db.commit()
    return report


def _base_item(row: SynthMedComparison) -> SynthMedComparisonListItem:
    report = row.report_json or {}
    summary_payload = report.get("summary") or {}
    return SynthMedComparisonListItem(
        id=row.id,
        name=row.name or "Comparison",
        sourceDatasetId=row.source_dataset_id,
        sourceDatasetName=row.source_dataset.dataset_name if row.source_dataset else "Unknown source",
        generatedDatasetId=row.generated_dataset_id,
        generatedDatasetName=row.generated_dataset.dataset_name if row.generated_dataset else "Unknown synthetic",
        summary=SynthMedComparisonSummary.model_validate(summary_payload),
        createdAt=_iso(row.created_at),
        createdBy=row.owner.full_name if row.owner else "Unknown",
        reportAvailable=bool(row.file_path),
        generatedMetadata=report.get("generatedMetadata") or {},
    )


def _comparison_query():
    return select(SynthMedComparison).options(
        joinedload(SynthMedComparison.source_dataset),
        joinedload(SynthMedComparison.generated_dataset),
        joinedload(SynthMedComparison.owner),
    )


def list_comparisons(db: Session, user: User) -> list[SynthMedComparison]:
    statement = _comparison_query()
    if user.role != UserRole.ADMINISTRATOR:
        statement = statement.where(SynthMedComparison.owner_id == user.id)
    return list(db.scalars(statement.order_by(SynthMedComparison.created_at.desc())))


def get_comparison(db: Session, comparison_id: str, user: User) -> SynthMedComparison:
    row = db.scalar(_comparison_query().where(SynthMedComparison.id == _validate_id(comparison_id, "Comparison")))
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Comparison not found.")
    if row.owner_id != user.id and user.role != UserRole.ADMINISTRATOR:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You cannot access this comparison.")
    return row


def to_list_response(row: SynthMedComparison) -> SynthMedComparisonListItem:
    return _base_item(row)


def to_response(row: SynthMedComparison) -> SynthMedComparisonResponse:
    report = comparison_reporting.enrich_comparison_report(
        Session.object_session(row),
        row.report_json or {},
        row.generated_dataset_id,
        comparison_id=row.id,
        comparison_name=row.name or "",
        created_at=_iso(row.created_at),
    )
    clinical_payload = report.get("clinical")
    return SynthMedComparisonResponse(
        **_base_item(row).model_dump(),
        method=report.get("method") or row.method or METHOD,
        columns=[SynthMedComparisonColumnMetric.model_validate(item) for item in report.get("columns", [])],
        charts=[SynthMedComparisonChart.model_validate(item) for item in report.get("charts", [])],
        limitations=[str(item) for item in report.get("limitations", [])],
        comparisonNormalization=report.get("comparisonNormalization") or {},
        clinical=SynthMedComparisonClinical.model_validate(clinical_payload) if clinical_payload else None,
        privacy=report.get("privacy") or {},
        clinicalValidation=report.get("clinicalValidation") or {},
        columnClassification=report.get("columnClassification") or [],
        methodology=report.get("methodology") or {},
    )


def create_comparison(
    db: Session,
    *,
    source_id: str,
    generated_id: str,
    name: str,
    settings: Settings,
    user: User,
    request: Request | None = None,
) -> SynthMedComparison:
    source = get_source(db, source_id)
    generated = get_generated(db, generated_id)
    ensure_source_access(source, user)
    ensure_generated_access(generated, user)

    if generated.source_dataset_id != source.id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The selected synthetic dataset was not generated from the selected original dataset.",
        )
    if generated.status != "Completed":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Only completed synthetic datasets can be compared.",
        )

    storage = SynthMedStorageService(settings)
    try:
        source_path = storage.resolve_source(source.stored_path)
        generated_path = storage.resolve_generated(generated.stored_path)
    except (ValueError, FileNotFoundError) as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset file not found on disk.") from error

    from app.synthmed.services.generation_service import generation_metadata

    source_frame = read_source_dataframe(source_path, source.file_format)
    synthetic_frame = read_source_dataframe(generated_path, generated.file_format)
    report = build_comparison_report(
        source_frame,
        synthetic_frame,
        source.dataset_name,
        generated.dataset_name,
        generation_metadata(db, generated.id),
    )

    comparison_id = str(uuid4())
    _, relative_path = storage.save_report(comparison_id, "comparison_report.json", dump_json(report))
    summary = report["summary"]
    row = SynthMedComparison(
        id=comparison_id,
        owner_id=user.id,
        source_dataset_id=source.id,
        generated_dataset_id=generated.id,
        name=(name or "").strip() or f"{source.dataset_name} vs {generated.dataset_name}",
        method=METHOD,
        summary_score=summary.get("overallSimilarity"),
        report_json=report,
        file_path=relative_path,
    )
    db.add(row)
    db.flush()
    try:
        src_v = versioning_service.ensure_source_version(db, user=user, settings=settings, source=source)
        gen_v = versioning_service.ensure_generated_version(db, user=user, settings=settings, generated=generated)
        versioning_service.record_lineage(
            db,
            owner_id=user.id,
            event_type="comparison",
            parent_type="synthmed_dataset_version",
            parent_id=gen_v.id,
            child_type="synthmed_comparison",
            child_id=row.id,
            source_dataset_id=source.id,
            generated_dataset_id=generated.id,
            metadata={"sourceVersionId": src_v.id},
        )
    except Exception as error:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Comparison lineage could not be recorded.",
        ) from error
    log_audit(
        db,
        action="synthmed.comparison_created",
        resource_type="synthmed_comparison",
        resource_id=row.id,
        actor_id=user.id,
        details={
            "source_dataset_id": source.id,
            "generated_dataset_id": generated.id,
            "shared_columns": summary.get("sharedColumns"),
            "overall_similarity": summary.get("overallSimilarity"),
        },
        request=request,
    )
    db.commit()
    row = db.scalar(_comparison_query().where(SynthMedComparison.id == comparison_id)) or row
    return row


def comparison_report_path(row: SynthMedComparison, settings: Settings):
    if not row.file_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Comparison report is not available.")
    try:
        return SynthMedStorageService(settings).resolve_report(row.file_path)
    except (ValueError, FileNotFoundError) as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Comparison report not found on disk."
        ) from error
