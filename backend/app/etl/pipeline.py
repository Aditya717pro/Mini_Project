from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from app.etl.duplicate_service import verify_no_exact_duplicates
from app.etl.extract import (
    MISSING_TOKENS,
    ExtractionProfile,
    ExtractResult,
    build_profile,
    extract_dataset,
)
from app.etl.load import publish_processed_output
from app.etl.missing_values import (
    MissingValueResult,
    analyse_missing_values,
    apply_missing_values,
    standardised_missing,
)
from app.etl.options import EtlOptions, preservation_summary
from app.etl.transform import TransformResult, transform_dataset
from app.models.enums import FileFormat
from app.services.medical_column_service import filter_medical_columns
from app.services.storage_service import StorageService


@dataclass
class PipelineResult:
    extracted: ExtractResult
    transformed: TransformResult
    processed_path: Path
    log_path: Path
    transformation_log: dict[str, Any]
    raw_profile: ExtractionProfile
    medical_profile: ExtractionProfile
    missing_result: MissingValueResult


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value)


def _effective_mapping(
    approved_mapping: dict[str, str | None],
    detected_mapping: dict[str, str | None],
    retained_columns: list[str],
) -> dict[str, str | None]:
    retained = set(retained_columns)
    effective = {
        str(source): str(target) if target is not None else None
        for source, target in approved_mapping.items()
        if str(source) in retained
    }
    for source, target in detected_mapping.items():
        if str(source) in retained and str(source) not in effective:
            effective[str(source)] = str(target) if target is not None else None
    return effective


def run_pipeline(
    *,
    raw_path: str | Path,
    file_format: FileFormat,
    approved_mapping: dict[str, str | None],
    storage: StorageService,
    dataset_id: str,
    version_id: str,
    source_checksum: str = "",
    options: EtlOptions | None = None,
) -> PipelineResult:
    options = options or EtlOptions()
    raw_profile = extract_dataset(
        raw_path, file_format, drop_empty_columns=options.drop_empty_columns
    )
    extracted = raw_profile
    raw_rows = extracted.profile.row_count
    raw_columns = extracted.profile.column_count
    raw_column_names = [str(column) for column in extracted.dataframe.columns]
    retained_columns = [str(column) for column in extracted.dataframe.columns]

    medical: Any = None
    excluded_columns: list[dict[str, Any]] = []
    if options.medical_only:
        medical = filter_medical_columns(extracted.dataframe)
        if len(medical.output_columns) == 0:
            raise ValueError("No medical columns were detected after automatic privacy filtering")
        processed_frame = medical.frame
        retained_columns = [str(column) for column in medical.frame.columns]
        column_selection = medical.summary
        excluded_columns = [
            {
                "sourceColumn": decision.source,
                "reason": decision.reason,
                "classification": decision.category,
            }
            for decision in medical.decisions
            if not decision.approved
        ]
        effective_mapping = _effective_mapping(
            approved_mapping, medical.mapping, retained_columns
        )
    else:
        processed_frame = extracted.dataframe
        column_selection = preservation_summary(processed_frame, options)
        effective_mapping = {
            str(source): str(target) if target is not None else None
            for source, target in approved_mapping.items()
            if str(source) in set(retained_columns)
        }

    medical_profile = build_profile(
        processed_frame,
        extracted.profile.sheet_name,
        duplicate_columns=extracted.profile.duplicate_columns,
        source_filename=extracted.profile.source_filename,
        source_format=extracted.profile.source_format,
        sheets=extracted.profile.sheets,
    )
    missing_result = apply_missing_values(processed_frame, options.missing_values)
    if not missing_result.valid_values_preserved:
        raise ValueError("Missing-value processing changed a valid source value")
    processed_frame = missing_result.dataframe
    extracted.dataframe = processed_frame
    extracted.profile = build_profile(
        processed_frame,
        extracted.profile.sheet_name,
        duplicate_columns=extracted.profile.duplicate_columns,
        source_filename=extracted.profile.source_filename,
        source_format=extracted.profile.source_format,
        sheets=extracted.profile.sheets,
        missing_fn=standardised_missing,
    )

    mapping_notes = (
        {
            decision.source: decision.reason
            for decision in medical.decisions
            if not decision.approved or not decision.common_target
        }
        if medical is not None
        else {}
    )
    transformed = transform_dataset(
        processed_frame,
        effective_mapping,
        mapping_notes=mapping_notes,
        medical_filter=column_selection,
        remove_duplicates=options.remove_duplicates,
        deduplicate_columns=options.deduplicate_columns,
        missing_fn=standardised_missing,
    )
    output_frame = transformed.dataframe.drop(
        columns=[
            column
            for column in ["_source_row_number", "_duplicate_record"]
            if column in transformed.dataframe.columns
        ],
        errors="ignore",
    )
    transformed.dataframe = output_frame

    output_columns = [str(column) for column in output_frame.columns]
    timestamp = datetime.now(UTC).isoformat()
    preservation = {
        "columnsPreserved": len(output_columns) == raw_columns,
        "rowsPreserved": len(output_frame) == raw_rows,
        "columnsBefore": raw_columns,
        "columnsAfter": len(output_columns),
        "rowsBefore": raw_rows,
        "rowsAfter": len(output_frame),
        "columnsDropped": max(raw_columns - len(output_columns), 0),
        "rowsDropped": max(raw_rows - len(output_frame), 0),
        "medicalOnly": options.medical_only,
        "deduplicationEnabled": options.remove_duplicates,
        "duplicatesDetected": transformed.duplicate_count,
        "duplicatesRemoved": transformed.duplicates_removed,
        "missingValueStrategy": options.missing_values.strategy,
        "rowsRemovedByMissingValues": len(missing_result.rows_removed),
        "columnsRemovedByMissingValues": [item["column"] for item in missing_result.columns_removed],
        "sourceColumns": raw_column_names,
        "outputColumns": output_columns,
    }
    lineage = [
        {
            "stage": "extract",
            "source": extracted.profile.source_filename or str(raw_path),
            "format": extracted.profile.source_format,
            "sheets": [sheet.name for sheet in raw_profile.profile.sheets],
            "rows": raw_rows,
            "columns": raw_columns,
        },
        (
            {
                "stage": "medical_filter",
                "rows": len(processed_frame),
                "columns": len(processed_frame.columns),
                "excludedColumns": excluded_columns,
            }
            if options.medical_only
            else {
                "stage": "preserve_columns",
                "rows": len(processed_frame),
                "columns": len(processed_frame.columns),
                "policy": column_selection.get("policy"),
            }
        ),
        {
            "stage": "missing_values",
            "strategy": options.missing_values.strategy,
            "strategyLabel": missing_result.before["strategyLabel"],
            "missingDetected": missing_result.before["totalMissingValues"],
            "cellsStandardised": missing_result.standardisation["cellsStandardised"],
            "rowsRemoved": len(missing_result.rows_removed),
            "columnsRemoved": [item["column"] for item in missing_result.columns_removed],
            "imputedCells": sum(int(item.get("filled", 0)) for item in missing_result.operations),
        },
        {
            "stage": "normalise_and_validate",
            "mappings": effective_mapping,
            "normalisations": transformed.normalization_summary,
        },
        (
            {
                "stage": "exact_deduplicate",
                "rowsBefore": transformed.deduplication_report["rowsBeforeDedup"],
                "rowsAfter": transformed.deduplication_report["rowsAfterDedup"],
            }
            if options.remove_duplicates
            else {
                "stage": "duplicate_detection",
                "rowsBefore": len(output_frame),
                "rowsAfter": len(output_frame),
                "duplicatesDetected": transformed.duplicate_count,
                "duplicatesRemoved": 0,
            }
        ),
        {
            "stage": "load",
            "outputRows": len(output_frame),
            "outputColumns": output_columns,
        },
    ]

    transformation_log: dict[str, Any] = {
        "dataset_id": dataset_id,
        "version_id": version_id,
        "timestamp": timestamp,
        "rows_in": raw_rows,
        "rows_out": len(output_frame),
        "columns_in": raw_columns,
        "columns_out": len(output_frame.columns),
        "etl_options": options.as_dict(),
        "approved_mapping": effective_mapping,
        "medical_filter": column_selection,
        "column_selection": column_selection,
        "preservation": preservation,
        "source_metadata": {
            "datasetId": dataset_id,
            "versionId": version_id,
            "originalFilename": extracted.profile.source_filename or Path(raw_path).name,
            "fileFormat": extracted.profile.source_format,
            "checksumSha256": source_checksum,
            "sheets": [
                {
                    "name": sheet.name,
                    "rows": sheet.row_count,
                    "columns": sheet.column_count,
                }
                for sheet in raw_profile.profile.sheets
            ],
            "extractedColumns": raw_column_names,
        },
        "lineage": lineage,
        "logs": transformed.logs,
        "missing_counts": transformed.column_missing_counts,
        "missing_counts_by_target": transformed.missing_counts,
        "missing_tokens": sorted(MISSING_TOKENS),
        "missing_values": missing_result.as_report(),
        "missing_value_analysis": missing_result.before,
        "missing_value_analysis_after": missing_result.after,
        "missing_value_config": options.missing_values.as_dict(),
        "duplicate_count": transformed.duplicate_count,
        "duplicates_removed": transformed.duplicates_removed,
        "deduplication_report": transformed.deduplication_report,
        "validation_summary": transformed.validation_summary,
        "normalization_summary": transformed.normalization_summary,
        "derived_measurement_checks": transformed.derived_checks,
        "invalid_counts": transformed.invalid_counts,
        "error_counts": transformed.error_counts,
        "warning_counts": transformed.warning_counts,
        "row_issues": transformed.row_issues,
        "review_count": transformed.review_count,
        "profile_issues": raw_profile.profile.issues,
        "ambiguous_date_columns": raw_profile.profile.ambiguous_date_columns,
        "unit_conversions": [
            {
                "action": item.get("action"),
                "sourceColumn": item.get("field"),
                "targetColumn": effective_mapping.get(str(item.get("field"))),
                "note": item.get("detail"),
                "level": item.get("level", "INFO"),
            }
            for item in transformed.logs
            if item.get("action") in {"unit_conversion", "unit_not_stated"}
        ],
        "preservation_policy": (
            "Original uploaded file retained unchanged; every source column and row is preserved unless "
            "medical-only column selection, explicit missing-value deletion or duplicate-row removal is "
            "enabled. Recognised missing values are standardised and retained by default."
        ),
        "privacy_policy": (
            "No patient identifiers or excluded raw values are written to reports or logs."
            if options.medical_only
            else "Source values are written only to the governed processed dataset; reports and logs exclude raw rows."
        ),
    }

    processed_path, log_path = publish_processed_output(
        dataframe=output_frame,
        transformation_log=transformation_log,
        storage=storage,
        dataset_id=dataset_id,
        version_id=version_id,
    )

    try:
        loaded = pd.read_csv(processed_path, dtype=str, keep_default_na=False)
    except (OSError, pd.errors.ParserError) as error:
        raise ValueError(f"Processed output could not be verified: {error}") from error
    remaining_duplicates = verify_no_exact_duplicates(loaded, output_columns)
    expected_remaining = 0 if options.remove_duplicates else transformed.duplicate_count
    duplicates_verified = remaining_duplicates == expected_remaining
    row_order_verified = (
        list(loaded.columns) == output_columns
        and len(loaded) == len(output_frame)
        and all(
            all(
                _csv_cell(value) == str(loaded.iloc[row_index][column])
                for column, value in row.items()
            )
            for row_index, (_, row) in enumerate(output_frame.iterrows())
        )
    )
    persisted_missing = analyse_missing_values(loaded, options.missing_values)
    expected_missing = missing_result.after
    missing_statistics_match = (
        persisted_missing["totalMissingValues"] == expected_missing["totalMissingValues"]
        and persisted_missing["rowsWithMissing"] == expected_missing["rowsWithMissing"]
        and {
            item["column"]: item["missing"] for item in persisted_missing["columns"]
        }
        == {item["column"]: item["missing"] for item in expected_missing["columns"]}
    )
    verification = {
        "performedAt": datetime.now(UTC).isoformat(),
        "columnsVerified": list(loaded.columns),
        "rowsVerified": len(loaded),
        "columnCountMatches": list(loaded.columns) == output_columns,
        "rowCountMatches": len(loaded) == len(output_frame),
        "rowOrderAndValuesMatch": row_order_verified,
        "remainingExactDuplicates": remaining_duplicates,
        "expectedRemainingExactDuplicates": expected_remaining,
        "duplicatesVerified": duplicates_verified,
        "deduplicationEnabled": options.remove_duplicates,
        "missingStatisticsMatch": missing_statistics_match,
        "missingValuesInPersistedOutput": persisted_missing["totalMissingValues"],
        "missingValuesExpected": expected_missing["totalMissingValues"],
        "validValuesPreservedByMissingHandling": missing_result.valid_values_preserved,
        "passed": (
            list(loaded.columns) == output_columns
            and len(loaded) == len(output_frame)
            and row_order_verified
            and duplicates_verified
            and missing_statistics_match
            and missing_result.valid_values_preserved
        ),
    }
    transformation_log["load_verification"] = verification

    raw_missing = {
        item["column"]: {
            "missing": item["missing"],
            "missingPct": item["missingPercentage"],
            "nonMissing": item["nonMissing"],
            "nonMissingPct": item["nonMissingPercentage"],
        }
        for item in missing_result.before["columns"]
    }
    processed_missing = {
        item["column"]: {
            "missing": item["missing"],
            "missingPct": item["missingPercentage"],
            "nonMissing": item["nonMissing"],
            "nonMissingPct": item["nonMissingPercentage"],
        }
        for item in missing_result.after["columns"]
    }
    total_cells = len(output_frame) * max(len(output_columns), 1)
    missing_cells = sum(int(item["missing"]) for item in processed_missing.values())
    invalid_cells = sum(int(v) for v in transformed.error_counts.values())
    completeness_pct = round(((total_cells - missing_cells) / total_cells) * 100, 4) if total_cells else 100.0
    validity_pct = round(((total_cells - invalid_cells) / total_cells) * 100, 4) if total_cells else 100.0
    uniqueness_pct = round(((len(output_frame) - transformed.duplicate_count) / len(output_frame)) * 100, 4) if len(output_frame) else 100.0
    consistency_issues = len(transformed.warning_counts) + len([c for c in transformed.derived_checks if c.get("status") not in {"ok", "not_assessable", None}])
    consistency_pct = round(((max(len(output_frame), 1) - min(consistency_issues, max(len(output_frame), 1))) / max(len(output_frame), 1)) * 100, 4)
    data_quality = {
        "completeness": {
            "label": "Completeness",
            "numerator": total_cells - missing_cells,
            "denominator": total_cells,
            "percentage": completeness_pct,
            "rule": "Non-missing cell values / total output cells. Missing tokens (including '?') are counted as missing, not invalid.",
        },
        "uniqueness": {
            "label": "Uniqueness",
            "numerator": max(len(output_frame) - transformed.duplicate_count, 0),
            "denominator": len(output_frame),
            "percentage": uniqueness_pct,
            "rule": "Rows not detected as exact duplicates / total output rows. Detection uses configured columns (all retained by default).",
        },
        "validity": {
            "label": "Validity",
            "numerator": max(total_cells - invalid_cells, 0),
            "denominator": total_cells,
            "percentage": validity_pct,
            "rule": "Cells without validation errors / total output cells. Missing values are excluded from invalid-value counts.",
        },
        "consistency": {
            "label": "Consistency",
            "numerator": max(max(len(output_frame), 1) - min(consistency_issues, max(len(output_frame), 1)), 0),
            "denominator": max(len(output_frame), 1),
            "percentage": consistency_pct,
            "rule": "Rows not implicated by warning/derived-consistency checks / total rows. Warnings (e.g. ambiguous dates, range categories) are reported separately.",
        },
        "missingBeforeByColumn": raw_missing,
        "missingAfterByColumn": processed_missing,
        "overallScoreExcluded": True,
    }
    unexpected_drops = (
        not options.medical_only
        and not options.remove_duplicates
        and options.missing_values.strategy in {"preserve", "impute"}
        and (len(output_frame) != raw_rows or len(output_columns) != raw_columns)
    )
    preservation["unexpectedDropDetected"] = unexpected_drops

    etl_quality_report = {
        "timestamp": timestamp,
        "datasetId": dataset_id,
        "versionId": version_id,
        "rowsBefore": raw_rows,
        "rowsAfter": len(output_frame),
        "rowsRemovedByDeduplication": transformed.duplicates_removed,
        "columnsBefore": raw_columns,
        "columnsAfter": len(output_frame.columns),
        "rowsPreserved": preservation["rowsPreserved"],
        "columnsPreserved": preservation["columnsPreserved"],
        "rowsDropped": preservation["rowsDropped"],
        "columnsDropped": preservation["columnsDropped"],
        "duplicateCount": transformed.duplicate_count,
        "duplicatesDetected": transformed.duplicate_count,
        "duplicatesRemoved": transformed.duplicates_removed,
        "deduplicationEnabled": options.remove_duplicates,
        "medicalOnly": options.medical_only,
        "retainedColumns": output_columns,
        "medicalColumnsRetained": output_columns if options.medical_only else [],
        "columnsComparedForDuplicates": transformed.deduplication_report["columnsCompared"],
        "excludedColumns": excluded_columns,
        "missingTokens": sorted(MISSING_TOKENS),
        "missingByColumn": transformed.column_missing_counts,
        "missingBeforeByColumn": raw_missing,
        "missingAfterByColumn": processed_missing,
        "missingValueStrategy": options.missing_values.strategy,
        "missingValueStrategyLabel": missing_result.before["strategyLabel"],
        "missingValues": missing_result.as_report(),
        "missingValueAnalysis": missing_result.before,
        "missingValueAnalysisAfterPersisted": persisted_missing,
        "errorsByColumn": transformed.error_counts,
        "warningsByColumn": transformed.warning_counts,
        "deduplication": transformed.deduplication_report,
        "validation": transformed.validation_summary,
        "normalizations": transformed.normalization_summary,
        "derivedChecks": transformed.derived_checks,
        "profileIssues": raw_profile.profile.issues,
        "ambiguousDateColumns": raw_profile.profile.ambiguous_date_columns,
        "unitConversions": transformation_log["unit_conversions"],
        "options": options.as_dict(),
        "preservation": preservation,
        "dataQuality": data_quality,
        "unexpectedDropDetected": unexpected_drops,
        "lineage": lineage,
        "source": transformation_log["source_metadata"],
        "loadVerification": verification,
        "processingSteps": [
            "extract",
            "medical_column_filter" if options.medical_only else "preserve_columns",
            "missing_value_detection",
            "missing_value_standardisation",
            (
                "missing_value_row_removal"
                if options.missing_values.strategy == "remove_rows"
                else (
                    "missing_value_column_removal"
                    if options.missing_values.strategy == "remove_columns"
                    else (
                        "missing_value_imputation"
                        if options.missing_values.strategy == "impute"
                        else "missing_values_preserved"
                    )
                )
            ),
            "safe_type_normalisation",
            "validation_flagging",
            "exact_duplicate_detection",
            "exact_duplicate_removal" if options.remove_duplicates else "duplicate_rows_preserved",
            "load",
            "post_load_verification",
        ],
    }
    transformation_log["etl_quality_report"] = etl_quality_report

    if not verification["passed"]:
        raise ValueError("Processed output failed post-load verification")

    return PipelineResult(
        extracted=extracted,
        transformed=transformed,
        processed_path=processed_path,
        log_path=log_path,
        transformation_log=transformation_log,
        raw_profile=raw_profile.profile,
        medical_profile=medical_profile,
        missing_result=missing_result,
    )
