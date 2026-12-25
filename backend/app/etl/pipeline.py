from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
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
from app.etl.load import publish_processed_output, publish_transformation_log
from app.etl.majority_cleanup import apply_majority_cleanup
from app.etl.missing_values import (
    MissingValueConfig,
    MissingValueResult,
    analyse_missing_values,
    apply_missing_values,
    standardised_missing,
)
from app.etl.options import EtlOptions, preservation_summary
from app.etl.progress import EtlProgressReporter
from app.etl.quality import assess_quality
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


OPT_IN_TRANSFORMATIONS = {"medical_only_column_selection", "exact_duplicate_removal"}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


OPT_IN_MISSING_TRANSFORMATIONS = {
    "missing_value_imputation_mean",
    "missing_value_imputation_median",
    "missing_value_imputation_mode",
    "missing_value_imputation_constant",
    "missing_value_row_removal",
    "missing_value_column_removal",
    "missing_indicator_added",
}


def _missing_value_history(result: MissingValueResult) -> list[dict[str, Any]]:
    """Build auditable history entries for marker normalisation and approved handling."""
    entries: list[dict[str, Any]] = []
    timestamp = result.timestamp
    for column in result.before["columns"]:
        name = str(column["column"])
        normalised = int(column.get("normalisedMarkers", 0) or 0)
        if not normalised:
            continue
        empty = int(column.get("originalEmptyCells", 0) or 0)
        markers = ", ".join(column.get("recognizedMarkers") or []) or "recognised markers"
        entries.append(
            {
                "column": name,
                "transformation": "missing_marker_normalization",
                "originalValue": f"{markers}; {empty} original empty cell(s)",
                "processedValue": "missing (null)",
                "reason": (
                    f"Normalised {normalised} recognised missing marker(s) in the processed copy only "
                    "(original upload unchanged; no imputation)."
                ),
                "affectedRecords": normalised,
                "timestamp": timestamp,
            }
        )
    for operation in result.operations:
        if int(operation.get("imputedCount", 0) or 0) > 0 and operation.get("method"):
            summary = operation.get("statisticalSummary") or {}
            entries.append(
                {
                    "column": str(operation["column"]),
                    "transformation": f"missing_value_imputation_{operation['method']}",
                    "originalValue": "missing (null)",
                    "processedValue": "" if operation.get("value") is None else str(operation["value"]),
                    "reason": (
                        f"Explicitly approved {operation['method']} imputation of "
                        f"{operation['imputedCount']} missing value(s). "
                        f"{summary.get('note', '')} {result.approval.get('basis', '')}"
                    ).strip(),
                    "affectedRecords": int(operation["imputedCount"]),
                    "timestamp": operation.get("timestamp", timestamp),
                }
            )
        if int(operation.get("deletedMissing", 0) or 0) > 0:
            if operation.get("strategy") == "remove_rows":
                entries.append(
                    {
                        "column": "(rows)",
                        "transformation": "missing_value_row_removal",
                        "originalValue": "rows containing missing values",
                        "processedValue": "rows removed",
                        "reason": (
                            f"Explicitly approved removal of {operation.get('deletedRows', 0)} row(s) "
                            f"containing {operation['deletedMissing']} missing value(s). "
                            f"{result.approval.get('basis', '')}"
                        ).strip(),
                        "affectedRecords": int(operation["deletedMissing"]),
                        "timestamp": operation.get("timestamp", timestamp),
                    }
                )
            elif operation.get("strategy") == "remove_columns":
                entries.append(
                    {
                        "column": str(operation["column"]),
                        "transformation": "missing_value_column_removal",
                        "originalValue": f"{operation['originalMissingCount']} missing value(s)",
                        "processedValue": "column removed",
                        "reason": (
                            "Explicitly approved removal of selected column containing missing values. "
                            f"{result.approval.get('basis', '')}"
                        ).strip(),
                        "affectedRecords": int(operation["deletedMissing"]),
                        "timestamp": operation.get("timestamp", timestamp),
                    }
                )
    for indicator in result.indicator_columns:
        source_column = indicator.removesuffix("_missing_indicator")
        originally_missing = sum(
            1
            for value in result.dataframe[indicator]
            if str(value) == "originally_missing"
        )
        entries.append(
            {
                "column": indicator,
                "transformation": "missing_indicator_added",
                "originalValue": "n/a (new indicator column)",
                "processedValue": "originally_missing / present",
                "reason": (
                    f"Approved indicator column for '{source_column}' distinguishing originally "
                    f"missing ({originally_missing}) from present values. "
                    f"{result.approval.get('basis', '')}"
                ).strip(),
                "affectedRecords": originally_missing,
                "timestamp": timestamp,
            }
        )
    return entries


def _add_approval_metadata(
    history: list[dict[str, Any]],
    approved_mapping: dict[str, str | None],
    missing_config: MissingValueConfig | None = None,
) -> list[dict[str, Any]]:
    """Attach execution status and truthful user-approval provenance to each step."""
    approved = {
        str(source): str(target) for source, target in approved_mapping.items() if target
    }
    missing_config = missing_config or MissingValueConfig()
    for entry in history:
        transformation = str(entry.get("transformation", ""))
        column = str(entry.get("column", ""))
        if transformation in OPT_IN_TRANSFORMATIONS or transformation in OPT_IN_MISSING_TRANSFORMATIONS:
            required, obtained = True, missing_config.approval_obtained
            basis = missing_config.approval_basis()
        elif transformation == "missing_marker_normalization":
            required, obtained = False, None
            basis = (
                "Default missing-marker normalisation on the processed copy; original upload "
                "is unchanged and no value is imputed."
            )
        elif column in approved:
            required, obtained = True, True
            basis = f"Approved mapping '{column}' -> '{approved[column]}'."
        else:
            required, obtained = False, None
            basis = (
                "No explicit user approval was required; applied under the default "
                "preservation policy or an automatically detected mapping."
            )
        entry["executionStatus"] = "completed"
        entry["approvalRequired"] = required
        entry["approvalObtained"] = obtained
        entry["approvalBasis"] = basis
    return history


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
    raw_path: Path,
    file_format: FileFormat,
    approved_mapping: dict[str, str | None],
    storage: StorageService,
    dataset_id: str,
    version_id: str,
    source_checksum: str,
    options: EtlOptions | None = None,
    progress_callback: Callable[[str, int, str], None] | None = None,
    reporter: EtlProgressReporter | None = None,
) -> PipelineResult:
    def report(stage: str, progress: int, message: str) -> None:
        if progress_callback is not None:
            progress_callback(stage, progress, message)

    pipeline_started = time.perf_counter()
    options = options or EtlOptions()
    raw_profile = extract_dataset(
        raw_path,
        file_format,
        drop_empty_columns=options.drop_empty_columns,
        reporter=reporter,
    )
    extracted = raw_profile
    raw_extraction_profile = extracted.profile
    raw_rows = extracted.profile.row_count
    raw_columns = extracted.profile.column_count
    report(
        "extract",
        40,
        f"Extracted {raw_rows:,} rows and {raw_columns:,} columns; starting column profiling.",
    )
    raw_column_names = [str(column) for column in extracted.dataframe.columns]
    retained_columns = [str(column) for column in extracted.dataframe.columns]
    processed_frame = extracted.dataframe.copy()

    majority_report: dict[str, Any] | None = None
    missing_result: MissingValueResult | None = None
    if options.majority_cleanup and not options.missing_values.approval_required:
        processed_frame, missing_result = apply_majority_cleanup(
            extracted.dataframe,
            options.missing_values,
            progress_callback=report,
            reporter=reporter,
        )
        majority_report = missing_result.majority_cleanup
        retained_columns = [str(column) for column in processed_frame.columns]
        if not missing_result.valid_values_preserved:
            raise ValueError("Missing-value processing changed a valid source value")
        extracted.dataframe = processed_frame

    medical: Any = None
    excluded_columns: list[dict[str, Any]] = []
    if options.medical_only:
        medical = filter_medical_columns(processed_frame)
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
        column_selection = preservation_summary(processed_frame, options)
        effective_mapping = {
            str(source): str(target) if target is not None else None
            for source, target in approved_mapping.items()
            if str(source) in set(retained_columns)
        }

    if missing_result is None:
        missing_result = apply_missing_values(processed_frame, options.missing_values)
        if not missing_result.valid_values_preserved:
            raise ValueError("Missing-value processing changed a valid source value")
        processed_frame = missing_result.dataframe
        report("transform", 52, "Missing-value markers standardised; checking value preservation.")
    extracted.dataframe = processed_frame

    medical_profile = build_profile(
        processed_frame,
        extracted.profile.sheet_name,
        duplicate_columns=extracted.profile.duplicate_columns,
        source_filename=extracted.profile.source_filename,
        source_format=extracted.profile.source_format,
        sheets=extracted.profile.sheets,
        missing_fn=standardised_missing,
    )
    extracted.profile = medical_profile

    mapping_notes = (
        {
            decision.source: decision.reason
            for decision in medical.decisions
            if not decision.approved or not decision.common_target
        }
        if medical is not None
        else {}
    )
    if reporter is not None:
        reporter.start_stage(
            "validating_processed",
            message=(
                f"Normalising and validating {len(processed_frame):,} rows across "
                f"{len(processed_frame.columns)} columns."
            ),
            total=max(len(effective_mapping) * len(processed_frame), 1),
            indeterminate=not effective_mapping,
        )
    transformed = transform_dataset(
        processed_frame,
        effective_mapping,
        mapping_notes=mapping_notes,
        medical_filter=column_selection if options.medical_only else None,
        remove_duplicates=options.remove_duplicates,
        deduplicate_columns=options.deduplicate_columns,
        missing_fn=standardised_missing,
        reporter=reporter,
    )
    transformed.transformation_history.extend(_missing_value_history(missing_result))
    if reporter is not None:
        reporter.complete_stage(
            "validating_processed",
            message=(
                f"Normalised and validated {len(transformed.dataframe):,} rows and "
                f"{len(transformed.dataframe.columns)} column(s); checking row and value preservation."
            ),
        )
    report("transform", 64, "Mappings applied; checking row and value preservation.")
    _add_approval_metadata(
        transformed.transformation_history, approved_mapping, options.missing_values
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
        "missingValueStrategy": "majority_cleanup" if majority_report else options.missing_values.strategy,
        "missingValueApproval": missing_result.approval,
        "rowsRemovedByMissingValues": len(missing_result.rows_removed),
        "columnsRemovedByMissingValues": [item["column"] for item in missing_result.columns_removed],
        "missingValueIndicatorsAdded": list(missing_result.indicator_columns),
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
                "stage": "majority_cleanup",
                "policy": majority_report["policy"],
                "originalRows": majority_report["originalRows"],
                "originalColumns": majority_report["originalColumns"],
                "finalRows": majority_report["finalRows"],
                "finalColumns": majority_report["finalColumns"],
                "rowsRemoved": majority_report["rowsRemoved"],
                "columnsRetained": majority_report["columnsRetained"],
                "columnsRemoved": [
                    item["column"] for item in majority_report["columnsRemoved"]
                ],
                "durationSeconds": majority_report["processingDurationSeconds"],
                "validationStatus": majority_report["validationStatus"],
                "explanations": majority_report["explanations"],
                "stages": majority_report["stages"],
            }
            if majority_report
            else {
                "stage": "preserve_columns",
                "policy": column_selection.get("policy"),
            }
        ),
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
            "originalEmptyCells": missing_result.before["originalEmptyCells"],
            "cellsStandardised": missing_result.standardisation["cellsStandardised"],
            "afterNormalisationMissing": missing_result.after_normalisation["totalMissingValues"],
            "imputedCells": sum(int(item.get("imputedCount", 0)) for item in missing_result.operations),
            "deletedMissing": sum(int(item.get("deletedMissing", 0)) for item in missing_result.operations),
            "remainingMissing": missing_result.after["totalMissingValues"],
            "rowsRemoved": len(missing_result.rows_removed),
            "columnsRemoved": [item["column"] for item in missing_result.columns_removed],
            "indicatorColumns": list(missing_result.indicator_columns),
            "approval": missing_result.approval,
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
        "transformation_history": transformed.transformation_history,
        "missing_counts": transformed.column_missing_counts,
        "missing_counts_by_target": transformed.missing_counts,
        "missing_tokens": sorted(MISSING_TOKENS),
        "missing_values": missing_result.as_report(),
        "majority_cleanup": majority_report,
        "processing_duration_seconds": round(time.perf_counter() - pipeline_started, 4),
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
            "Original uploaded file retained unchanged. "
            + (
                "Automatic majority-based missing-value cleanup is applied: columns with more than 50% "
                "valid values are retained with rows containing missing/invalid values removed; columns "
                "with 50% or fewer valid values are removed without deleting rows for them; when no "
                "column exceeds 50% valid values, all columns are kept and rows with empty values "
                "are removed instead."
                if majority_report
                else "Recognised missing values are standardised and retained by default."
            )
            + " Medical-only selection, explicit imputation/deletion and duplicate-row removal remain opt-in."
        ),
        "privacy_policy": (
            "No patient identifiers or excluded raw values are written to reports or logs."
            if options.medical_only
            else "Source values are written only to the governed processed dataset; reports and logs exclude raw rows."
        ),
    }

    if reporter is not None:
        reporter.start_stage(
            "saving_artifact",
            message=f"Writing {len(output_frame):,} processed rows and {len(output_columns)} columns to storage.",
            total=max(raw_path.stat().st_size, 1),
            indeterminate=False,
        )
    processed_path, log_path = publish_processed_output(
        dataframe=output_frame,
        transformation_log=transformation_log,
        storage=storage,
        dataset_id=dataset_id,
        version_id=version_id,
    )
    if reporter is not None:
        reporter.complete_stage(
            "saving_artifact",
            completed=processed_path.stat().st_size,
            message=f"Saved processed artifact ({processed_path.stat().st_size:,} bytes).",
        )
    report("load", 72, "Processed output written; verifying persisted rows and values.")

    try:
        loaded = pd.read_csv(processed_path, dtype=str, keep_default_na=False)
    except (OSError, pd.errors.ParserError) as error:
        raise ValueError(f"Processed output could not be verified: {error}") from error
    remaining_duplicates = verify_no_exact_duplicates(loaded, output_columns)
    expected_remaining = 0 if options.remove_duplicates else transformed.duplicate_count
    duplicates_verified = remaining_duplicates == expected_remaining
    expected_frame = output_frame.map(_csv_cell)
    row_order_verified = (
        list(loaded.columns) == output_columns
        and len(loaded) == len(output_frame)
        and bool(
            (
                expected_frame.to_numpy(dtype=object)
                == loaded.to_numpy(dtype=object)
            ).all()
        )
    )
    persisted_missing = analyse_missing_values(loaded, options.missing_values)
    expected_missing = missing_result.after
    if majority_report is not None:
        output_column_set = set(output_columns)
        expected_missing = {
            **expected_missing,
            "totalColumns": len(output_columns),
            "columns": [
                item
                for item in expected_missing["columns"]
                if item["column"] in output_column_set
            ],
        }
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
        "originalChecksumSha256": source_checksum,
        "processedChecksumSha256": _sha256_file(processed_path),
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
    report("verify", 88, "Persisted output verified; compiling quality reports.")
    if reporter is not None:
        reporter.start_stage(
            "generating_report",
            message="Verifying persisted output and compiling ETL quality report.",
            indeterminate=True,
        )

    data_quality = assess_quality(
        frame=output_frame,
        raw_profile=raw_extraction_profile,
        effective_mapping=effective_mapping,
        transformed=transformed,
        options=options,
    )
    raw_missing = data_quality["missingBeforeByColumn"]
    processed_missing = data_quality["missingAfterByColumn"]
    approved_indicators = set(missing_result.indicator_columns) if missing_result.approval["obtained"] else set()
    added_columns = set(output_columns) - set(raw_column_names)
    removed_columns = set(raw_column_names) - set(output_columns)
    unexpected_column_change = bool(removed_columns or (added_columns - approved_indicators))
    unexpected_drops = (
        not majority_report
        and not options.medical_only
        and not options.remove_duplicates
        and options.missing_values.strategy in {"preserve", "impute"}
        and (len(output_frame) != raw_rows or unexpected_column_change)
    )
    preservation["unexpectedDropDetected"] = unexpected_drops

    etl_quality_report = {
        "timestamp": timestamp,
        "datasetId": dataset_id,
        "versionId": version_id,
        "originalRowCount": raw_rows,
        "processedRowCount": len(output_frame),
        "originalColumnCount": raw_columns,
        "processedColumnCount": len(output_frame.columns),
        "missingValuesBefore": raw_missing,
        "missingValuesAfter": processed_missing,
        "duplicateRecordsDetected": transformed.duplicate_count,
        "recordsRemoved": preservation["rowsDropped"],
        "columnsRemoved": preservation["columnsDropped"],
        "transformationHistoryCount": len(transformed.transformation_history),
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
        "missingByColumn": {
            column: int(values["missing"]) for column, values in processed_missing.items()
        },
        "missingBeforeByColumn": raw_missing,
        "missingAfterByColumn": processed_missing,
        "missingValueStrategy": "majority_cleanup" if majority_report else options.missing_values.strategy,
        "missingValueStrategyLabel": missing_result.before["strategyLabel"],
        "missingValues": missing_result.as_report(),
        "majorityCleanup": majority_report,
        "processingDurationSeconds": transformation_log["processing_duration_seconds"],
        "validationStatus": "passed" if verification["passed"] else "failed",
        "missingValueApproval": missing_result.approval,
        "missingValueIndicators": list(missing_result.indicator_columns),
        "missingValueDeletedMissing": sum(
            int(item.get("deletedMissing", 0)) for item in missing_result.operations
        ),
        "missingValueAnalysis": missing_result.before,
        "missingValueAnalysisAfterNormalisation": missing_result.after_normalisation,
        "missingValueAnalysisAfterPersisted": persisted_missing,
        "missingMarkersStandardised": int(
            missing_result.standardisation.get("cellsStandardised", 0)
        ),
        "missingMarkerRepresentations": dict(
            missing_result.standardisation.get("representations") or {}
        ),
        "originalExactDuplicateRows": data_quality["uniqueness"].get(
            "originalExactDuplicateRows", 0
        ),
        "schemaComparison": data_quality.get("schemaComparison") or {},
        "repeatedIdentifiers": data_quality.get("repeatedIdentifiers") or {},
        "errorsByColumn": transformed.error_counts,
        "warningsByColumn": transformed.warning_counts,
        "deduplication": transformed.deduplication_report,
        "validation": transformed.validation_summary,
        "normalizations": transformed.normalization_summary,
        "derivedChecks": data_quality["consistency"]["checks"],
        "profileIssues": raw_profile.profile.issues,
        "ambiguousDateColumns": raw_profile.profile.ambiguous_date_columns,
        "unitConversions": transformation_log["unit_conversions"],
        "options": options.as_dict(),
        "preservation": preservation,
        "dataQuality": data_quality,
        "unexpectedDropDetected": unexpected_drops,
        "lineage": lineage,
        "source": transformation_log["source_metadata"],
        "originalChecksumSha256": source_checksum,
        "processedChecksumSha256": verification["processedChecksumSha256"],
        "loadVerification": verification,
        "transformationHistory": transformed.transformation_history,
        "processingSteps": [
            "extract",
            *(
                [
                    "analysing_missing_values",
                    "calculating_percentages",
                    "removing_columns",
                    "removing_invalid_rows",
                    "validating_output",
                ]
                if majority_report
                else ["preserve_columns"]
            ),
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

    publish_transformation_log(
        transformation_log=transformation_log,
        storage=storage,
        dataset_id=dataset_id,
        version_id=version_id,
    )
    if reporter is not None:
        reporter.complete_stage(
            "generating_report",
            message="ETL transformation log and quality report generated.",
        )

    return PipelineResult(
        extracted=extracted,
        transformed=transformed,
        processed_path=processed_path,
        log_path=log_path,
        transformation_log=transformation_log,
        raw_profile=raw_extraction_profile,
        medical_profile=medical_profile,
        missing_result=missing_result,
    )
