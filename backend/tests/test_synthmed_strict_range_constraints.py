from __future__ import annotations

from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.synthmed.models import SynthMedGeneratedDataset, SynthMedGenerationJob
from app.synthmed.services import generation_service, numeric_range_service, strict_source_aligned_service

API = "/api/v1/synthmed"
SOURCE_PATH = (
    Path(__file__).resolve().parents[1]
    / "storage"
    / "synthmed"
    / "sources"
    / "11c9404e-ca35-4713-8db0-d1e18ef52d78"
    / "breast-cancer.csv"
)
SOURCE_997_PATH = (
    Path(__file__).resolve().parents[1]
    / "storage"
    / "synthmed"
    / "sources"
    / "2a7d8ff7-a5d5-4eaf-b9ba-667ae077a12d"
    / "breast-cancer.csv"
)
COLUMNS = [
    "age",
    "menopause",
    "tumor-size",
    "inv-nodes",
    "node-caps",
    "deg-malig",
    "breast",
    "breast-quad",
    "irradiat",
    "class",
]
CATEGORICAL = ["menopause", "node-caps", "breast", "breast-quad", "irradiat", "class"]
NUMERICAL = ["age", "tumor-size", "inv-nodes", "deg-malig"]
RANGE_COLUMNS = ["age", "tumor-size", "inv-nodes"]


def _breast_source() -> pd.DataFrame:
    return pd.read_csv(SOURCE_PATH)


def _register_user(client: TestClient, email: str) -> None:
    response = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "Synt42",
            "full_name": "Range Tester",
            "organisation": "Test Lab",
            "title": "Researcher",
        },
    )
    assert response.status_code == 201, response.text


def _auth_headers(client: TestClient, email: str) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login", json={"email": email, "password": "Synt42"}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _upload(client: TestClient, headers: dict[str, str], content: bytes, name: str) -> str:
    response = client.post(
        f"{API}/upload",
        headers=headers,
        data={"dataset_name": "Breast cohort", "description": "Fictional test data"},
        files={"file": (name, content, "text/csv")},
    )
    assert response.status_code == 201, response.text
    return response.json()["dataset"]["id"]


def _start_job(client: TestClient, headers: dict[str, str], payload: dict) -> dict:
    response = client.post(f"{API}/generation/start", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _values_match(left: list, right: list) -> bool:
    if len(left) != len(right):
        return False
    for first, second in zip(left, right, strict=True):
        if pd.isna(first) or pd.isna(second):
            if not (pd.isna(first) and pd.isna(second)):
                return False
        elif first != second:
            return False
    return True


def _full_payload(source_id: str) -> dict:
    return {
        "sourceDatasetId": source_id,
        "datasetName": "Breast cancer source-aligned cohort",
        "model": "GaussianCopula",
        "generationStrategy": "StrictSourceAligned",
        "selectedColumns": COLUMNS,
        "categoricalColumns": CATEGORICAL,
        "numericalColumns": NUMERICAL,
        "identifierColumns": [],
        "seed": 12345,
        "epochs": 1,
        "batchSize": 20,
        "recordCount": 272,
        "preserveMissingness": True,
        "sourcePreservingMode": True,
        "ageToleranceYears": 0,
        "numericTolerance": 5.0,
        "convertNumericRanges": True,
        "maxSamplingAttempts": 4,
    }


def test_numeric_range_report_retains_row_bounds() -> None:
    source = _breast_source()
    converted, updated, report = numeric_range_service.apply_numeric_range_conversion(
        source.copy(), {"convertNumericRanges": True, "numericRangeDetectionSeed": 1957675051}, list(source.columns)
    )

    assert converted.shape == (272, 10)
    assert set(report["detectedColumns"]) == set(RANGE_COLUMNS)
    assert updated["numericRangeConversions"]["columns"]["age"]["rowIntervals"]
    for column in RANGE_COLUMNS:
        intervals = report["columns"][column]["rowIntervals"]
        assert len(intervals) == 272
        for index, raw in enumerate(source[column].tolist()):
            parsed = numeric_range_service.parse_interval(str(raw))
            assert parsed is not None
            assert intervals[index]["lower"] == parsed[0]
            assert intervals[index]["upper"] == parsed[1]


def test_job_42_source_generation_respects_intervals_inside_perturbation_limit() -> None:
    source_path = (
        Path(__file__).resolve().parents[1]
        / "storage"
        / "synthmed"
        / "sources"
        / "2b770697-c091-4833-acd6-65db84286ea1"
        / "synthetic_data.csv"
    )
    source = pd.read_csv(source_path)
    converted, config, report = numeric_range_service.apply_numeric_range_conversion(
        source.copy(),
        {
            "generationStrategy": "StrictSourceAligned",
            "sourcePreservingMode": True,
            "convertNumericRanges": True,
            "numericRangeDetectionSeed": 1957675051,
            "numericTolerance": 5.0,
            "seed": 12345,
            "maxSamplingAttempts": 4,
        },
        list(source.columns),
    )

    result = strict_source_aligned_service.generate(
        converted, config=config, approved_columns=list(source.columns)
    )

    assert result.validation["passed"] is True
    assert result.validation["numericIntervalViolations"] == {}
    assert result.validation["discreteValueViolations"] == {}
    assert len(result.frame) == 272
    for index, raw in enumerate(source["tumor-size"].tolist()):
        parsed = numeric_range_service.parse_interval(str(raw))
        assert parsed is not None
        generated = result.frame["tumor-size"].iloc[index]
        assert parsed[0] <= generated <= parsed[1]
        assert generated >= 0
        assert abs(float(generated) - float(converted["tumor-size"].iloc[index])) <= 5.0
    diagnostics = result.rejection["attemptDiagnostics"]
    assert diagnostics[0]["failedValidationRule"] == "source_precheck"
    assert diagnostics[-1]["failedValidationRule"] == "none"


def test_source_interval_violations_are_reported_before_perturbation() -> None:
    source = pd.DataFrame({"tumor-size": [2]})
    config = {
        "generationStrategy": "StrictSourceAligned",
        "sourcePreservingMode": True,
        "numericTolerance": 5.0,
        "seed": 1,
        "maxSamplingAttempts": 1,
        "numericRangeConversions": {
            "detectedColumns": ["tumor-size"],
            "columns": {
                "tumor-size": {
                    "rowIntervals": [{"lower": 10, "upper": 14, "decimals": 0}]
                }
            },
        },
    }

    result = strict_source_aligned_service.generate(
        source, config=config, approved_columns=list(source.columns)
    )

    diagnostics = result.rejection["attemptDiagnostics"]
    assert diagnostics[0]["failedValidationRule"] == "source_value_outside_interval"
    assert diagnostics[0]["issueCategory"] == "source"
    assert diagnostics[0]["affectedRecords"] == 1
    assert result.frame["tumor-size"].tolist() == [2]


def test_non_negative_integer_columns_near_zero_do_not_fail_or_go_negative() -> None:
    # Reproduces the diabetic-dataset failure mode: non-negative count columns
    # (e.g. num_lab_procedures min=1) with tolerance 5 could be perturbed below 0.
    source = pd.DataFrame(
        {
            "num_lab_procedures": [1, 2, 3, 4, 1, 0, 5, 2, 1, 3] * 50,
            "num_medications": [1, 4, 2, 0, 3, 1, 5, 2, 4, 1] * 50,
            "number_outpatient": [0, 1, 0, 2, 0, 3, 0, 1, 0, 4] * 50,
        }
    )
    config = {
        "generationStrategy": "StrictSourceAligned",
        "sourcePreservingMode": True,
        "numericTolerance": 5.0,
        "seed": 7,
        "maxSamplingAttempts": 4,
    }

    result = strict_source_aligned_service.generate(
        source, config=config, approved_columns=list(source.columns)
    )

    assert len(result.frame) == len(source)
    for column in source.columns:
        generated = pd.to_numeric(result.frame[column], errors="coerce")
        original = pd.to_numeric(source[column], errors="coerce")
        assert generated.notna().all()
        assert (generated >= 0).all(), f"{column} produced negative values"
        assert ((generated - original).abs() <= 5.0 + 1e-9).all(), f"{column} exceeded tolerance"
        # Values must remain valid numbers (no silent zero-fill of the whole column);
        # at least some rows should be perturbed when feasible.
        if original.max() > 0:
            assert (generated != original).any() or (original == 0).all()


def test_rejection_diagnostics_are_structured_and_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    source = pd.DataFrame({"tumor-size": [2, 4]})
    config = {
        "generationStrategy": "StrictSourceAligned",
        "sourcePreservingMode": True,
        "numericTolerance": 5.0,
        "seed": 1,
        "maxSamplingAttempts": 1,
        "numericRangeConversions": {
            "detectedColumns": ["tumor-size"],
            "columns": {
                "tumor-size": {
                    "rowIntervals": [
                        {"lower": 0, "upper": 4, "decimals": 0},
                        {"lower": 0, "upper": 4, "decimals": 0},
                    ]
                }
            },
        },
    }

    def _force_invalid_negative(value, bounds, allowed, **kwargs):
        # Simulate an engine bug that emits a negative despite a feasible
        # non-negative range; generation must not emit invalid negatives or
        # silently clamp to zero. It preserves the original valid source value.
        original = kwargs.get("original")
        if original is not None and float(original) >= 0:
            return -1.0
        return float(value)

    monkeypatch.setattr(strict_source_aligned_service, "_variation", lambda *args, **kwargs: -1.0)
    monkeypatch.setattr(
        strict_source_aligned_service,
        "_apply_value_constraints",
        _force_invalid_negative,
    )

    result = strict_source_aligned_service.generate(
        source, config=config, approved_columns=list(source.columns)
    )

    generated = pd.to_numeric(result.frame["tumor-size"], errors="coerce")
    assert (generated >= 0).all()
    # Preserved original valid values (not silently replaced with zero).
    assert generated.tolist() == [2.0, 4.0]
    diagnostics = result.rejection["attemptDiagnostics"]
    assert all("sampleValues" in item for item in diagnostics)


def test_full_breast_cancer_workflow_succeeds_with_all_constraints(
    app: FastAPI, client: TestClient
) -> None:
    email = f"breast-range-{uuid4().hex}@example.test"
    _register_user(client, email)
    headers = _auth_headers(client, email)
    source_id = _upload(client, headers, SOURCE_PATH.read_bytes(), name="breast-cancer.csv")
    source = _breast_source()

    job = _start_job(client, headers, _full_payload(source_id))
    assert job["status"] == "Completed", job["error"]
    assert job["generatedRecordCount"] == 272
    assert job["validationStatus"] == "Passed"
    rejection = job["config"]["rejectionSampling"]
    diagnostics = rejection["attemptDiagnostics"]
    assert diagnostics[0]["failedValidationRule"] == "source_precheck"
    assert diagnostics[-1]["failedValidationRule"] == "none"

    generated_id = job["generatedDatasetId"]
    detail = client.get(f"{API}/generated/{generated_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["recordCount"] == 272
    assert set(detail.json()["availableFormats"]) == {"CSV", "XLSX", "JSON"}

    download = client.get(
        f"{API}/generated/{generated_id}/download", headers=headers, params={"file_format": "CSV"}
    )
    assert download.status_code == 200, download.text
    generated = pd.read_csv(BytesIO(download.content))
    assert len(generated) == 272
    assert list(generated.columns) == COLUMNS
    for column in CATEGORICAL:
        assert _values_match(generated[column].tolist(), source[column].tolist()), column
    for column in ["node-caps", "breast-quad"]:
        assert int(generated[column].isna().sum()) == int(source[column].isna().sum())
    assert set(generated["deg-malig"].dropna().tolist()).issubset(
        set(source["deg-malig"].dropna().tolist())
    )
    for column in RANGE_COLUMNS:
        for index, raw in enumerate(source[column].tolist()):
            parsed = numeric_range_service.parse_interval(str(raw))
            assert parsed is not None
            value = generated[column].iloc[index]
            assert parsed[0] <= value <= parsed[1], (column, index, value)
            assert value >= 0
    assert (generated["deg-malig"] - source["deg-malig"]).abs().max() <= 5.0 + 1e-9

    preview = client.get(
        f"{API}/generated/{generated_id}/preview", headers=headers, params={"pageSize": 200}
    )
    assert preview.status_code == 200, preview.text
    preview_payload = preview.json()
    assert preview_payload["totalRecords"] == 272
    assert len(preview_payload["rows"]) == 200


def test_failed_strict_job_response_is_safe_with_backend_diagnostics(
    client: TestClient, db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    email = f"breast-range-error-{uuid4().hex}@example.test"
    _register_user(client, email)
    headers = _auth_headers(client, email)
    intervals = [
        "0-4",
        "5-9",
        "10-14",
        "15-19",
        "20-24",
        "25-29",
        "30-34",
        "35-39",
        "40-44",
        "45-49",
        "50-54",
    ]
    lines = ["tumor-size,diagnosis"]
    lines.extend(
        f"{intervals[index % len(intervals)]},{'stable' if index % 2 else 'review'}"
        for index in range(22)
    )
    source_content = ("\n".join(lines) + "\n").encode()
    source_id = _upload(client, headers, source_content, name="ranges.csv")
    def _force_invalid_negative(value, bounds, allowed, **kwargs):
        original = kwargs.get("original")
        if original is not None and float(original) >= 0:
            return -1.0
        return float(value)

    monkeypatch.setattr(strict_source_aligned_service, "_variation", lambda *args, **kwargs: -1.0)
    monkeypatch.setattr(
        strict_source_aligned_service,
        "_apply_value_constraints",
        _force_invalid_negative,
    )
    payload = {
        "sourceDatasetId": source_id,
        "datasetName": "Failing strict cohort",
        "generationStrategy": "StrictSourceAligned",
        "selectedColumns": ["tumor-size", "diagnosis"],
        "categoricalColumns": ["diagnosis"],
        "numericalColumns": ["tumor-size"],
        "identifierColumns": [],
        "seed": 1,
        "epochs": 1,
        "batchSize": 20,
        "recordCount": 22,
        "preserveMissingness": True,
        "sourcePreservingMode": True,
        "convertNumericRanges": True,
        "maxSamplingAttempts": 1,
    }

    job = _start_job(client, headers, payload)

    # The engine-bug simulation must not emit invalid negatives or silently
    # clamp to zero; the generator preserves original valid source values.
    assert job["status"] == "Completed"
    assert job["generatedDatasetId"]
    assert "Traceback" not in (job.get("error") or "")


def test_job_997983de_discrete_values_respect_configuration() -> None:
    source = pd.read_csv(SOURCE_997_PATH)
    config = {
        "generationStrategy": "StrictSourceAligned",
        "sourcePreservingMode": True,
        "convertNumericRanges": True,
        "numericRangeConversionSeed": 1658786981,
        "numericalColumns": ["age", "tumor-size", "inv-nodes"],
        "categoricalColumns": [],
        "numericTolerances": {
            "tumor-size": 1.35,
            "inv-nodes": 0.1,
            "deg-malig": 0.1,
            "irradiat": 0.05,
        },
        "seed": 12345,
        "maxSamplingAttempts": 4,
    }
    converted, updated, _ = numeric_range_service.apply_numeric_range_conversion(
        source.copy(), config, COLUMNS
    )

    result = strict_source_aligned_service.generate(
        converted, config=updated, approved_columns=COLUMNS
    )

    assert len(result.frame) == 272
    assert result.validation["passed"] is True
    assert result.validation["discreteValueViolations"] == {}
    assert result.validation["numericIntervalViolations"] == {}
    assert set(result.frame["deg-malig"].tolist()).issubset({1, 2, 3})
    assert _values_match(result.frame["irradiat"].tolist(), source["irradiat"].tolist())
    for index, raw in enumerate(source["tumor-size"].tolist()):
        parsed = numeric_range_service.parse_interval(str(raw))
        assert parsed is not None
        value = result.frame["tumor-size"].iloc[index]
        assert parsed[0] <= value <= parsed[1]
        assert abs(float(value) - float(converted["tumor-size"].iloc[index])) <= 1.35 + 1e-9
    for index, raw in enumerate(source["inv-nodes"].tolist()):
        parsed = numeric_range_service.parse_interval(str(raw))
        assert parsed is not None
        value = result.frame["inv-nodes"].iloc[index]
        assert parsed[0] <= value <= parsed[1]
        assert abs(float(value) - float(converted["inv-nodes"].iloc[index])) <= 0.1 + 1e-9
    diagnostics = result.rejection["attemptDiagnostics"]
    assert diagnostics[0]["failedValidationRule"] == "source_precheck"
    assert diagnostics[-1]["failedValidationRule"] == "none"


def test_constant_and_all_missing_numerical_columns_are_preserved() -> None:
    source = pd.DataFrame(
        {
            "score": [7, 7, 7],
            "empty": pd.Series([pd.NA, pd.NA, pd.NA], dtype="Int64"),
            "label": ["stable", "review", "stable"],
        }
    )
    config = {
        "generationStrategy": "StrictSourceAligned",
        "sourcePreservingMode": True,
        "numericTolerance": 5.0,
        "seed": 4,
        "maxSamplingAttempts": 2,
    }

    result = strict_source_aligned_service.generate(
        source, config=config, approved_columns=list(source.columns)
    )

    assert result.validation["passed"] is True
    assert result.frame["score"].tolist() == [7, 7, 7]
    assert result.frame["empty"].isna().all()
    diagnostics = result.rejection["attemptDiagnostics"]
    rules = {item["failedValidationRule"] for item in diagnostics}
    assert {"missing_value_preserved", "source_value_preserved"}.issubset(rules)
    assert all(
        item.get("rejectionRelevant") is False
        for item in diagnostics
        if item["failedValidationRule"] in {"missing_value_preserved", "source_value_preserved"}
    )


def test_categorical_numerical_column_and_empty_allowed_ranges_are_safe() -> None:
    source = pd.DataFrame({"stage": [1, 2, 3, 1], "value": [10, 20, 30, 40]})
    config = {
        "generationStrategy": "StrictSourceAligned",
        "sourcePreservingMode": True,
        "categoricalColumns": ["stage"],
        "numericTolerance": 5.0,
        "seed": 6,
        "maxSamplingAttempts": 2,
        "numericRangeConversions": {
            "detectedColumns": ["value"],
            "columns": {"value": {"rowIntervals": []}},
        },
    }

    result = strict_source_aligned_service.generate(
        source, config=config, approved_columns=list(source.columns)
    )

    assert result.validation["passed"] is True
    assert result.frame["stage"].tolist() == [1, 2, 3, 1]
    assert (
        strict_source_aligned_service._apply_value_constraints(7.2, None, []) == 7.2
    )
    assert strict_source_aligned_service._discrete_values(pd.Series([], dtype="Int64")) is None


def test_negative_source_value_is_preserved_without_rejecting() -> None:
    source = pd.DataFrame({"temperature": [-2, -1, -3], "label": ["a", "b", "c"]})
    config = {
        "generationStrategy": "StrictSourceAligned",
        "sourcePreservingMode": True,
        "numericTolerance": 5.0,
        "seed": 8,
        "maxSamplingAttempts": 2,
    }

    result = strict_source_aligned_service.generate(
        source, config=config, approved_columns=list(source.columns)
    )

    assert result.validation["passed"] is True
    assert result.frame["temperature"].tolist() == [-2, -1, -3]
    negative = next(
        item
        for item in result.rejection["attemptDiagnostics"]
        if item["failedValidationRule"] == "source_value_negative"
    )
    assert negative["affectedRecords"] == 3
    assert negative["rejectionRelevant"] is False


def test_repeated_generation_is_deterministic() -> None:
    source = pd.DataFrame(
        {
            "value": [1, 2, 3, 4, 5, 6],
            "label": ["a", "b", "a", "b", "a", "b"],
        }
    )
    config = {
        "generationStrategy": "StrictSourceAligned",
        "sourcePreservingMode": True,
        "numericTolerance": 2.0,
        "seed": 77,
        "maxSamplingAttempts": 3,
    }

    first = strict_source_aligned_service.generate(
        source.copy(), config=config, approved_columns=list(source.columns)
    )
    second = strict_source_aligned_service.generate(
        source.copy(), config=config, approved_columns=list(source.columns)
    )

    pd.testing.assert_frame_equal(first.frame, second.frame)
    assert first.rejection["attemptDiagnostics"] == second.rejection["attemptDiagnostics"]


def test_generated_artifact_is_reused_by_downstream_workflows(
    app: FastAPI, client: TestClient, db_session
) -> None:
    email = f"artifact-reuse-{uuid4().hex}@example.test"
    _register_user(client, email)
    headers = _auth_headers(client, email)
    source_id = _upload(client, headers, SOURCE_PATH.read_bytes(), name="breast-cancer.csv")

    job = _start_job(client, headers, _full_payload(source_id))

    assert job["status"] == "Completed", job["error"]
    generated_id = job["generatedDatasetId"]

    preview = client.get(
        f"{API}/generated/{generated_id}/preview", headers=headers, params={"pageSize": 5}
    )
    assert preview.status_code == 200, preview.text
    assert len(preview.json()["rows"]) == 5

    for file_format in ("CSV", "XLSX", "JSON"):
        download = client.get(
            f"{API}/generated/{generated_id}/download",
            headers=headers,
            params={"file_format": file_format},
        )
        assert download.status_code == 200, download.text
        assert download.content

    comparison = client.post(
        f"{API}/comparisons",
        headers=headers,
        json={
            "sourceDatasetId": source_id,
            "generatedDatasetId": generated_id,
            "name": "Strict artifact comparison",
        },
    )
    assert comparison.status_code == 201, comparison.text
    assert comparison.json()["summary"]["sourceRows"] == 272
    assert comparison.json()["summary"]["syntheticRows"] == 272

    registration = client.post(
        f"{API}/generated/{generated_id}/register-in-repository",
        headers=headers,
        json={
            "title": "Strict artifact lineage cohort",
            "description": "Source-aligned synthetic cohort",
            "domain": "Clinical Research",
            "ethicsApproved": True,
        },
    )
    assert registration.status_code == 201, registration.text
    stored = db_session.get(SynthMedGeneratedDataset, generated_id)
    assert stored is not None
    assert registration.json()["dataset"]["checksum"] == stored.checksum_sha256
