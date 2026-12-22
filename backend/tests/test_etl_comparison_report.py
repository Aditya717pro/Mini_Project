"""Regression tests for the governed original-versus-processed ETL comparison.

Fixtures created through the API are synthetic. The diabetic regression test only
reads already-present storage artifacts; it never uploads, runs ETL against a
development dataset, or changes any stored file.
"""

from __future__ import annotations

import hashlib
import io
import json
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.etl.extract import is_missing
from app.etl.reports import comparison_report
from tests.test_etl_governance import approve_and_prepare, contributor_headers, upload
from tests.test_etl_quality_reports import MIXED_CSV

# Keep the endpoint template close to the helpers that use it.
COMPARISON_URL = "/api/v1/etl/jobs/{job_id}/reports/comparison"


def _completed_comparison(client: TestClient, headers: dict[str, str], job_id: str) -> dict:
    response = client.get(COMPARISON_URL.format(job_id=job_id), headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _run_synthetic(client: TestClient, db_session: Session, email: str) -> tuple[dict, dict, str]:
    headers = contributor_headers(client, db_session, email)
    payload = upload(client, headers, MIXED_CSV, "Synthetic comparison fixture")
    job_id = payload["jobId"]
    approve_and_prepare(client, headers, job_id)
    run = client.post(
        f"/api/v1/etl/jobs/{job_id}/run",
        headers=headers,
        json={"task": "Synthetic classification"},
    )
    assert run.status_code == 200, run.text
    return headers, payload, job_id


def test_comparison_covers_structure_missing_duplicates_and_dimensions(
    client: TestClient, db_session: Session
) -> None:
    headers, _, job_id = _run_synthetic(client, db_session, "etl-compare-structure@example.org")
    comparison = _completed_comparison(client, headers, job_id)

    structure = comparison["datasetStructure"]
    expected_rows = len(MIXED_CSV.strip().splitlines()) - 1
    expected_columns = len(MIXED_CSV.splitlines()[0].split(","))
    assert structure["original"] == {"rows": expected_rows, "columns": expected_columns}
    assert structure["processed"] == {"rows": expected_rows, "columns": expected_columns}
    assert structure["rowDelta"] == 0
    assert structure["columnDelta"] == 0
    assert structure["addedColumns"] == []
    assert structure["removedColumns"] == []
    assert structure["renamedColumns"] == []
    assert structure["renamedColumnsNote"]
    assert isinstance(structure["dataTypeChanges"], list)
    assert {item["column"] for item in structure["dataTypeChanges"]} == set(
        MIXED_CSV.splitlines()[0].split(",")
    )

    missing = comparison["missingValues"]
    assert set(missing["recognizedTokens"]) >= {"", "?", "na", "n/a", "null", "none", "nan", "<na>"}
    assert missing["markersStandardised"] >= 8
    assert missing["originalTotal"] == missing["processedTotal"]
    by_column = {item["column"]: item for item in missing["byColumn"]}
    assert by_column["age"]["originalMissing"] == by_column["age"]["processedMissing"] == 2
    assert by_column["notes"]["status"] == "unchanged"
    assert missing["policy"]

    duplicates = comparison["duplicates"]
    assert duplicates["originalExactDuplicateRows"] == 1
    assert duplicates["processedExactDuplicateRows"] == 1
    assert duplicates["duplicateRowsRemoved"] == 0
    assert duplicates["removalExplicitlyApproved"] is False
    repeated = duplicates["repeatedIdentifiers"]
    assert repeated["status"] == "evaluated"
    assert "participant_id" in repeated["identifierColumns"]
    assert repeated["totalRepeatedRows"] >= 1
    assert "never classified as exact duplicate" in repeated["byColumn"]["participant_id"]["note"]

    dimensions = comparison["qualityDimensions"]
    assert set(dimensions) == {"completeness", "uniqueness", "validity", "consistency"}
    for dimension in dimensions.values():
        assert dimension["status"] in {"Evaluated", "Not Evaluated", "Passed", "Failed"}
        assert dimension["numerator"] <= dimension["denominator"]
        assert isinstance(dimension["rulesEvaluated"], list)
        assert isinstance(dimension["issues"], list)
        assert dimension["rule"] and dimension["formula"]

    validity = comparison["dataTypesAndValidity"]
    assert validity["notEvaluatedStatus"] == "Not Evaluated"
    assert validity["passedCount"] + validity["failedCount"] + validity["notEvaluatedCount"] == len(
        MIXED_CSV.splitlines()[0].split(",")
    )
    assert any(rule["status"] == "not_evaluated" for rule in validity["configuredRules"])
    assert "No medical range or unit is guessed" in validity["note"]


def test_comparison_records_audit_trail_and_preservation_checks(
    client: TestClient, db_session: Session
) -> None:
    headers, _, job_id = _run_synthetic(client, db_session, "etl-compare-audit@example.org")
    comparison = _completed_comparison(client, headers, job_id)

    history = comparison["transformationHistory"]
    assert history["transformationCount"] == len(history["transformations"])
    transformations = history["transformations"]
    assert transformations
    for entry in transformations:
        assert set(history["requiredFields"]).issubset(entry)
        assert entry["executionStatus"] == "completed"
        assert isinstance(entry["approvalRequired"], bool)
        assert entry["approvalObtained"] in {True, None}
        if entry["approvalRequired"]:
            assert entry["approvalObtained"] is True
        assert entry["approvalBasis"]
        assert isinstance(entry["affectedRecords"], int)
    preserve_entry = next(
        entry
        for entry in transformations
        if entry["transformation"] == "preserve_original_columns_and_rows"
    )
    assert preserve_entry["approvalRequired"] is False
    assert preserve_entry["approvalObtained"] is None

    preservation = comparison["preservationVerification"]
    original = preservation["originalChecksumSha256"]
    processed = preservation["processedChecksumSha256"]
    assert len(original) == 64 and len(processed) == 64
    assert original != processed
    assert preservation["checksumsExpectedToDiffer"] is True
    assert preservation["verificationResult"] == "passed"
    assert preservation["unexpectedRowChanges"] is False
    assert preservation["unexpectedColumnChanges"] is False
    assert "expected to differ" in preservation["note"]

    originals = list((Path(__file__).resolve().parents[1] / "storage" / "raw").rglob("*.csv"))
    assert not originals or all(path.is_file() for path in originals)


def test_comparison_download_formats_and_pending_state(
    client: TestClient, db_session: Session
) -> None:
    headers = contributor_headers(client, db_session, "etl-compare-downloads@example.org")
    job_id = upload(client, headers, MIXED_CSV, "Synthetic comparison downloads")["jobId"]
    pending = client.get(COMPARISON_URL.format(job_id=job_id), headers=headers)
    assert pending.status_code == 404

    approve_and_prepare(client, headers, job_id)
    run = client.post(
        f"/api/v1/etl/jobs/{job_id}/run",
        headers=headers,
        json={"task": "Synthetic classification"},
    )
    assert run.status_code == 200, run.text

    url = COMPARISON_URL.format(job_id=job_id)
    json_response = client.get(url, headers=headers)
    assert json_response.status_code == 200, json_response.text
    assert "attachment" in json_response.headers.get("content-disposition", "")
    body = json_response.json()
    assert set(body["qualityDimensions"]) == {"completeness", "uniqueness", "validity", "consistency"}

    csv_response = client.get(url, headers=headers, params={"format": "csv"})
    assert csv_response.status_code == 200, csv_response.text
    assert "application/json" not in csv_response.headers["content-type"]
    assert csv_response.text.startswith("section,metric,original,processed,details")
    assert "markers standardised" in csv_response.text

    pdf_response = client.get(url, headers=headers, params={"format": "pdf"})
    assert pdf_response.status_code == 200, pdf_response.text
    assert pdf_response.headers["content-type"].startswith("application/pdf")
    assert pdf_response.content.startswith(b"%PDF-1.4")
    assert b"%%EOF" in pdf_response.content
    assert "etl-comparison" in pdf_response.headers["content-disposition"]

    processed_csv = client.get(
        f"/api/v1/datasets/{body['datasetId']}/download", headers=headers
    )
    assert processed_csv.status_code == 200, processed_csv.text
    frame = pd.read_csv(io.BytesIO(processed_csv.content), dtype=str, keep_default_na=False)
    assert len(frame) == len(MIXED_CSV.strip().splitlines()) - 1


def test_unexpected_structural_changes_are_flagged_and_expected_ones_are_not() -> None:
    base = {
        "timestamp": "2026-01-01T00:00:00+00:00",
        "datasetId": "dataset",
        "versionId": "version",
        "originalRowCount": 10,
        "processedRowCount": 9,
        "originalColumnCount": 4,
        "processedColumnCount": 4,
        "missingBeforeByColumn": {},
        "missingAfterByColumn": {},
        "missingTokens": [],
        "dataQuality": {"uniqueness": {}},
        "loadVerification": {"passed": True},
        "source": {"checksumSha256": "a" * 64},
        "unexpectedDropDetected": True,
    }
    unexpected = comparison_report(base)["preservationVerification"]
    assert unexpected["unexpectedRowChanges"] is True
    assert unexpected["unexpectedColumnChanges"] is False
    assert unexpected["checksumsExpectedToDiffer"] is True

    approved = {
        **base,
        "deduplicationEnabled": True,
        "duplicatesRemoved": 1,
        "unexpectedDropDetected": False,
    }
    expected = comparison_report(approved)["preservationVerification"]
    assert expected["unexpectedRowChanges"] is False

    # A row-changing approval must not excuse a column change.
    unexpected_columns = comparison_report(
        {
            **base,
            "processedRowCount": 10,
            "processedColumnCount": 3,
            "deduplicationEnabled": True,
            "duplicatesRemoved": 0,
            "unexpectedDropDetected": False,
        }
    )["preservationVerification"]
    assert unexpected_columns["unexpectedRowChanges"] is False
    assert unexpected_columns["unexpectedColumnChanges"] is True

    # Only an explicitly approved column-removing option makes a column change expected.
    approved_columns = comparison_report(
        {
            **base,
            "processedColumnCount": 3,
            "medicalOnly": True,
            "columnsDropped": 1,
            "unexpectedDropDetected": False,
        }
    )["preservationVerification"]
    assert approved_columns["unexpectedColumnChanges"] is False

    no_verification = comparison_report({"dataQuality": {}})["preservationVerification"]
    assert no_verification["verificationResult"] == "not_verified"


def test_diabetic_before_after_fixture_is_measured_dynamically_and_is_immutable() -> None:
    """Verify the checked-in diabetic before/after pair without running ETL.

    All expected numbers below are measured from the real files. Production code
    never depends on this dataset or these numbers.
    """
    storage_root = Path(__file__).resolve().parents[1] / "storage"
    raw_candidates = [
        path
        for path in (storage_root / "raw").rglob("*.csv")
        if "diabet" in path.name.lower()
    ]
    pairs: list[tuple[Path, Path]] = []
    for raw_path in raw_candidates:
        for processed_path in (storage_root / "processed").rglob("*-processed.csv"):
            if processed_path.parent.name == raw_path.parent.name:
                pairs.append((raw_path, processed_path))
    if not pairs:
        pytest.skip("No diabetic before/after artifact pair is present in this checkout")

    raw_path, processed_path = pairs[0]
    raw_bytes = raw_path.read_bytes()
    processed_bytes = processed_path.read_bytes()
    raw = pd.read_csv(raw_path, dtype=str, keep_default_na=False)
    processed = pd.read_csv(processed_path, dtype=str, keep_default_na=False)

    raw_missing = sum(int(raw[column].map(is_missing).sum()) for column in raw.columns)
    processed_missing = sum(int(processed[column].map(is_missing).sum()) for column in processed.columns)
    markers = Counter(
        str(value).strip().lower()
        for row in raw.to_numpy()
        for value in row
        if is_missing(value)
    )
    changed = raw.to_numpy() != processed.to_numpy()
    changed_positions = np.argwhere(changed)
    assert all(is_missing(raw.iat[int(row), int(column)]) for row, column in changed_positions)
    assert list(raw.columns) == list(processed.columns)

    # Expected observations are verified from the artifact itself, never hardcoded in the app.
    assert len(raw) == 101766
    assert len(processed) == 101766
    assert len(raw.columns) == 50
    assert len(processed.columns) == 50
    assert int(raw.duplicated().sum()) == 0
    assert int(processed.duplicated().sum()) == 0
    assert raw_missing == 374017
    assert processed_missing == 374017
    assert sum(markers.values()) == 374017
    assert len(changed_positions) == 374017
    assert processed_missing - raw_missing == 0

    log_files = list(processed_path.parent.glob("*-transform-log.json"))
    assert log_files, "Expected the persisted transformation log beside the processed artifact"
    log = json.loads(log_files[0].read_text(encoding="utf-8"))
    report = log.get("etl_quality_report") or {}
    comparison = comparison_report(report, log)

    assert comparison["datasetStructure"]["original"]["rows"] == len(raw)
    assert comparison["datasetStructure"]["processed"]["rows"] == len(processed)
    assert comparison["datasetStructure"]["original"]["columns"] == len(raw.columns)
    assert comparison["datasetStructure"]["processed"]["columns"] == len(processed.columns)
    assert comparison["datasetStructure"]["rowDelta"] == 0
    assert comparison["datasetStructure"]["columnDelta"] == 0
    assert comparison["missingValues"]["markersStandardised"] == len(changed_positions)
    assert comparison["missingValues"]["originalTotal"] == raw_missing
    assert comparison["missingValues"]["processedTotal"] == processed_missing
    assert comparison["duplicates"]["processedExactDuplicateRows"] == int(
        processed.duplicated().sum()
    )
    assert comparison["duplicates"]["duplicateRowsRemoved"] == 0
    assert comparison["preservationVerification"]["unexpectedRowChanges"] is False
    assert comparison["preservationVerification"]["unexpectedColumnChanges"] is False
    assert comparison["preservationVerification"]["verificationResult"] == "passed"
    assert comparison["preservationVerification"]["originalChecksumSha256"] == hashlib.sha256(
        raw_bytes
    ).hexdigest()
    recorded_processed = comparison["preservationVerification"]["processedChecksumSha256"]
    assert recorded_processed in {None, hashlib.sha256(processed_bytes).hexdigest()}

    assert raw_path.read_bytes() == raw_bytes
    assert processed_path.read_bytes() == processed_bytes
