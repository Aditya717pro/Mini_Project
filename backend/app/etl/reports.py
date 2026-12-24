from __future__ import annotations

import csv
import io
from typing import Any

from app.etl.missing_values import DEFAULT_TOKENS


def _quality(report: dict[str, Any]) -> dict[str, Any]:
    return report.get("dataQuality") or {}


def _sum_missing(by_column: dict[str, Any]) -> int:
    return sum(int((value or {}).get("missing", 0) or 0) for value in by_column.values())


def dataset_summary(report: dict[str, Any], log: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return a concise original-versus-processed dataset summary."""
    log = log or {}
    before_by_column = report.get("missingBeforeByColumn") or {}
    after_by_column = report.get("missingAfterByColumn") or {}
    source = report.get("source") or log.get("source_metadata") or {}
    return {
        "datasetId": report.get("datasetId") or source.get("datasetId"),
        "versionId": report.get("versionId") or source.get("versionId"),
        "generatedAt": report.get("timestamp"),
        "sourceFile": {
            "name": source.get("originalFilename"),
            "format": source.get("fileFormat"),
            "checksumSha256": source.get("checksumSha256"),
        },
        "original": {
            "rows": report.get("originalRowCount", report.get("rowsBefore")),
            "columns": report.get("originalColumnCount", report.get("columnsBefore")),
            "missingCells": _sum_missing(before_by_column),
        },
        "processed": {
            "rows": report.get("processedRowCount", report.get("rowsAfter")),
            "columns": report.get("processedColumnCount", report.get("columnsAfter")),
            "missingCells": _sum_missing(after_by_column),
        },
        "preservation": report.get("preservation") or {},
        "processingSteps": report.get("processingSteps") or [],
        "lineage": report.get("lineage") or [],
        "loadVerification": report.get("loadVerification") or log.get("verification") or {},
        "qualityDimensions": {
            key: {
                "label": (value or {}).get("label", key.title()),
                "percentage": (value or {}).get("percentage"),
                "notEvaluated": bool((value or {}).get("notEvaluated", False)),
            }
            for key, value in _quality(report).items()
            if isinstance(value, dict) and key in {"completeness", "uniqueness", "validity", "consistency"}
        },
        "policy": (
            "The original uploaded file is kept unchanged. The processed dataset is written to a "
            "separate governed artifact; no rows, columns or missing clinical values are silently removed."
        ),
    }


def missing_value_report(report: dict[str, Any]) -> dict[str, Any]:
    """Report recognized missing markers and missing cells before and after ETL."""
    before = report.get("missingBeforeByColumn") or {}
    after = report.get("missingAfterByColumn") or {}
    completeness = _quality(report).get("completeness") or {}
    missing_values = report.get("missingValues") or {}
    before_analysis = report.get("missingValueAnalysis") or missing_values.get("before") or {}
    after_normalisation = (
        report.get("missingValueAnalysisAfterNormalisation")
        or missing_values.get("afterNormalisation")
        or {}
    )
    standardisation = missing_values.get("standardisation") or {}
    operations = missing_values.get("imputations") or []
    approved = bool((missing_values.get("approval") or {}).get("obtained"))
    return {
        "generatedAt": report.get("timestamp"),
        "recognizedMissingTokens": report.get("missingTokens") or [],
        "normalisation": standardisation,
        "beforeAnalysis": before_analysis,
        "afterNormalisationAnalysis": after_normalisation,
        "strategy": report.get("missingValueStrategy", "preserve"),
        "strategyLabel": report.get("missingValueStrategyLabel", "Keep Missing Values"),
        "approval": missing_values.get("approval") or report.get("missingValueApproval") or {},
        "imputationLog": operations,
        "indicatorColumns": report.get("missingValueIndicators")
        or missing_values.get("indicatorColumns")
        or [],
        "policy": (
            (
                "Automatic majority-based missing-value cleanup removed low-validity columns and removed rows "
                "with missing/invalid values in retained columns. No values were imputed or synthetically filled."
            )
            if (report.get("majorityCleanup") or missing_values.get("majority_cleanup"))
            else (
                "Recognized markers are converted to proper missing values in the processed copy only. "
                "No missing clinical value is set to zero; imputation or deletion occurs only under "
                "explicit researcher approval and is recorded per column."
                if approved
                else "Recognized markers are converted to proper missing values in the processed copy only. "
                "No missing clinical value is set to zero, imputed, or deleted."
            )
        ),
        "totalMissingBefore": _sum_missing(before),
        "totalMissingAfterNormalisation": after_normalisation.get("totalMissingValues"),
        "totalImputed": sum(int(item.get("imputedCount", 0) or 0) for item in operations),
        "totalExplicitlyDeleted": sum(int(item.get("deletedMissing", 0) or 0) for item in operations),
        "totalMissingAfter": _sum_missing(after),
        "beforeByColumn": before,
        "afterByColumn": after,
        "columnsWithMissingAfter": [
            column for column, values in after.items() if int((values or {}).get("missing", 0) or 0) > 0
        ],
        "datasetCompleteness": {
            "numerator": completeness.get("numerator"),
            "denominator": completeness.get("denominator"),
            "percentage": completeness.get("percentage"),
            "formula": completeness.get("formula"),
        },
        "issues": completeness.get("issues") or [],
    }


def duplicate_report(report: dict[str, Any]) -> dict[str, Any]:
    """Report exact duplicate detection, removal and remaining duplicates."""
    uniqueness = _quality(report).get("uniqueness") or {}
    return {
        "generatedAt": report.get("timestamp"),
        "policy": report.get("deduplication", {}).get("policy"),
        "detection": report.get("deduplication") or {},
        "recordsDetectedBeforeRemoval": report.get("duplicateRecordsDetected"),
        "recordsRemoved": report.get("duplicatesRemoved"),
        "recordsRemaining": uniqueness.get("exactDuplicateRecordsDetected"),
        "sourceRows": uniqueness.get("duplicateSourceRows") or [],
        "columnsCompared": uniqueness.get("columnsCompared") or report.get("columnsComparedForDuplicates") or [],
        "rowsBefore": report.get("rowsBefore"),
        "rowsAfter": report.get("rowsAfter"),
        "uniqueness": {
            "numerator": uniqueness.get("numerator"),
            "denominator": uniqueness.get("denominator"),
            "percentage": uniqueness.get("percentage"),
            "formula": uniqueness.get("formula"),
            "rule": uniqueness.get("rule"),
        },
        "issues": uniqueness.get("issues") or [],
    }


def data_quality_report(report: dict[str, Any]) -> dict[str, Any]:
    """Return the four independent quality dimensions with formulas and issues."""
    quality = _quality(report)
    dimensions = {}
    for key in ("completeness", "uniqueness", "validity", "consistency"):
        dimension = quality.get(key) or {}
        dimensions[key] = {
            "label": dimension.get("label", key.title()),
            "numerator": dimension.get("numerator"),
            "denominator": dimension.get("denominator"),
            "percentage": dimension.get("percentage"),
            "notEvaluated": bool(dimension.get("notEvaluated", False)),
            "formula": dimension.get("formula"),
            "rule": dimension.get("rule"),
            "byColumn": dimension.get("byColumn") or {},
            "issues": dimension.get("issues") or [],
        }
    rules = {
        key: [
            {"column": column, "rule": (details or {}).get("rule")}
            for column, details in (dimension.get("byColumn") or {}).items()
            if (details or {}).get("rule")
        ]
        for key, dimension in quality.items()
        if isinstance(dimension, dict)
    }
    return {
        "generatedAt": report.get("timestamp"),
        "datasetId": report.get("datasetId"),
        "dimensions": dimensions,
        "validationRules": rules,
        "note": (
            "Dimensions are calculated independently from observed values. No single overall score "
            "is produced, and dimensions without an applicable rule are reported as not evaluated."
        ),
    }


def transformation_history_report(log: dict[str, Any]) -> dict[str, Any]:
    """Return every recorded transformation in chronological order."""
    report = log.get("etl_quality_report") or {}
    history = log.get("transformation_history") or report.get("transformationHistory") or []
    return {
        "generatedAt": report.get("timestamp"),
        "datasetId": report.get("datasetId") or log.get("dataset_id"),
        "versionId": report.get("versionId") or log.get("version_id"),
        "transformationCount": len(history),
        "transformations": history,
        "requiredFields": ["column", "transformation", "reason", "affectedRecords", "timestamp"],
    }


def _dimension_status(dimension: dict[str, Any]) -> str:
    if dimension.get("notEvaluated") or dimension.get("status") == "not_evaluated":
        return "Not Evaluated"
    rule_status = str(dimension.get("status") or "").lower()
    if rule_status in {"passed", "failed"}:
        return rule_status.title()
    if dimension.get("percentage") is None and not dimension.get("denominator"):
        return "Not Evaluated"
    return "Evaluated"


def comparison_report(report: dict[str, Any], log: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build one before-and-after comparison artifact from persisted ETL results.

    Every value comes from the completed job's persisted quality report. Missing
    values remain missing; no clinical ranges, units or statistics are invented.
    """
    log = log or {}
    history = log.get("transformation_history") or report.get("transformationHistory") or []
    quality = _quality(report)
    source = report.get("source")
    if not isinstance(source, dict):
        metadata = log.get("source_metadata")
        source = dict(metadata) if isinstance(metadata, dict) else {}
        if isinstance(report.get("source"), str):
            source.setdefault("originalFilename", report["source"])
    verification = report.get("loadVerification") or log.get("verification") or {}
    schema = report.get("schemaComparison") or quality.get("schemaComparison") or {}
    preservation = report.get("preservation") or {}
    rows_before = report.get("originalRowCount", report.get("rowsBefore"))
    rows_after = report.get("processedRowCount", report.get("rowsAfter"))
    columns_before = report.get("originalColumnCount", report.get("columnsBefore"))
    columns_after = report.get("processedColumnCount", report.get("columnsAfter"))

    before_missing = report.get("missingBeforeByColumn") or quality.get("missingBeforeByColumn") or {}
    after_missing = report.get("missingAfterByColumn") or quality.get("missingAfterByColumn") or {}
    missing_values = report.get("missingValues") or {}
    standardisation = missing_values.get("standardisation") or missing_values.get("normalisation") or {}
    before_analysis = report.get("missingValueAnalysis") or missing_values.get("before") or {}
    after_norm_analysis = (
        report.get("missingValueAnalysisAfterNormalisation")
        or missing_values.get("afterNormalisation")
        or {}
    )
    operations = missing_values.get("imputations") or missing_values.get("operations") or []
    approval = missing_values.get("approval") or report.get("missingValueApproval") or {}
    per_column_normalised = standardisation.get("perColumn") or {}
    deleted_by_column = missing_values.get("deletedMissingByColumn") or {}
    indicator_columns = report.get("missingValueIndicators") or missing_values.get("indicatorColumns") or []
    options = report.get("options") or report.get("etlOptions") or {}
    missing_options = options.get("missingValues") or {}
    strategy = (
        missing_options.get("strategy")
        or report.get("missingValueStrategy")
        or missing_values.get("strategy")
        or "preserve"
    )
    strategy_label = (
        missing_options.get("strategyLabel")
        or report.get("missingValueStrategyLabel")
        or missing_values.get("strategyLabel")
        or "Keep Missing Values"
    )

    before_by_name = {str(item.get("column")): item for item in before_analysis.get("columns") or []}
    after_norm_by_name = {
        str(item.get("column")): item for item in after_norm_analysis.get("columns") or []
    }
    imputed_by_column: dict[str, int] = {}
    selected_strategy: dict[str, str] = {}
    indicator_by_source: dict[str, str] = {}
    for indicator in indicator_columns:
        name = str(indicator)
        source_column = name.removesuffix("_missing_indicator")
        if source_column != name:
            indicator_by_source[source_column] = name
    for operation in operations:
        column = str(operation.get("column") or "")
        method = operation.get("method")
        if int(operation.get("imputedCount", 0) or 0) > 0 and method:
            imputed_by_column[column] = int(operation["imputedCount"])
            selected_strategy[column] = f"{method} imputation"
        elif operation.get("strategy") == "remove_columns":
            selected_strategy[column] = "Column deleted (approved)"
        elif operation.get("strategy") == "remove_rows":
            selected_strategy["(rows)"] = "Rows deleted (approved)"

    missing_columns: list[dict[str, Any]] = []
    column_names = dict.fromkeys(
        [
            *before_missing,
            *after_missing,
            *per_column_normalised,
            *imputed_by_column,
            *deleted_by_column,
        ]
    )
    for column in column_names:
        before = before_missing.get(column) or {}
        after = after_missing.get(column) or {}
        norm = per_column_normalised.get(column) or {}
        before_detail = before_by_name.get(column) or {}
        after_norm_detail = after_norm_by_name.get(column) or {}
        original_count = int(before.get("missing", 0) or 0)
        processed_count = int(after.get("missing", 0) or 0)
        normalised = int(
            norm.get("normalisedMarkers", norm.get("normalizedMarkers", before_detail.get("normalisedMarkers", 0))) or 0
        )
        imputed = int(imputed_by_column.get(column, 0) or 0)
        deleted = int(deleted_by_column.get(column, 0) or 0)
        after_norm_count = after_norm_detail.get("missing")
        after_norm_pct = after_norm_detail.get("missingPercentage")
        if after_norm_count is None:
            after_norm_count = original_count if not deleted else None
            after_norm_pct = before.get("missingPct") if not deleted else None
        delta = processed_count - original_count
        if imputed > 0:
            category, status_label = "imputed", "Imputed with approval"
        elif deleted > 0:
            category, status_label = "explicitly_deleted", "Explicitly deleted"
        elif normalised > 0 and delta == 0:
            category, status_label = "normalised_and_retained", "Markers normalised; missing retained"
        elif delta > 0:
            category, status_label = "newly_introduced", "New missing values"
        elif delta < 0:
            category, status_label = "reduced", "Missing values reduced"
        else:
            category, status_label = "retained", "Unchanged"
        missing_columns.append(
            {
                "column": column,
                "originalMissing": original_count,
                "originalMissingPct": before.get("missingPct"),
                "originalEmptyCells": int(
                    before_detail.get("originalEmptyCells", norm.get("originalEmptyCells", 0)) or 0
                ),
                "nativeMissingValues": before_detail.get("nativeMissingValues"),
                "normalisedMarkers": normalised,
                "normalizedMarkers": normalised,
                "normalisedMarkerRepresentations": norm.get("representations")
                or before_detail.get("representations")
                or {},
                "recognizedMarkers": before_detail.get("recognizedMarkers")
                or sorted(
                    str(token)
                    for token in (norm.get("representations") or {})
                    if str(token) not in {"(empty)", "(null)", "(whitespace)"}
                ),
                "afterNormalisationMissing": after_norm_count,
                "afterNormalisationMissingPct": after_norm_pct,
                "imputedCount": imputed,
                "deletedMissing": deleted,
                "processedMissing": processed_count,
                "processedMissingPct": after.get("missingPct"),
                "remainingMissing": processed_count,
                "newlyIntroduced": max(delta, 0),
                "resolved": max(-delta, 0),
                "selectedStrategy": selected_strategy.get(column, "Keep Missing Values"),
                "indicatorColumn": indicator_by_source.get(column),
                "handlingCategory": category,
                "status": "introduced" if delta > 0 else "resolved" if delta < 0 else "unchanged",
                "statusLabel": status_label,
            }
        )

    markers_standardised = report.get("missingMarkersStandardised")
    if markers_standardised is None:
        markers_standardised = standardisation.get("cellsStandardised")
    if markers_standardised is None:
        # Historical reports predate the explicit counter. Their audit trail still
        # records the affected record count for each marker-normalisation step.
        markers_standardised = sum(
            int(item.get("affectedRecords", 0) or 0)
            for item in history
            if item.get("transformation") == "missing_marker_normalization"
        )
    representations = report.get("missingMarkerRepresentations") or standardisation.get(
        "representations"
    ) or {}
    after_norm_total = after_norm_analysis.get("totalMissingValues")
    if after_norm_total is None:
        after_norm_total = sum(int(item["afterNormalisationMissing"]) for item in missing_columns
                               if item["afterNormalisationMissing"] is not None) or None
    imputed_total = sum(int(item.get("imputedCount", 0) or 0) for item in operations)
    deleted_total = sum(int(item.get("deletedMissing", 0) or 0) for item in operations)
    original_total = _sum_missing(before_missing)
    processed_total = _sum_missing(after_missing)

    uniqueness = quality.get("uniqueness") or {}
    repeated = report.get("repeatedIdentifiers") or quality.get("repeatedIdentifiers") or {}
    validity = quality.get("validity") or {}
    status_counts = validity.get("statusCounts") or {}
    normalizations = report.get("normalizations") or []
    type_conversions = [
        {
            "column": item.get("sourceColumn"),
            "targetColumn": item.get("targetColumn"),
            "valuesChanged": item.get("valuesChanged", 0),
            "actions": [note.get("action") for note in item.get("notes") or []],
        }
        for item in normalizations
    ]
    configured_rules = [
        {
            "column": column,
            "target": details.get("target"),
            "dtype": details.get("dtype"),
            "rule": details.get("rule"),
            "status": details.get("status", "not_evaluated"),
        }
        for column, details in (validity.get("byColumn") or {}).items()
    ]

    quality_dimensions: dict[str, Any] = {}
    for key in ("completeness", "uniqueness", "validity", "consistency"):
        dimension = quality.get(key) or {}
        if key == "validity":
            rules_evaluated = validity.get("validationRulesApplied") or []
        elif key == "consistency":
            rules_evaluated = dimension.get("rulesApplied") or []
        elif key == "uniqueness":
            rules_evaluated = dimension.get("columnsCompared") or []
        else:
            rules_evaluated = ["Non-missing cell count"] if dimension.get("denominator") else []
        quality_dimensions[key] = {
            "label": dimension.get("label", key.title()),
            "status": _dimension_status(dimension),
            "numerator": dimension.get("numerator"),
            "denominator": dimension.get("denominator"),
            "percentage": dimension.get("percentage"),
            "notEvaluated": bool(dimension.get("notEvaluated", False)),
            "rulesEvaluated": rules_evaluated,
            "rule": dimension.get("rule"),
            "formula": dimension.get("formula"),
            "issues": dimension.get("issues") or [],
        }

    original_checksum = report.get("originalChecksumSha256") or source.get("checksumSha256")
    processed_checksum = report.get("processedChecksumSha256") or verification.get(
        "processedChecksumSha256"
    )
    majority_cleanup = report.get("majorityCleanup") or {}
    expected_row_change = bool(
        report.get("deduplicationEnabled")
        or (strategy == "remove_rows" and approval.get("obtained"))
        or majority_cleanup
    )
    expected_column_change = bool(
        report.get("medicalOnly")
        or options.get("medicalOnly")
        or (strategy == "remove_columns" and approval.get("obtained"))
        or indicator_columns
        or report.get("dropEmptyColumns")
        or options.get("dropEmptyColumns")
        or options.get("columnSelection")
        or majority_cleanup
    )
    row_delta = (rows_after or 0) - (rows_before or 0)
    column_delta = (columns_after or 0) - (columns_before or 0)
    unexpected_rows = bool(row_delta) and (not expected_row_change or bool(
        report.get("unexpectedDropDetected")
    ))
    unexpected_columns = bool(column_delta) and not expected_column_change

    return {
        "generatedAt": report.get("timestamp"),
        "datasetId": report.get("datasetId") or source.get("datasetId"),
        "versionId": report.get("versionId") or source.get("versionId"),
        "sourceFile": source.get("originalFilename"),
        "datasetStructure": {
            "original": {"rows": rows_before, "columns": columns_before},
            "processed": {"rows": rows_after, "columns": columns_after},
            "rowDelta": row_delta,
            "columnDelta": column_delta,
            "addedColumns": schema.get("addedColumns") or [],
            "removedColumns": schema.get("removedColumns") or [],
            "renamedColumns": schema.get("renamedColumns") or [],
            "renamedColumnsNote": schema.get("renamedColumnsNote"),
            "dataTypeChanges": schema.get("dataTypeChanges") or [],
            "note": schema.get("note"),
        },
        "missingValues": {
            "steps": ["Normalize missing markers", "Analyse missing values", "Handle missing values"],
            "recognizedTokens": report.get("missingTokens") or list(DEFAULT_TOKENS),
            "markersStandardised": int(markers_standardised or 0),
            "markerRepresentations": representations,
            "perColumnNormalised": per_column_normalised,
            "originalTotal": original_total,
            "originalMissingPct": before_analysis.get("missingPercentage"),
            "originalEmptyCells": before_analysis.get("originalEmptyCells"),
            "originalWhitespaceCells": before_analysis.get("originalWhitespaceCells"),
            "nativeMissingValues": before_analysis.get("nativeMissingValues"),
            "normalizedMarkers": before_analysis.get("normalisedMarkers", markers_standardised),
            "afterNormalisationTotal": after_norm_total,
            "afterNormalisationMissingPct": after_norm_analysis.get("missingPercentage"),
            "imputedTotal": imputed_total,
            "deletedMissingTotal": deleted_total,
            "deletedRows": sum(int(item.get("deletedRows", 0) or 0) for item in operations),
            "deletedColumns": [item["column"] for item in missing_values.get("columnsRemoved") or []],
            "processedTotal": processed_total,
            "processedMissingPct": (
                report.get("missingValueAnalysisAfterPersisted") or {}
            ).get("missingPercentage"),
            "remainingMissing": processed_total,
            "strategy": strategy,
            "strategyLabel": strategy_label,
            "approval": approval,
            "indicatorColumns": list(indicator_columns),
            "imputationLog": operations,
            "byColumn": missing_columns,
            "newlyIntroducedColumns": [
                item["column"] for item in missing_columns if item["newlyIntroduced"] > 0
            ],
            "resolvedColumns": [item["column"] for item in missing_columns if item["resolved"] > 0],
            "policy": (
                "Step 1 normalises recognised missing markers in the processed copy only; this is not "
                "imputation and the original upload is byte-for-byte unchanged. Step 2 (imputation or "
                "deletion) runs only under explicit researcher approval and is logged per column. "
                "Retained missing values are never set to zero, and a reduction is claimed only when "
                "explicit approved handling actually imputed or deleted those cells."
            ),
        },
        "duplicates": {
            "originalExactDuplicateRows": report.get("originalExactDuplicateRows")
            or uniqueness.get("originalExactDuplicateRows", 0),
            "processedExactDuplicateRows": uniqueness.get("exactDuplicateRecordsDetected", 0),
            "duplicateRowsRemoved": report.get("duplicatesRemoved") or 0,
            "removalExplicitlyApproved": bool(report.get("deduplicationEnabled")),
            "columnsCompared": uniqueness.get("columnsCompared")
            or report.get("columnsComparedForDuplicates")
            or [],
            "repeatedIdentifiers": repeated,
            "note": uniqueness.get("originalDuplicateNote")
            or (
                "Repeated patient identifiers are counted separately and are not exact "
                "duplicate records."
            ),
        },
        "dataTypesAndValidity": {
            "dataTypeChanges": schema.get("dataTypeChanges") or [],
            "typeConversions": type_conversions,
            "configuredRules": configured_rules,
            "passedCount": status_counts.get("passed", 0),
            "failedCount": status_counts.get("failed", 0),
            "notEvaluatedCount": status_counts.get("not_evaluated", 0),
            "notEvaluatedStatus": "Not Evaluated",
            "validValueCount": validity.get("validValueCount"),
            "invalidValueCount": validity.get("invalidValueCount"),
            "note": (
                "Validity rules come from the approved common-schema mapping only. No medical "
                "range or unit is guessed; columns without a defensible rule are not evaluated."
            ),
        },
        "qualityDimensions": quality_dimensions,
        "transformationHistory": {
            "transformationCount": len(history),
            "transformations": history,
            "requiredFields": [
                "column",
                "transformation",
                "originalValue",
                "processedValue",
                "affectedRecords",
                "executionStatus",
                "timestamp",
                "approvalRequired",
                "approvalObtained",
                "approvalBasis",
            ],
        },
        "preservationVerification": {
            "originalChecksumSha256": original_checksum,
            "processedChecksumSha256": processed_checksum,
            "checksumsExpectedToDiffer": True,
            "originalRows": rows_before,
            "processedRows": rows_after,
            "originalColumns": columns_before,
            "processedColumns": columns_after,
            "unexpectedRowChanges": unexpected_rows,
            "unexpectedColumnChanges": unexpected_columns,
            "verificationResult": (
                "passed" if verification.get("passed") else
                "failed" if verification else "not_verified"
            ),
            "note": (
                "The processed checksum is expected to differ because the processed copy is a "
                "new governed artifact. It is recorded for integrity, not equality with the source."
            ),
            "preservation": preservation,
            "verification": verification,
        },
    }


def comparison_csv(comparison: dict[str, Any]) -> str:
    """Return a flat CSV rendering of the comparison artifact."""
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["section", "metric", "original", "processed", "details"])
    structure = comparison.get("datasetStructure") or {}
    writer.writerow(["Dataset structure", "rows", structure.get("original", {}).get("rows"),
                     structure.get("processed", {}).get("rows"), ""])
    writer.writerow(["Dataset structure", "columns", structure.get("original", {}).get("columns"),
                     structure.get("processed", {}).get("columns"), ""])
    writer.writerow(["Dataset structure", "columns added", "", "",
                     ", ".join(structure.get("addedColumns") or [])])
    writer.writerow(["Dataset structure", "columns removed", "", "",
                     ", ".join(structure.get("removedColumns") or [])])
    writer.writerow(["Dataset structure", "columns renamed", "", "",
                     ", ".join(structure.get("renamedColumns") or [])])
    missing = comparison.get("missingValues") or {}
    writer.writerow(["Missing values", "total missing", missing.get("originalTotal"),
                     missing.get("processedTotal"), ""])
    writer.writerow(["Missing values", "markers standardised (normalisation only)", "",
                     missing.get("markersStandardised"), "not imputation"])
    writer.writerow(["Missing values", "original empty cells", "",
                     missing.get("originalEmptyCells"), "distinct from normalised markers"])
    writer.writerow(["Missing values", "after normalisation", "",
                     missing.get("afterNormalisationTotal"),
                     f"{missing.get('afterNormalisationMissingPct')}% of cells"])
    writer.writerow(["Missing values", "imputed with approval", "",
                     missing.get("imputedTotal"), missing.get("strategyLabel", "")])
    writer.writerow(["Missing values", "explicitly deleted missing", "",
                     missing.get("deletedMissingTotal"),
                     f"rows removed: {missing.get('deletedRows', 0)}"])
    writer.writerow(["Missing values", "remaining missing", "",
                     missing.get("remainingMissing"),
                     f"{missing.get('processedMissingPct')}% of cells"])
    writer.writerow(["Missing values", "approval", "",
                     (missing.get("approval") or {}).get("obtained"),
                     (missing.get("approval") or {}).get("basis", "")])
    for item in missing.get("byColumn") or []:
        writer.writerow(["Missing values", f"missing: {item['column']}",
                         item.get("originalMissing"), item.get("processedMissing"),
                         f"after normalisation={item.get('afterNormalisationMissing')}; "
                         f"normalised={item.get('normalisedMarkers')}; "
                         f"imputed={item.get('imputedCount')}; "
                         f"deleted={item.get('deletedMissing')}; "
                         f"strategy={item.get('selectedStrategy')}; "
                         f"{item.get('statusLabel', '')}"])
    duplicates = comparison.get("duplicates") or {}
    writer.writerow(["Duplicates", "exact duplicate rows",
                     duplicates.get("originalExactDuplicateRows"),
                     duplicates.get("processedExactDuplicateRows"), ""])
    writer.writerow(["Duplicates", "duplicate rows removed", "",
                     duplicates.get("duplicateRowsRemoved"),
                     f"explicitly approved: {duplicates.get('removalExplicitlyApproved')}"])
    repeated = duplicates.get("repeatedIdentifiers") or {}
    writer.writerow(["Duplicates", "repeated identifier rows", "",
                     repeated.get("totalRepeatedRows", 0), repeated.get("status", "")])
    for key, dimension in (comparison.get("qualityDimensions") or {}).items():
        writer.writerow(["Quality", key, dimension.get("numerator"), dimension.get("denominator"),
                         f"{dimension.get('status')}; {dimension.get('percentage')}%"])
    validity = comparison.get("dataTypesAndValidity") or {}
    writer.writerow(["Validity", "columns passed", "", validity.get("passedCount"), ""])
    writer.writerow(["Validity", "columns failed", "", validity.get("failedCount"), ""])
    writer.writerow(["Validity", "columns not evaluated", "", validity.get("notEvaluatedCount"), ""])
    for item in (comparison.get("transformationHistory") or {}).get("transformations") or []:
        writer.writerow(["Transformation", item.get("transformation"), "",
                         item.get("processedValue"),
                         f"column={item.get('column')}; records={item.get('affectedRecords')}; "
                         f"status={item.get('executionStatus')}; "
                         f"approval={item.get('approvalRequired')}/{item.get('approvalObtained')}"])
    preservation = comparison.get("preservationVerification") or {}
    writer.writerow(["Preservation", "checksum sha256",
                     preservation.get("originalChecksumSha256"),
                     preservation.get("processedChecksumSha256"), "checksums expected to differ"])
    writer.writerow(["Preservation", "verification result", "",
                     preservation.get("verificationResult"),
                     f"unexpected rows={preservation.get('unexpectedRowChanges')}; "
                     f"unexpected columns={preservation.get('unexpectedColumnChanges')}"])
    return output.getvalue()


def comparison_pdf_lines(comparison: dict[str, Any]) -> list[str]:
    """Return plain-text lines for a printable PDF artifact."""
    lines = [
        "MedDataHub ETL Before-and-After Comparison",
        f"Dataset: {comparison.get('datasetId') or ''}",
        f"Version: {comparison.get('versionId') or ''}",
        f"Generated: {comparison.get('generatedAt') or ''}",
        f"Source file: {comparison.get('sourceFile') or ''}",
    ]
    structure = comparison.get("datasetStructure") or {}
    lines.append(
        f"Rows: {structure.get('original', {}).get('rows')} -> "
        f"{structure.get('processed', {}).get('rows')}"
    )
    lines.append(
        f"Columns: {structure.get('original', {}).get('columns')} -> "
        f"{structure.get('processed', {}).get('columns')}"
    )
    lines.append(f"Columns added: {', '.join(structure.get('addedColumns') or []) or 'none'}")
    lines.append(f"Columns removed: {', '.join(structure.get('removedColumns') or []) or 'none'}")
    lines.append(f"Columns renamed: {', '.join(structure.get('renamedColumns') or []) or 'none'}")
    missing = comparison.get("missingValues") or {}
    lines.append(
        f"Missing cells: {missing.get('originalTotal')} (original) -> "
        f"{missing.get('afterNormalisationTotal')} (after normalisation) -> "
        f"{missing.get('processedTotal')} (after handling)"
    )
    lines.append(
        f"Missing percentages: {missing.get('originalMissingPct')}% -> "
        f"{missing.get('afterNormalisationMissingPct')}% (normalised) -> "
        f"{missing.get('processedMissingPct')}% (final)"
    )
    lines.append(
        f"Original empty cells: {missing.get('originalEmptyCells')}; "
        f"markers normalised: {missing.get('markersStandardised')} (not imputation); "
        f"native missing: {missing.get('nativeMissingValues')}"
    )
    lines.append(
        f"Selected strategy: {missing.get('strategyLabel')}; "
        f"approval obtained: {(missing.get('approval') or {}).get('obtained')}"
    )
    lines.append(
        f"Imputed with approval: {missing.get('imputedTotal')}; "
        f"explicitly deleted missing: {missing.get('deletedMissingTotal')}; "
        f"remaining missing: {missing.get('remainingMissing')}"
    )
    for item in missing.get("byColumn") or []:
        lines.append(
            f"- {item['column']}: original={item.get('originalMissing')}, "
            f"after normalisation={item.get('afterNormalisationMissing')}, "
            f"normalised={item.get('normalisedMarkers')}, "
            f"imputed={item.get('imputedCount')}, deleted={item.get('deletedMissing')}, "
            f"final={item.get('processedMissing')}, "
            f"strategy={item.get('selectedStrategy')}, status={item.get('statusLabel')}"
        )
    for item in missing.get("imputationLog") or []:
        summary = item.get("statisticalSummary") or {}
        lines.append(
            f"- Imputation audit: {item.get('column')}, method={item.get('method')}, "
            f"imputed={item.get('imputedCount')}, value={item.get('value')}, "
            f"statistic={summary.get('statistic')}, approval={item.get('approvalObtained')}, "
            f"execution={item.get('executionStatus')}, timestamp={item.get('timestamp')}"
        )
    lines.append(missing.get("policy", ""))
    duplicates = comparison.get("duplicates") or {}
    lines.append(
        f"Exact duplicate rows: {duplicates.get('originalExactDuplicateRows')} -> "
        f"{duplicates.get('processedExactDuplicateRows')}"
    )
    lines.append(f"Duplicate rows removed: {duplicates.get('duplicateRowsRemoved')}")
    repeated = duplicates.get("repeatedIdentifiers") or {}
    lines.append(f"Repeated identifier rows: {repeated.get('totalRepeatedRows', 0)}")
    for key, dimension in (comparison.get("qualityDimensions") or {}).items():
        lines.append(
            f"{dimension.get('label', key)}: {dimension.get('status')} "
            f"({dimension.get('numerator')}/{dimension.get('denominator')}, "
            f"{dimension.get('percentage')}%)"
        )
    validity = comparison.get("dataTypesAndValidity") or {}
    lines.append(
        f"Validity columns: passed={validity.get('passedCount')} "
        f"failed={validity.get('failedCount')} "
        f"not evaluated={validity.get('notEvaluatedCount')}"
    )
    history = (comparison.get("transformationHistory") or {}).get("transformations") or []
    lines.append(f"Transformations recorded: {len(history)}")
    for item in history:
        lines.append(
            f"- {item.get('transformation')} on {item.get('column')}: "
            f"{item.get('affectedRecords')} record(s); {item.get('executionStatus')}; "
            f"approval required={item.get('approvalRequired')}, "
            f"obtained={item.get('approvalObtained')}"
        )
    preservation = comparison.get("preservationVerification") or {}
    lines.append(f"Original SHA-256: {preservation.get('originalChecksumSha256')}")
    lines.append(f"Processed SHA-256: {preservation.get('processedChecksumSha256')}")
    lines.append("Checksums are expected to differ; the processed copy is a new artifact.")
    lines.append(f"Verification result: {preservation.get('verificationResult')}")
    lines.append(f"Unexpected row changes: {preservation.get('unexpectedRowChanges')}")
    lines.append(f"Unexpected column changes: {preservation.get('unexpectedColumnChanges')}")
    return lines


def build_all_reports(log: dict[str, Any]) -> dict[str, Any]:
    report = log.get("etl_quality_report") or {}
    return {
        "datasetSummary": dataset_summary(report, log),
        "missingValueReport": missing_value_report(report),
        "duplicateReport": duplicate_report(report),
        "dataQualityReport": data_quality_report(report),
        "transformationHistory": transformation_history_report(log),
        "comparisonReport": comparison_report(report, log),
    }
