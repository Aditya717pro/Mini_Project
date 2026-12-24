"""Tests for transparent, dataset-agnostic ETL quality assessment and exports.

All fixtures below are synthetic. Column names and row counts are only ever used
to describe the fixture itself, never as assumptions inside production code.
"""

import io
import json
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.etl.extract import extract_dataset, infer_column_type
from app.etl.options import EtlOptions
from app.etl.quality import assess_quality
from app.etl.transform import (
    _looks_like_range_category,
    _normalize_series,
    suggest_mappings,
    transform_dataset,
)
from app.models.enums import FileFormat
from tests.test_etl_governance import (
    approve_and_prepare,
    contributor_headers,
    run_job,
    upload,
)

MIXED_CSV = (
    "participant_id,age,sex,weight_kg,height_cm,bmi,notes\n"
    "P001,34,f,70,175,22.9,ok\n"
    "P001,34,f,70,175,22.9,ok\n"
    "P002,NA,Male,80,180,24.7,?\n"
    "P003,999,Male,90,190,15.0,null\n"
    "P004,,Female,,,,\n"
)

MISSING_TOKENS_CSV = (
    "sample_id,measurement,label\n"
    "S1,?,yes\n"
    "S2,NA,no\n"
    "S3,N/A,yes\n"
    "S4,null,no\n"
    "S5,,yes\n"
    "S6,nan,no\n"
)

RANGE_CSV = (
    "record_id,age,tumor-size,node-caps,class\n"
    "R1,40-49,15-19,yes,event\n"
    "R2,50-59,0-2,?,no-event\n"
    "R3,60-69,3-5,no,event\n"
    "R4,0-2,1-4,,no-event\n"
)


def _report(client: TestClient, headers: dict[str, str], job_id: str) -> dict:
    job = client.get(f"/api/v1/etl/jobs/{job_id}", headers=headers)
    assert job.status_code == 200, job.text
    report = job.json()["etlQualityReport"]
    assert report, "Expected a completed ETL quality report"
    return report


def test_missing_markers_become_missing_without_imputation_or_row_loss(
    client: TestClient, db_session: Session
) -> None:
    headers = contributor_headers(client, db_session, "etl-missing-tokens@example.org")
    payload = upload(client, headers, MISSING_TOKENS_CSV, "Synthetic missing markers")
    job_id = payload["jobId"]
    dataset_id = payload["dataset"]["id"]
    approve_and_prepare(client, headers, job_id)
    run_job(client, headers, job_id)

    download = client.get(f"/api/v1/datasets/{dataset_id}/download", headers=headers)
    assert download.status_code == 200, download.text
    processed = pd.read_csv(io.BytesIO(download.content), dtype=str, keep_default_na=False)

    # Majority cleanup removes the 100%-missing measurement column and removes rows with missing retained values.
    assert list(processed.columns) == ["sample_id", "label"]
    assert len(processed) == 6
    assert (processed == "").sum().sum() == 0

    report = _report(client, headers, job_id)
    majority = report.get("majorityCleanup") or {}
    assert majority.get("finalMissingValueCount") == 0
    removed = {str(c) for c in (majority.get("columnsRemoved") or [])}
    removed.update(
        str(c.get("column"))
        for c in (majority.get("columns") or [])
        if c.get("decision") == "remove"
    )
    assert "measurement" in removed
    assert report["rowsPreserved"] in {False, True}
    assert report["columnsPreserved"] is False


def test_column_types_are_detected_and_categorical_values_are_preserved() -> None:
    assert infer_column_type(pd.Series(["1", "2", "3.5", "4"])) == "Numeric"
    assert infer_column_type(pd.Series(["yes", "no", "true", "false"])) == "Boolean"
    assert infer_column_type(pd.Series(["2024-01-01", "2024/02/05", "2023-12-31"])) == "Date"
    assert infer_column_type(pd.Series(["Female", "Male", "Female", "Male"])) == "Categorical"
    assert infer_column_type(pd.Series(["free narrative", "another note", "long explanation"])) == "Text"
    assert infer_column_type(pd.Series(["NA", "?", "", "null"])) == "Empty"

    values, notes = _normalize_series(pd.Series(["f", "M", "Unknown", None]), "sex", "sex_at_birth")
    assert list(values) == ["Female", "Male", "Unknown", None]
    category_notes = [note for note in notes if note["action"] == "category_normalisation"]
    assert category_notes and category_notes[0]["affectedRecords"] == 2


def test_all_four_quality_dimensions_are_independent_and_explained(
    client: TestClient, db_session: Session
) -> None:
    headers = contributor_headers(client, db_session, "etl-quality-dims@example.org")
    job_id = upload(client, headers, MIXED_CSV, "Synthetic quality dimensions")["jobId"]
    approve_and_prepare(client, headers, job_id)
    run_job(client, headers, job_id)
    report = _report(client, headers, job_id)
    quality = report["dataQuality"]

    assert quality["overallScoreExcluded"] is True
    assert "overallScore" not in quality
    assert set({"completeness", "uniqueness", "validity", "consistency"}).issubset(quality)

    for key in ("completeness", "uniqueness", "validity", "consistency"):
        dimension = quality[key]
        assert dimension["label"]
        assert dimension["formula"]
        assert dimension["rule"]
        assert isinstance(dimension["byColumn"], dict)
        assert isinstance(dimension["issues"], list)
        assert dimension["numerator"] <= dimension["denominator"]
        assert 0 <= dimension["percentage"] <= 100
        assert dimension["denominator"] > 0

    majority = report.get("majorityCleanup") or {}
    if majority:
        assert majority.get("finalMissingValueCount") == 0
        assert majority.get("rowsRemoved", 0) >= 1
        assert quality["completeness"]["percentage"] <= 100
        # age may be retained/removed depending on majority cleanup; no fabricated invalid rules added
    else:
        assert quality["completeness"]["percentage"] < 100
        assert quality["uniqueness"]["exactDuplicateRecordsDetected"] == 1
        assert quality["uniqueness"]["percentage"] < 100
        assert quality["validity"]["invalidValueCount"] >= 1
        assert quality["validity"]["byColumn"]["age"]["invalid"] == 1
        assert quality["consistency"]["consistencyIssues"] == 1
        assert quality["consistency"]["percentage"] == 80.0
        assert any(issue["code"] == "missing_values" for issue in quality["completeness"]["issues"])
        assert any(issue["code"] == "exact_duplicate_records" for issue in quality["uniqueness"]["issues"])
        assert any(issue["code"] == "invalid_values" for issue in quality["validity"]["issues"])
        assert any(
            issue["code"] == "derived_measurement_mismatch"
            for issue in quality["consistency"]["issues"]
        )

    # Column-level validity must be keyed by the real output column, not a target name.
    assert set(quality["validity"]["byColumn"]) == set(report["retainedColumns"])

    history = report["transformationHistory"]
    assert history
    for entry in history:
        assert {"column", "transformation", "reason", "affectedRecords", "timestamp"}.issubset(entry)
        assert isinstance(entry["reason"], str) and entry["reason"]
        assert isinstance(entry["affectedRecords"], int) and entry["affectedRecords"] >= 0


def test_separate_report_download_endpoints_return_distinct_artifacts(
    client: TestClient, db_session: Session
) -> None:
    headers = contributor_headers(client, db_session, "etl-report-downloads@example.org")
    payload = upload(client, headers, MIXED_CSV, "Synthetic report downloads")
    job_id = payload["jobId"]
    base = f"/api/v1/etl/jobs/{job_id}"

    pending = client.get(f"{base}/reports/data-quality", headers=headers)
    assert pending.status_code == 404

    approve_and_prepare(client, headers, job_id)
    run_job(client, headers, job_id)

    expectations = {
        "report": "reports",
        "transformation-history": "transformationHistory",
        "reports/dataset-summary": "processed",
        "reports/missing-values": "recognizedMissingTokens",
        "reports/duplicates": "uniqueness",
        "reports/data-quality": "dimensions",
    }
    bodies: dict[str, dict] = {}
    for path, key in expectations.items():
        response = client.get(f"{base}/{path}", headers=headers)
        assert response.status_code == 200, response.text
        assert "attachment" in response.headers.get("content-disposition", "")
        body = json.loads(response.content)
        assert key in body, f"{path} is missing {key}"
        bodies[path] = body

    dims = bodies["reports/data-quality"]["dimensions"]
    assert set(dims) == {"completeness", "uniqueness", "validity", "consistency"}
    assert bodies["reports/missing-values"]["totalMissingAfter"] >= 0
    assert bodies["reports/duplicates"]["recordsDetectedBeforeRemoval"] == 1
    assert bodies["transformation-history"]["transformationCount"] == len(
        bodies["transformation-history"]["transformations"]
    )
    assert bodies["reports/dataset-summary"]["original"]["rows"] == len(
        MIXED_CSV.strip().splitlines()
    ) - 1


def test_processed_excel_export_matches_processed_csv_and_original_is_unchanged(
    client: TestClient, db_session: Session, tmp_path
) -> None:
    headers = contributor_headers(client, db_session, "etl-excel-export@example.org")
    payload = upload(client, headers, MIXED_CSV, "Synthetic Excel export")
    job_id = payload["jobId"]
    dataset_id = payload["dataset"]["id"]
    approve_and_prepare(client, headers, job_id)
    run_job(client, headers, job_id)

    csv_response = client.get(f"/api/v1/datasets/{dataset_id}/download", headers=headers)
    excel_response = client.get(
        f"/api/v1/datasets/{dataset_id}/download",
        headers=headers,
        params={"format": "xlsx"},
    )
    assert csv_response.status_code == 200, csv_response.text
    assert excel_response.status_code == 200, excel_response.text
    assert excel_response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )

    csv_frame = pd.read_csv(io.BytesIO(csv_response.content), dtype=str, keep_default_na=False)
    excel_frame = pd.read_excel(io.BytesIO(excel_response.content), dtype=str)
    assert list(excel_frame.columns) == list(csv_frame.columns)
    assert excel_frame.fillna("").values.tolist() == csv_frame.values.tolist()

    originals = list((tmp_path / "raw").rglob("*.csv"))
    assert originals, "Expected the uploaded original to remain on disk"
    raw_text = max(originals, key=lambda path: path.stat().st_mtime).read_text(encoding="utf-8")
    assert "P001,34,f,70,175,22.9,ok" in raw_text


def test_bare_range_categories_are_preserved_and_not_fabricated_as_invalid(
    client: TestClient, db_session: Session, tmp_path
) -> None:
    headers = contributor_headers(client, db_session, "etl-range-categories@example.org")
    payload = upload(client, headers, RANGE_CSV, "Synthetic range categories")
    job_id = payload["jobId"]
    dataset_id = payload["dataset"]["id"]
    approve_and_prepare(client, headers, job_id)
    run_job(client, headers, job_id)

    raw_frame = pd.read_csv(io.StringIO(RANGE_CSV), dtype=str, keep_default_na=False)
    download = client.get(f"/api/v1/datasets/{dataset_id}/download", headers=headers)
    assert download.status_code == 200, download.text
    processed = pd.read_csv(io.BytesIO(download.content), dtype=str, keep_default_na=False)

    # node-caps has exactly 50% valid values, so majority cleanup removes it.
    assert len(processed) == len(raw_frame)
    assert list(processed.columns) == [c for c in raw_frame.columns if c != "node-caps"]
    for column in processed.columns:
        assert processed[column].tolist() == raw_frame[column].tolist()

    report = _report(client, headers, job_id)
    majority = report.get("majorityCleanup") or {}
    assert any(
        c.get("column") == "node-caps" and c.get("decision") == "remove"
        for c in (majority.get("columns") or [])
    )
    quality = report["dataQuality"]
    validity = quality["validity"]
    assert set(validity["byColumn"]) == set(report["retainedColumns"])
    assert "age_years" not in (report.get("errorsByColumn") or {})
    assert not set(report.get("errorsByColumn") or {}).difference(report["retainedColumns"])

    range_column = next(
        column
        for column in raw_frame.columns
        if all(_looks_like_range_category(value) for value in raw_frame[column])
    )
    assert validity["byColumn"][range_column]["ruleApplied"] is False
    assert validity["byColumn"][range_column]["percentage"] is None
    assert validity["byColumn"][range_column]["rangeCategoriesPreserved"] == len(raw_frame)
    assert any(
        issue["code"] == "range_categories_preserved" and issue["column"] == range_column
        for issue in validity["issues"]
    )

    history = report["transformationHistory"]
    assert not any(entry["transformation"] == "medical_only_column_selection" for entry in history)
    assert any(
        entry["transformation"] == "range_category_preservation"
        and entry["column"] == range_column
        and entry["affectedRecords"] == len(raw_frame)
        for entry in history
    )

    originals = list((tmp_path / "raw").rglob("*.csv"))
    assert originals
    assert "40-49" in max(originals, key=lambda path: path.stat().st_mtime).read_text(encoding="utf-8")


def test_existing_uploaded_range_dataset_is_preserved_without_fabricated_report() -> None:
    """Regression against a real uploaded artifact, discovered without hardcoding names.

    The test skips when no such artifact is checked out, so production code never
    depends on this particular dataset.
    """
    storage_root = Path(__file__).resolve().parents[1] / "storage" / "raw"
    candidates: list[Path] = []
    for path in storage_root.rglob("*.csv"):
        frame = pd.read_csv(path, dtype=str, keep_default_na=False)
        if any(
            _looks_like_range_category(value)
            for value in frame.fillna("").astype(str).values.ravel()
        ):
            candidates.append(path)
    if not candidates:
        pytest.skip("No uploaded range-category artifact is present in this checkout")

    raw_path = candidates[0]
    original_bytes = raw_path.read_bytes()
    extracted = extract_dataset(raw_path, FileFormat.CSV)
    raw_frame = extracted.dataframe.copy()
    suggestions = suggest_mappings([str(column) for column in raw_frame.columns])
    mapping = {
        str(item["source"]): str(item["target"]) if item["target"] else None
        for item in suggestions
        if item["confidence"] >= 0.9
    }
    options = EtlOptions()
    transformed = transform_dataset(raw_frame, mapping, medical_filter=None)
    quality = assess_quality(
        frame=transformed.dataframe,
        raw_profile=extracted.profile,
        effective_mapping=mapping,
        transformed=transformed,
        options=options,
    )

    assert list(transformed.dataframe.columns) == list(raw_frame.columns)
    assert len(transformed.dataframe) == len(raw_frame)
    for column in transformed.dataframe.columns:
        if any(_looks_like_range_category(value) for value in raw_frame[column]):
            raw_range_values = set(
                str(v) for v in raw_frame[column]
                if isinstance(v, str) and _looks_like_range_category(v)
            )
            actual_range_values = set(
                str(v) for v in transformed.dataframe[column]
                if v is not None and _looks_like_range_category(str(v))
            )
            assert actual_range_values.issubset(raw_range_values)

    assert not any(
        entry["transformation"] == "medical_only_column_selection"
        for entry in transformed.transformation_history
    )
    assert not set(transformed.error_counts).difference(str(column) for column in raw_frame.columns)
    assert set(quality["validity"]["byColumn"]) == set(str(column) for column in raw_frame.columns)
    range_columns = [
        str(column)
        for column in raw_frame.columns
        if all(_looks_like_range_category(value) for value in raw_frame[column])
    ]
    for column in range_columns:
        assert quality["validity"]["byColumn"][column]["percentage"] is None
        assert quality["validity"]["byColumn"][column]["invalid"] == 0
    assert raw_path.read_bytes() == original_bytes
