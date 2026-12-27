from __future__ import annotations

import hashlib
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app.synthmed.services.comparison_service import (
    MISSING_CATEGORY,
    build_comparison_report,
    _clinical_check_summary,
)


def _independent_tv(left: pd.Series, right: pd.Series, *, include_missing: bool = True) -> float:
    """Independently compute TV distance = 0.5 * sum |p_original - p_synthetic|."""
    def proportions(series: pd.Series) -> dict[str, float]:
        cleaned = series.astype("string").str.strip()
        if include_missing:
            cleaned = cleaned.mask(cleaned.isna() | (cleaned == ""), MISSING_CATEGORY)
        else:
            cleaned = cleaned.dropna()
            cleaned = cleaned[cleaned != ""]
        total = len(cleaned)
        if total == 0:
            return {}
        return {str(k): int(v) / total for k, v in cleaned.value_counts().items()}

    a, b = proportions(left), proportions(right)
    return 0.5 * sum(abs(a.get(k, 0.0) - b.get(k, 0.0)) for k in set(a) | set(b))


def _column(report: dict, name: str) -> dict:
    return next(item for item in report["columns"] if item["name"] == name)


def _approx(expected: float):
    # Report values are rounded to 4 decimal places by the service.
    return pytest.approx(expected, abs=1e-4)


def test_categorical_total_variation_distance_and_similarity_formula() -> None:
    original = pd.Series(["A"] * 60 + ["B"] * 40)
    synthetic = pd.Series(["A"] * 50 + ["B"] * 50)
    report = build_comparison_report(
        pd.DataFrame({"category": original}),
        pd.DataFrame({"category": synthetic}),
        "original",
        "synthetic",
        {"approvedOutputColumns": ["category"]},
    )
    item = _column(report, "category")
    expected_tv = 0.5 * (abs(0.6 - 0.5) + abs(0.4 - 0.5))
    assert expected_tv == pytest.approx(0.1)
    assert item["similarity"] == _approx(1.0 - expected_tv)
    assert item["rawSimilarity"] == _approx(1.0 - expected_tv)
    assert report["summary"]["overallSimilarity"] == _approx(0.9)
    assert "total variation distance" in item["metric"]


def test_different_category_sets_do_not_merge_distinct_values() -> None:
    original = pd.Series(["10-19", "20-29", "30-39", "30-39"])
    synthetic = pd.Series(["10-19", "40-49", "40-49", "40-49"])
    report = build_comparison_report(
        pd.DataFrame({"age": original}),
        pd.DataFrame({"age": synthetic}),
        "original",
        "synthetic",
        {"approvedOutputColumns": ["age"]},
    )
    item = _column(report, "age")
    expected_tv = _independent_tv(original, synthetic)
    assert expected_tv == pytest.approx(0.75)
    assert item["similarity"] == _approx(0.25)
    assert item["normalization"] is None
    assert report["summary"]["overallSimilarity"] == _approx(0.25)


def test_missing_categories_treated_consistently() -> None:
    original = pd.Series(["yes", "yes", "no", "no", None, None])
    synthetic = pd.Series(["yes", "yes", "yes", "no", "no", "no"])
    report = build_comparison_report(
        pd.DataFrame({"flag": original}),
        pd.DataFrame({"flag": synthetic}),
        "original",
        "synthetic",
        {"approvedOutputColumns": ["flag"]},
    )
    item = _column(report, "flag")
    expected_tv = _independent_tv(original, synthetic)
    assert expected_tv == pytest.approx(0.5 * (2 / 6 + 1 / 6 + 1 / 6))
    assert item["similarity"] == _approx(1.0 - expected_tv)
    assert item["sourceMissingPercentage"] == pytest.approx(33.33)
    assert item["syntheticMissingPercentage"] == 0.0

    same_missing = build_comparison_report(
        pd.DataFrame({"flag": original}),
        pd.DataFrame({"flag": original}),
        "original",
        "synthetic",
        {"approvedOutputColumns": ["flag"]},
    )
    assert _column(same_missing, "flag")["similarity"] == _approx(1.0)


def test_age_range_representation_normalization_and_unique_counts() -> None:
    source_age = pd.Series(["40-49"] * 86 + ["50-59"] * 86 + ["60-69"] * 51 + ["30-39"] * 34 + ["70-79"] * 5 + ["20-29"])
    rng = np.random.default_rng(19)
    generated_age = pd.Series(
        [
            int(rng.integers(int(part.split("-")[0]), int(part.split("-")[1]) + 1))
            for part in source_age
        ]
    )
    report = build_comparison_report(
        pd.DataFrame({"age": source_age}),
        pd.DataFrame({"age": generated_age.astype(str)}),
        "original",
        "synthetic",
        {"approvedOutputColumns": ["age"]},
    )
    item = _column(report, "age")
    assert item["rawSimilarity"] == _approx(0.0)
    assert item["similarity"] == _approx(1.0)
    assert item["sourceUniqueCount"] == source_age.nunique()
    assert item["syntheticUniqueCount"] == generated_age.nunique()
    assert generated_age.nunique() > source_age.nunique()
    assert item["normalizedSourceUniqueCount"] == 6
    assert item["normalizedSyntheticUniqueCount"] == 6
    assert item["normalization"]["type"] == "numeric_to_source_interval"
    assert item["normalization"]["mappedValues"] == len(generated_age)
    assert item["normalization"]["unmappedValues"] == 0
    chart = next(chart for chart in report["charts"] if chart["column"] == "age")
    assert {point["category"] for point in chart["points"]} == set(source_age.unique())
    assert report["summary"]["rawOverallSimilarity"] == _approx(0.0)
    assert report["summary"]["overallSimilarity"] == _approx(1.0)


def test_out_of_interval_generated_values_are_not_silently_normalized() -> None:
    original = pd.DataFrame({"age": ["40-49", "40-49", "50-59", "50-59"]})
    synthetic = pd.DataFrame({"age": ["45", "46", "47", "95"]})
    report = build_comparison_report(original, synthetic, "original", "synthetic")
    item = _column(report, "age")
    assert item["normalization"] is not None
    assert item["normalization"]["applied"] is False
    assert item["normalization"]["unmappedValues"] == 1
    assert item["similarity"] == item["rawSimilarity"]
    expected = _independent_tv(original["age"], synthetic["age"].astype(str))
    assert item["similarity"] == _approx(1.0 - expected)


def test_ordinal_numeric_categories_use_total_variation_not_ks() -> None:
    """deg-malig style ordered discrete levels are scored by exact-level TV, not continuous KS."""
    original = pd.Series(["1"] * 61 + ["2"] * 123 + ["3"] * 79)
    synthetic = pd.Series(["1"] * 80 + ["2"] * 100 + ["3"] * 83)
    report = build_comparison_report(
        pd.DataFrame({"deg-malig": original}),
        pd.DataFrame({"deg-malig": synthetic}),
        "original",
        "synthetic",
    )
    item = _column(report, "deg-malig")
    tv = _independent_tv(original, synthetic)
    real = np.sort(pd.to_numeric(original).to_numpy())
    generated = np.sort(pd.to_numeric(synthetic).to_numpy())
    combined = np.concatenate([real, generated])
    ks = float(np.max(
        np.abs(
            np.searchsorted(real, combined, side="right") / real.size
            - np.searchsorted(generated, combined, side="right") / generated.size
        )
    ))
    assert ks != pytest.approx(tv, abs=1e-3)
    assert item["sourceKind"] == item["syntheticKind"] == "categorical"
    assert "ordinal discrete levels" in item["metric"]
    assert "total variation distance" in item["metric"]
    assert "Kolmogorov-Smirnov" not in item["metric"]
    assert "ordinal" in item["metricRationale"].lower()
    assert item["similarity"] == _approx(1.0 - tv)
    assert item["similarity"] != pytest.approx(1.0 - ks, abs=1e-3)
    assert report["summary"]["categoricalSimilarity"] == _approx(1.0 - tv)
    assert report["summary"]["numericSimilarity"] is None


def test_interval_boundary_inclusivity_and_mapped_unmapped_missing_counts() -> None:
    original = pd.Series(["20-29"] * 2 + ["30-39"] * 2)
    fully_mapped = pd.Series(["20", "29", "30", "39", "35", None, ""])
    report = build_comparison_report(
        pd.DataFrame({"age": original}),
        pd.DataFrame({"age": fully_mapped}),
        "original",
        "synthetic",
    )
    item = _column(report, "age")
    norm = item["normalization"]
    assert norm["applied"] is True
    assert norm["inclusivity"] == "closed [lower, upper] (lower <= value <= upper)"
    assert norm["intervalBounds"] == [
        {"label": "20-29", "lower": 20.0, "upper": 29.0, "inclusive": True},
        {"label": "30-39", "lower": 30.0, "upper": 39.0, "inclusive": True},
    ]
    assert (norm["mappedValues"], norm["unmappedValues"], norm["missingValues"]) == (5, 0, 2)
    assert norm["totalSyntheticValues"] == 7
    assert (item["sourceUniqueCount"], item["syntheticUniqueCount"]) == (2, 5)
    assert (item["normalizedSourceUniqueCount"], item["normalizedSyntheticUniqueCount"]) == (2, 2)
    assert item["similarity"] == _approx(1.0 - _independent_tv(original, pd.Series(["20-29", "20-29", "30-39", "30-39", "30-39", "(missing)", "(missing)"])))

    partial = pd.Series(["20", "29", "30", "39", "45", None, ""])
    retained = build_comparison_report(
        pd.DataFrame({"age": original}),
        pd.DataFrame({"age": partial}),
        "original",
        "synthetic",
    )
    retained_item = _column(retained, "age")
    retained_norm = retained_item["normalization"]
    assert retained_norm["applied"] is False
    assert retained_norm["rawComparisonRetained"] is True
    assert (retained_norm["mappedValues"], retained_norm["unmappedValues"], retained_norm["missingValues"]) == (4, 1, 2)
    assert retained_norm["mappedValues"] + retained_norm["unmappedValues"] + retained_norm["missingValues"] == 7
    assert retained_item["similarity"] == retained_item["rawSimilarity"]
    assert retained_item["similarity"] == _approx(1.0 - _independent_tv(original, partial))
    assert retained_item["normalizedSyntheticUniqueCount"] == 5


@pytest.mark.parametrize(
    "labels",
    [["20-30", "30-40"], ["20-35", "30-40"], ["40-30", "20-29"]],
)
def test_overlapping_touching_or_reversed_intervals_are_never_mapped(labels: list[str]) -> None:
    original = pd.Series(labels * 2)
    synthetic = pd.Series(["25", "35", "25", "35", "25", "35"])
    report = build_comparison_report(
        pd.DataFrame({"age": original}),
        pd.DataFrame({"age": synthetic}),
        "original",
        "synthetic",
    )
    item = _column(report, "age")
    assert item["normalization"] is None or item["normalization"].get("applied") is False
    assert item["similarity"] == _approx(1.0 - _independent_tv(original, synthetic))


def test_boolean_case_fold_and_numeric_versus_categorical_columns() -> None:
    original = pd.DataFrame(
        {
            "flag": ["false", "false", "true", "true"],
            "measurement": [10.0, 20.0, 30.0, 40.0],
            "category": ["A", "B", "A", "B"],
        }
    )
    synthetic = pd.DataFrame(
        {
            "flag": [False, False, True, True],
            "measurement": [12.0, 22.0, 32.0, 42.0],
            "category": ["A", "A", "A", "B"],
        }
    )
    report = build_comparison_report(original, synthetic, "original", "synthetic")
    flag = _column(report, "flag")
    assert flag["rawSimilarity"] == _approx(0.0)
    assert flag["similarity"] == _approx(1.0)
    assert flag["normalization"]["type"] == "boolean_case_fold"
    assert flag["sourceUniqueCount"] == flag["syntheticUniqueCount"] == 2

    measurement = _column(report, "measurement")
    assert measurement["sourceKind"] == "numerical"
    # KS distance between shifted-by-2 distributions on 4 points is 0.25.
    assert measurement["similarity"] == _approx(0.75)
    assert "Kolmogorov-Smirnov" in measurement["metric"]

    category = _column(report, "category")
    assert category["similarity"] == _approx(1.0 - _independent_tv(original["category"], synthetic["category"]))
    assert report["summary"]["numericSimilarity"] == _approx(0.75)
    assert report["summary"]["categoricalSimilarity"] == _approx((1.0 + 0.75) / 2)
    expected_overall = (1.0 + 0.75 + 0.75) / 3
    assert report["summary"]["overallSimilarity"] == _approx(expected_overall)


def test_overall_similarity_aggregation_uses_each_approved_column_once() -> None:
    original = pd.DataFrame({"a": ["x", "x", "y", "y"], "b": ["p", "p", "p", "p"], "c": ["m", "m", "m", "m"]})
    synthetic = pd.DataFrame({"a": ["x", "y", "y", "y"], "b": ["p", "p", "p", "p"], "c": ["z", "z", "z", "z"]})
    report = build_comparison_report(
        original,
        synthetic,
        "original",
        "synthetic",
        {"approvedOutputColumns": ["a", "b", "c"]},
    )
    assert report["summary"]["comparedColumns"] == ["a", "b", "c"]
    assert report["summary"]["comparedColumnCount"] == 3
    assert report["summary"]["evaluatedColumnCount"] == 3
    assert _column(report, "a")["similarity"] == _approx(0.75)
    assert _column(report, "b")["similarity"] == _approx(1.0)
    assert _column(report, "c")["similarity"] == _approx(0.0)
    assert report["summary"]["overallSimilarity"] == _approx((0.75 + 1.0 + 0.0) / 3)

    approved_only = build_comparison_report(
        original,
        synthetic,
        "original",
        "synthetic",
        {"approvedOutputColumns": ["a", "b"]},
    )
    assert approved_only["summary"]["comparedColumns"] == ["a", "b"]
    assert approved_only["summary"]["overallSimilarity"] == _approx(0.875)
    assert len(approved_only["columns"]) == 2


def test_no_eligible_columns_returns_null_overall_not_zero_percent() -> None:
    original = pd.DataFrame({"a": [1, 2, 3, 4], "b": ["x", "y", "x", "y"]})
    synthetic = pd.DataFrame({"a": ["1", "2", "3", "4"], "b": [1, 2, 3, 4]})
    report = build_comparison_report(original, synthetic, "original", "synthetic")
    assert report["summary"]["overallSimilarity"] is None
    assert report["summary"]["numericSimilarity"] is None
    assert report["summary"]["categoricalSimilarity"] is None
    assert report["summary"]["evaluatedColumnCount"] == 0
    assert {item["column"] for item in report["summary"]["skippedColumns"]} == {"a", "b"}
    assert all(item["similarity"] is None for item in report["columns"])


def test_clinical_checks_with_zero_measurements_never_claim_validity() -> None:
    frame = pd.DataFrame({"age": ["40-49", "50-59"], "tumor-size": ["10-14", "15-19"]})
    report = build_comparison_report(
        frame,
        frame,
        "original",
        "synthetic",
        {
            "generationProfile": "Standard",
            "approvedOutputColumns": ["age", "tumor-size"],
            "clinicalValidation": {"method": "Not applied to the Standard generation profile"},
            "schemaValidation": {"passed": True, "errors": []},
        },
    )
    clinical = report["clinical"]
    assert clinical is not None
    assert clinical["clinicalValidityAssessed"] is False
    for key in ("sourceCheckSummary", "syntheticCheckSummary"):
        summary = clinical[key]
        assert summary["evaluatedChecks"] == 0
        assert summary["passedChecks"] == 0
        assert summary["failedChecks"] == 0
        assert summary["notEvaluatedChecks"] == 3
        assert len(summary["warningExplanations"]) == 2
    assert clinical["schemaValidation"]["passed"] is True  # structural check only


def test_clinical_check_summary_counts_evaluated_passed_failed_and_not_evaluated() -> None:
    validation = {
        "variables": [
            {
                "column": "glucose_mg_dl",
                "reference": {"available": True},
                "counts": {"normal": 2, "invalid": 1, "implausible": 0, "abnormal_plausible": 0, "unverified": 0},
            },
            {"column": "unknown", "reference": {"available": False}, "counts": {}},
        ],
        "relationshipChecks": [
            {"name": "blood_pressure_order", "unavailable": True, "applicableRecords": 0, "reason": "Missing columns"},
            {"name": "lipid_consistency", "unavailable": False, "applicableRecords": 3, "failedRecords": 1},
        ],
        "diseaseChecks": {"checks": [{"name": "disease_labels", "unavailable": True, "reason": "No disease column"}]},
        "warnings": ["blood_pressure_order: Missing columns."],
    }
    summary = _clinical_check_summary(validation, "Standard")
    assert summary["evaluatedChecks"] == 2
    assert summary["passedChecks"] == 0
    assert summary["failedChecks"] == 2
    assert summary["notEvaluatedChecks"] == 3
    assert summary["clinicalValidityAssessed"] is True


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.skipif(
    not (
        Path("storage/synthmed/sources/fcdbb313-efc8-44a2-b2f4-1bee27934f4d/breast-cancer-processed.csv").exists()
        and Path("storage/synthmed/generated/5ec2062d-002e-4375-b137-86dec0cefb9d/synthetic_data.csv").exists()
    ),
    reason="Actual breast cancer source/generated files are not present in this environment.",
)
def test_actual_breast_cancer_files_independent_calculation_and_immutability() -> None:
    from app.services.medical_column_service import read_medical_frame

    source_path = Path("storage/synthmed/sources/fcdbb313-efc8-44a2-b2f4-1bee27934f4d/breast-cancer-processed.csv")
    generated_path = Path("storage/synthmed/generated/5ec2062d-002e-4375-b137-86dec0cefb9d/synthetic_data.csv")
    before = (_sha256(source_path), _sha256(generated_path))

    source = read_medical_frame(source_path, "CSV")
    synthetic = read_medical_frame(generated_path, "CSV")
    raw_source = pd.read_csv(source_path, dtype=str, keep_default_na=False)
    raw_synthetic = pd.read_csv(generated_path)
    assert raw_source.shape == (263, 10)
    assert raw_synthetic.shape == (263, 10)

    # Independent row-aligned interval containment check for numeric-interval columns.
    interval_pattern = re.compile(r"^(\d+)-(\d+)$")
    for column in ("age", "tumor-size", "inv-nodes"):
        for original, value in zip(raw_source[column], raw_synthetic[column], strict=True):
            match = interval_pattern.match(original)
            assert match is not None
            assert float(match.group(1)) <= float(value) <= float(match.group(2))

    # Independent normalized-category TV calculation: map generated numbers back into their
    # unique source interval, and case-fold boolean literals only.
    similarities: list[float] = []
    for column in raw_source.columns:
        original_series = raw_source[column].astype(str).str.strip()
        synthetic_series = raw_synthetic[column].astype(str).str.strip()
        intervals = {label: tuple(map(float, interval_pattern.match(label).groups())) for label in original_series.unique() if interval_pattern.match(label)}
        if intervals and all(interval_pattern.match(v) is None for v in synthetic_series.unique()):
            mapped = []
            for value in synthetic_series:
                number = float(value)
                matches = [label for label, (low, high) in intervals.items() if low <= number <= high]
                assert len(matches) == 1
                mapped.append(matches[0])
            synthetic_series = pd.Series(mapped)
        original_series = original_series.str.lower().where(original_series.str.lower().isin({"true", "false"}), original_series)
        synthetic_series = synthetic_series.str.lower().where(synthetic_series.str.lower().isin({"true", "false"}), synthetic_series)
        similarities.append(1.0 - _independent_tv(original_series, synthetic_series))
    expected_overall = float(np.mean(similarities))

    report = build_comparison_report(
        source,
        synthetic,
        "breast cancer",
        "breast cancer synthetic cohort",
        {
            "approvedOutputColumns": list(raw_source.columns),
            "generationProfile": "Standard",
            "clinicalValidation": {"method": "Not applied to the Standard generation profile"},
            "requestedConditions": [],
            "conditionSatisfaction": {
                "passed": True,
                "combined": {"satisfactionPercentage": 100.0},
                "method": "No requested conditions",
            },
        },
    )
    assert report["summary"]["rawOverallSimilarity"] == _approx(0.5)
    assert report["summary"]["overallSimilarity"] == _approx(expected_overall)
    assert report["summary"]["overallSimilarity"] == _approx(1.0)
    assert report["summary"]["evaluatedColumnCount"] == 10
    assert report["summary"]["missingnessDeltaPercentage"] == 0.0
    for column in report["columns"]:
        assert column["similarity"] == _approx(1.0)
        assert column["sourceMissingPercentage"] == 0.0
        assert column["syntheticMissingPercentage"] == 0.0

    age = _column(report, "age")
    assert (age["sourceUniqueCount"], age["syntheticUniqueCount"]) == (6, 44)
    assert (age["normalizedSourceUniqueCount"], age["normalizedSyntheticUniqueCount"]) == (6, 6)
    for interval_column in ("age", "tumor-size", "inv-nodes"):
        item = _column(report, interval_column)
        norm = item["normalization"]
        assert norm["type"] == "numeric_to_source_interval"
        assert norm["applied"] is True
        assert (norm["mappedValues"], norm["unmappedValues"], norm["missingValues"]) == (263, 0, 0)
        assert norm["totalSyntheticValues"] == 263
        assert norm["inclusivity"] == "closed [lower, upper] (lower <= value <= upper)"
        assert len(norm["intervalBounds"]) == item["sourceUniqueCount"]
        assert all(bound["inclusive"] is True for bound in norm["intervalBounds"])
        assert item["normalizedSyntheticUniqueCount"] == item["sourceUniqueCount"]

    grade = _column(report, "deg-malig")
    assert "ordinal discrete levels" in grade["metric"]
    assert "Kolmogorov-Smirnov" not in grade["metric"]
    assert (grade["sourceUniqueCount"], grade["syntheticUniqueCount"], grade["normalizedSyntheticUniqueCount"]) == (3, 3, 3)

    assert report["generatedMetadata"]["requestedConditions"] == []
    assert report["clinical"]["clinicalValidityAssessed"] is False
    assert report["clinical"]["sourceCheckSummary"]["evaluatedChecks"] == 0
    assert report["clinical"]["syntheticCheckSummary"]["evaluatedChecks"] == 0

    assert (_sha256(source_path), _sha256(generated_path)) == before


def test_refresh_stored_comparison_preserves_history_and_dataset_files(
    app, client, db_session
) -> None:
    """Saved comparisons can be recomputed in place; history and dataset files stay untouched."""
    import sys
    from pathlib import Path as FilePath

    sys.path.insert(0, str(FilePath(__file__).parent))
    from test_synthmed_comparison import create_comparison, generate, register_and_login, upload_source
    from app.synthmed.models import SynthMedComparison
    from app.synthmed.services.storage_service import SynthMedStorageService

    settings = app.state.settings

    headers = register_and_login(client, "comparison-refresh@example.test")
    source_id = upload_source(client, headers, "Original cohort")
    generated_id = generate(client, headers, source_id, "Synthetic cohort")
    original = create_comparison(client, headers, source_id, generated_id, "Saved comparison")

    storage = SynthMedStorageService(settings)
    row = db_session.get(SynthMedComparison, original["id"])
    source_hash = _sha256(storage.resolve_source(row.source_dataset.stored_path))
    generated_hash = _sha256(storage.resolve_generated(row.generated_dataset.stored_path))

    stale = dict(row.report_json or {})
    stale["summary"] = dict(stale["summary"] or {}, overallSimilarity=0.5, rawOverallSimilarity=0.5)
    row.report_json = stale
    row.summary_score = 0.5
    db_session.commit()

    before = client.get("/api/v1/synthmed/comparisons", headers=headers).json()
    response = client.post(f"/api/v1/synthmed/comparisons/{original['id']}/refresh", headers=headers)
    assert response.status_code == 200, response.text
    refreshed = response.json()
    assert refreshed["id"] == original["id"]
    assert refreshed["name"] == original["name"]
    assert refreshed["createdAt"] == original["createdAt"]
    assert refreshed["summary"]["overallSimilarity"] != 0.5
    assert refreshed["summary"]["overallSimilarity"] == _approx(
        sum(item["similarity"] for item in refreshed["columns"]) / len(refreshed["columns"])
    )
    assert refreshed["summary"]["rawOverallSimilarity"] == _approx(
        sum(item["rawSimilarity"] for item in refreshed["columns"]) / len(refreshed["columns"])
    )
    after = client.get("/api/v1/synthmed/comparisons", headers=headers).json()
    assert [item["id"] for item in before] == [item["id"] for item in after]
    assert _sha256(storage.resolve_source(row.source_dataset.stored_path)) == source_hash
    assert _sha256(storage.resolve_generated(row.generated_dataset.stored_path)) == generated_hash
