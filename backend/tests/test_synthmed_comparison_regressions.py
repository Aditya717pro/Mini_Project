from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.synthmed.models import SynthMedComparison, SynthMedEvaluationReport
from app.synthmed.services import comparison_reporting, evaluation_service
from app.synthmed.services.comparison_service import build_comparison_report
from tests.test_synthmed_comparison import (
    API,
    create_comparison,
    generate,
    register_and_login,
    upload_source,
)

MOJIBAKE = ["\u00c2\u00b7", "\u00e2\u20ac\u201c", "\u00e2\u20ac\u201d", "\u00e2\u2020\u2019"]


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def test_source_files_contain_valid_unicode() -> None:
    root = Path(__file__).resolve().parents[2]
    for rel in (
        "backend/app/synthmed/services/comparison_reporting.py",
        "frontend/src/pages/SynthMedComparison.tsx",
    ):
        content = _read_text(root / rel)
        assert not any(bad in content for bad in MOJIBAKE), rel
        assert "\ufffd" not in content, rel


def test_new_row_synthesis_handles_categorical_string_values_and_booleans() -> None:
    """Regression for `name 'premeno' is not defined` from SDMetrics query()."""
    real = pd.DataFrame(
        {
            "menopause": ["premeno", "ge40", "lt40", "premeno", "ge40", "lt40"],
            "node-caps": [True, False, True, False, True, False],
            "deg-malig": [1, 2, 3, 1, 2, 3],
        }
    )
    synthetic = pd.DataFrame(
        {
            "menopause": ["ge40"] * 6,
            "node-caps": [False] * 6,
            "deg-malig": [9] * 6,
        }
    )
    report = evaluation_service.build_privacy_report(real, synthetic, {"tables": {}}, {"duplicateRecords": 0})
    assert report["newRowSynthesisScore"] is not None
    assert report["newRowSynthesisError"] is None
    assert 0.0 <= report["newRowSynthesisScore"] <= 1.0
    assert report["exactOverlapRecords"] == 0
    assert report["syntheticDuplicateRecords"] == 5


def test_new_row_synthesis_unavailable_sdmetrics_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(evaluation_service, "NewRowSynthesis", None)
    monkeypatch.setattr(evaluation_service, "SDMETRICS_IMPORT_ERROR", "No module named 'sdmetrics'")
    real = pd.DataFrame({"category": ["A", "B", "A", "B"]})
    synthetic = pd.DataFrame({"category": ["A", "A", "A", "A"]})
    report = evaluation_service.build_privacy_report(real, synthetic, {"tables": {}}, {"duplicateRecords": 0})
    assert report["newRowSynthesisScore"] is None
    assert "SDMetrics unavailable" in (report["newRowSynthesisError"] or "")
    assert report["exactOverlapRecords"] == 4
    assert any("NewRowSynthesis was not available" in item for item in report["warnings"])


def test_privacy_evaluation_exception_handled_without_success(monkeypatch: pytest.MonkeyPatch) -> None:
    class BrokenMetric:
        @staticmethod
        def compute(**_kwargs: object) -> float:
            raise RuntimeError("evaluation failed")

    monkeypatch.setattr(evaluation_service, "NewRowSynthesis", BrokenMetric)
    real = pd.DataFrame({"category": ["A", "B"]})
    synthetic = pd.DataFrame({"category": ["B", "A"]})
    report = evaluation_service.build_privacy_report(real, synthetic, {"tables": {}}, {"duplicateRecords": 0})
    assert report["newRowSynthesisScore"] is None
    assert "RuntimeError: evaluation failed" in (report["newRowSynthesisError"] or "")
    assert any("NewRowSynthesis was not available" in item for item in report["warnings"])


def test_interval_boundary_mapping_and_missing_value_comparison() -> None:
    original = pd.DataFrame(
        {
            "age": ["18-29", "30-39", "40-49", "18-29"],
            "flag": ["yes", "no", None, "yes"],
        }
    )
    synthetic = pd.DataFrame(
        {
            "age": ["18", "30", "49", "40"],
            "flag": ["yes", "yes", None, "yes"],
        }
    )
    report = build_comparison_report(
        original, synthetic, "original", "synthetic", {"approvedOutputColumns": ["age", "flag"]}
    )
    assert report["summary"]["sourceRows"] == 4
    assert report["summary"]["syntheticRows"] == 4
    assert report["summary"]["comparedColumnCount"] == 2
    age = next(item for item in report["columns"] if item["name"] == "age")
    assert age["similarity"] == pytest.approx(0.75)
    assert age["rawSimilarity"] == pytest.approx(0.0)
    assert report["comparisonNormalization"]["columns"]["age"]["mappedValues"] == 4
    assert report["comparisonNormalization"]["columns"]["age"]["unmappedValues"] == 0
    flag = next(item for item in report["columns"] if item["name"] == "flag")
    assert flag["sourceMissingPercentage"] == pytest.approx(25.0)
    assert flag["syntheticMissingPercentage"] == pytest.approx(25.0)
    assert flag["rawSimilarity"] == pytest.approx(flag["similarity"])


def test_api_utf8_and_json_pdf_report_consistency(app: FastAPI, client: TestClient, db_session: Session) -> None:
    headers = register_and_login(client, "regression-utf8@example.test")
    source_id = upload_source(client, headers, "UTF8 source")
    generated_id = generate(client, headers, source_id, "UTF8 synthetic")
    detail = create_comparison(client, headers, source_id, generated_id, "UTF8 comparison")

    response = client.get(f"{API}/comparisons/{detail['id']}", headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers.get("content-type", "").startswith("application/json")
    assert response.encoding == "utf-8"
    assert not any(bad in response.text for bad in MOJIBAKE)
    body = response.json()
    assert body["privacy"]["differentialPrivacyImplemented"] is False
    assert body["clinicalValidation"]["status"] in ("Not assessed", "Documented rules screened")
    assert body["summary"]["comparedColumnCount"] == len(body["columns"])

    json_response = client.get(f"{API}/comparisons/{detail['id']}/report/download?format=json", headers=headers)
    assert json_response.status_code == 200
    assert json_response.headers.get("content-type", "").startswith("application/json")
    exported = json.loads(json_response.content.decode("utf-8"))
    assert exported["summary"] == body["summary"]
    assert exported["privacy"] == body["privacy"]
    assert exported["clinicalValidation"] == body["clinicalValidation"]
    assert exported["columnClassification"] == body["columnClassification"]

    pdf_response = client.get(f"{API}/comparisons/{detail['id']}/report/download?format=pdf", headers=headers)
    assert pdf_response.status_code == 200
    assert pdf_response.headers.get("content-type") == "application/pdf"
    assert pdf_response.content.startswith(b"%PDF")
    pdf_text = "\n".join(comparison_reporting.pdf_text_lines(pdf_response.content))
    assert "Normalized overall similarity" in pdf_text
    assert "Raw unnormalized similarity" in pdf_text
    assert "No differential privacy mechanism is implemented." in pdf_text
    assert "B. CLINICAL VALIDATION" in pdf_text
    assert f"Status: {body['clinicalValidation']['status']}" in pdf_text
    assert "Requires researcher review." in pdf_text or "Classification" in pdf_text
    assert not any(bad in pdf_text for bad in MOJIBAKE)


def test_historical_report_without_new_fields_opens_safely(
    app: FastAPI, client: TestClient, db_session: Session
) -> None:
    headers = register_and_login(client, "regression-historical@example.test")
    source_id = upload_source(client, headers, "Historical source")
    generated_id = generate(client, headers, source_id, "Historical synthetic")
    detail = create_comparison(client, headers, source_id, generated_id, "Historical comparison")

    row = db_session.scalar(select(SynthMedComparison).where(SynthMedComparison.id == detail["id"]))
    assert row is not None
    legacy = dict(row.report_json or {})
    for key in ("privacy", "clinicalValidation", "columnClassification", "methodology", "clinical"):
        legacy.pop(key, None)
    row.report_json = legacy
    for privacy_row in db_session.scalars(
        select(SynthMedEvaluationReport).where(
            SynthMedEvaluationReport.generated_dataset_id == generated_id,
            SynthMedEvaluationReport.report_type == "privacy",
        )
    ).all():
        db_session.delete(privacy_row)
    db_session.commit()

    response = client.get(f"{API}/comparisons/{detail['id']}", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["privacy"]["status"] == "Not evaluated"
    assert body["privacy"]["differentialPrivacyImplemented"] is False
    assert body["privacy"]["newRowSynthesisScore"] is None
    assert body["clinicalValidation"]["status"] == "Not assessed"
    assert body["clinicalValidation"]["clinicalValidityAssessed"] is False
    assert isinstance(body["columnClassification"], list)
    assert body["summary"]["comparedColumnCount"] == detail["summary"]["comparedColumnCount"]

    for fmt in ("json", "pdf"):
        download = client.get(f"{API}/comparisons/{detail['id']}/report/download?format={fmt}", headers=headers)
        assert download.status_code == 200, download.text
        if fmt == "pdf":
            assert download.content.startswith(b"%PDF")


def test_multiple_comparisons_load_their_own_data(
    app: FastAPI, client: TestClient, db_session: Session
) -> None:
    headers = register_and_login(client, "regression-history@example.test")
    source_id = upload_source(client, headers, "History source")
    generated_id = generate(client, headers, source_id, "History synthetic")
    older = create_comparison(client, headers, source_id, generated_id, "Older comparison")
    newer = create_comparison(client, headers, source_id, generated_id, "Newer comparison")

    listing = client.get(f"{API}/comparisons", headers=headers)
    assert listing.status_code == 200
    assert {item["id"] for item in listing.json()} == {older["id"], newer["id"]}

    older_detail = client.get(f"{API}/comparisons/{older['id']}", headers=headers)
    newer_detail = client.get(f"{API}/comparisons/{newer['id']}", headers=headers)
    assert older_detail.status_code == 200
    assert newer_detail.status_code == 200
    assert older_detail.json()["name"] == "Older comparison"
    assert newer_detail.json()["name"] == "Newer comparison"
    assert older_detail.json()["summary"] == older["summary"]
    assert newer_detail.json()["summary"] == newer["summary"]


def test_stored_privacy_error_never_becomes_a_pass() -> None:
    # Use an in-memory stub Session returning a stored legacy privacy report.
    class StoredRow:
        report_json = {
            "newRowSynthesisScore": None,
            "newRowSynthesisError": "name 'premeno' is not defined",
            "warnings": ["Exact overlap screening only."],
            "limitations": ["No differential privacy mechanism is implemented."],
        }

    class StubSession:
        def scalar(self, _statement: object) -> StoredRow:
            return StoredRow()

    privacy = comparison_reporting.privacy_evaluation_summary(StubSession(), "generated-id", {})
    assert privacy["newRowSynthesisScore"] is None
    assert privacy["newRowSynthesisError"] == "name 'premeno' is not defined"
    assert "NewRowSynthesis unavailable" in privacy["headline"]
    assert privacy["differentialPrivacyImplemented"] is False
    assert privacy["status"].startswith("Evaluated")
    assert "Exact overlap screening only." in privacy["warnings"]
    assert "No differential privacy mechanism is implemented." in privacy["limitations"]


def test_clinical_status_distinctions_and_required_columns() -> None:
    clinical = {
        "clinicalValidityAssessed": True,
        "sourceCheckSummary": {
            "evaluatedChecks": 1,
            "passedChecks": 0,
            "failedChecks": 0,
            "notEvaluatedChecks": 2,
            "checks": [
                {"name": "bmi_consistency", "status": "Not evaluated", "reason": "Missing BMI columns."},
                {"name": "blood_pressure_order", "status": "Failed", "reason": "SBP <= DBP."},
            ],
            "warningExplanations": ["age_range: outside documented reference range"],
        },
        "syntheticCheckSummary": {"evaluatedChecks": 0, "passedChecks": 0, "failedChecks": 0, "notEvaluatedChecks": 1},
    }
    summary = comparison_reporting.clinical_validation_summary(clinical, {})
    assert summary["status"] == "Documented rules screened"
    assert summary["failedChecks"] == 0
    assert summary["notEvaluatedChecks"] == 2
    assert summary["warningChecks"] == 1
    details = {item["name"]: item for item in summary["checkDetails"]}
    assert details["blood_pressure_order"]["requiredColumns"] == ["Systolic_BP or SBP", "Diastolic_BP or DBP"]
    assert details["bmi_consistency"]["status"] == "Not evaluated"
    assert summary["schemaValidationPassed"] is False


def test_clinical_not_assessed_when_no_rules_evaluated() -> None:
    summary = comparison_reporting.clinical_validation_summary({}, {})
    assert summary["status"] == "Not assessed"
    assert summary["clinicalValidityAssessed"] is False
    assert summary["assessmentNote"] == "Clinical validity not assessed — no applicable clinical rules were evaluated."
    assert summary["warnings"] == []


def test_api_error_handling_does_not_return_empty_success(
    app: FastAPI, client: TestClient, db_session: Session
) -> None:
    headers = register_and_login(client, "regression-errors@example.test")
    missing = client.get(f"{API}/comparisons/does-not-exist", headers=headers)
    assert missing.status_code in (403, 404)
    assert "detail" in missing.json()

    unauthenticated = client.get(f"{API}/comparisons/does-not-exist")
    assert unauthenticated.status_code == 401

    bad_download = client.get(f"{API}/comparisons/does-not-exist/report/download?format=pdf", headers=headers)
    assert bad_download.status_code in (403, 404)
