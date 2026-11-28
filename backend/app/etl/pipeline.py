from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from app.etl.duplicate_service import verify_no_exact_duplicates
from app.etl.extract import ExtractionProfile, ExtractResult, build_profile, extract_dataset
from app.etl.load import publish_processed_output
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
) -> PipelineResult:
    raw_profile = extract_dataset(raw_path, file_format)
    extracted = raw_profile
    raw_rows = extracted.profile.row_count
    raw_columns = extracted.profile.column_count
    raw_column_names = [str(column) for column in extracted.dataframe.columns]
    medical = filter_medical_columns(extracted.dataframe)
    if len(medical.output_columns) == 0:
        raise ValueError("No medical columns were detected after automatic privacy filtering")
    extracted.dataframe = medical.frame
    medical_profile = build_profile(
        medical.frame,
        extracted.profile.sheet_name,
        duplicate_columns=extracted.profile.duplicate_columns,
        source_filename=extracted.profile.source_filename,
        source_format=extracted.profile.source_format,
        sheets=extracted.profile.sheets,
    )
    extracted.profile = medical_profile
    effective_mapping = _effective_mapping(
        approved_mapping,
        medical.mapping,
        [str(column) for column in medical.frame.columns],
    )
    transformed = transform_dataset(
        medical.frame,
        effective_mapping,
        mapping_notes={
            decision.source: decision.reason
            for decision in medical.decisions
            if not decision.approved or not decision.common_target
        },
        medical_filter=medical.summary,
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
    excluded_columns = [
        {
            "sourceColumn": decision.source,
            "reason": decision.reason,
            "classification": decision.category,
        }
        for decision in medical.decisions
        if not decision.approved
    ]
    timestamp = datetime.now(UTC).isoformat()
    lineage = [
        {
            "stage": "extract",
            "source": extracted.profile.source_filename or str(raw_path),
            "format": extracted.profile.source_format,
            "sheets": [sheet.name for sheet in raw_profile.profile.sheets],
            "rows": raw_rows,
            "columns": raw_columns,
        },
        {
            "stage": "medical_filter",
            "rows": len(medical.frame),
            "columns": len(medical.frame.columns),
            "excludedColumns": excluded_columns,
        },
        {
            "stage": "normalise_and_validate",
            "mappings": effective_mapping,
            "normalisations": transformed.normalization_summary,
        },
        {
            "stage": "exact_deduplicate",
            "rowsBefore": transformed.deduplication_report["rowsBeforeDedup"],
            "rowsAfter": transformed.deduplication_report["rowsAfterDedup"],
        },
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
        "approved_mapping": effective_mapping,
        "medical_filter": medical.summary,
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
            "Original uploaded file retained unchanged; approved medical values preserved without excluded columns; "
            "exact duplicate rows removed from the processed output only."
        ),
        "privacy_policy": "No patient identifiers or excluded raw values are written to reports or logs.",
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
    verification = {
        "performedAt": datetime.now(UTC).isoformat(),
        "columnsVerified": list(loaded.columns),
        "rowsVerified": len(loaded),
        "columnCountMatches": list(loaded.columns) == output_columns,
        "rowCountMatches": len(loaded) == len(output_frame),
        "rowOrderAndValuesMatch": row_order_verified,
        "remainingExactDuplicates": remaining_duplicates,
        "passed": (
            list(loaded.columns) == output_columns
            and len(loaded) == len(output_frame)
            and row_order_verified
            and remaining_duplicates == 0
        ),
    }
    transformation_log["load_verification"] = verification

    etl_quality_report = {
        "timestamp": timestamp,
        "datasetId": dataset_id,
        "versionId": version_id,
        "rowsBefore": raw_rows,
        "rowsAfter": len(output_frame),
        "rowsRemovedByDeduplication": transformed.duplicates_removed,
        "columnsBefore": raw_columns,
        "columnsAfter": len(output_frame.columns),
        "duplicateCount": transformed.duplicate_count,
        "duplicatesRemoved": transformed.duplicates_removed,
        "medicalColumnsRetained": output_columns,
        "columnsComparedForDuplicates": transformed.deduplication_report["columnsCompared"],
        "excludedColumns": excluded_columns,
        "missingByColumn": transformed.column_missing_counts,
        "errorsByColumn": transformed.error_counts,
        "warningsByColumn": transformed.warning_counts,
        "deduplication": transformed.deduplication_report,
        "validation": transformed.validation_summary,
        "normalizations": transformed.normalization_summary,
        "derivedChecks": transformed.derived_checks,
        "profileIssues": raw_profile.profile.issues,
        "ambiguousDateColumns": raw_profile.profile.ambiguous_date_columns,
        "unitConversions": transformation_log["unit_conversions"],
        "lineage": lineage,
        "source": transformation_log["source_metadata"],
        "loadVerification": verification,
        "processingSteps": [
            "extract",
            "medical_column_filter",
            "safe_type_normalisation",
            "validation_flagging",
            "exact_duplicate_detection",
            "exact_duplicate_removal",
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
    )
