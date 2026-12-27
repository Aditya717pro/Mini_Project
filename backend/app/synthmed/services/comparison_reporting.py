"""Read-only reporting enrichment and PDF rendering for SynthMed comparisons.

All audit data used here is derived from already-stored generation/evaluation results.
Nothing in this module generates synthetic data, changes generation behaviour, or mutates
stored comparison reports or datasets.
"""

from __future__ import annotations

import copy
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.synthmed.models import SynthMedEvaluationReport
from app.synthmed.services.dataset_service import json_safe

CLINICAL_NOT_ASSESSED = "Clinical validity not assessed — no applicable clinical rules were evaluated."
PRIVACY_NOT_EVALUATED = "Privacy risk not fully evaluated"
NO_DIFFERENTIAL_PRIVACY = "No differential privacy mechanism is implemented."
REQUIRES_REVIEW = "Requires researcher review."

# Required columns documented from the existing clinical rule implementations
# (clinical_reference_service.validate_clinical_records / validate_disease_consistency).
# No medical ranges or reference limits are invented here.
CLINICAL_RULE_REQUIRED_COLUMNS: dict[str, list[str]] = {
    "blood_pressure_order": ["Systolic_BP or SBP", "Diastolic_BP or DBP"],
    "bmi_consistency": ["BMI", "Height_m / Height_cm / Height", "Weight_kg / Weight"],
    "lipid_consistency": ["Total_Cholesterol", "HDL_Cholesterol", "LDL_Cholesterol", "Triglycerides"],
    "glucose_context_recorded": ["Blood_Glucose", "Glucose_Context or Measurement_Context"],
    "disease_labels": ["Disease or Diagnosis"],
    "disease_level_labels": ["Disease_Level or Severity"],
}

METHODOLOGY_NOTES = {
    "similarityMeasure": (
        "Normalized and raw similarity are descriptive distribution similarities over approved, shared "
        "compared columns, not accuracy of individual records. Each evaluated column contributes once "
        "to the unweighted mean."
    ),
    "normalizationEffect": (
        "Normalization aligns representations only (closed disjoint numeric intervals mapped to source "
        "labels, exact true/false literal casing, and ordinal discrete levels scored by exact-category "
        "total variation distance). It never edits stored datasets and does not score within-interval "
        "numeric accuracy."
    ),
    "clinicalValidationScope": (
        "Clinical validation reports only configured documented reference and relationship checks. "
        "Structural schema approval and generation-stage preservation counts are not evidence of "
        "clinical validity, safety or fitness for care."
    ),
    "privacyEvaluationScope": (
        "Privacy evaluation reports only stored heuristic screening results (exact overlap, duplicate "
        "detection, nearest-neighbour proximity and NewRowSynthesis when computable). It is not a "
        "membership-inference or attribute-inference attack, not a formal privacy guarantee, and no "
        "differential privacy mechanism is applied."
    ),
    "cannotConclude": (
        "Neither 100% normalized similarity nor a passing structural or generation check proves "
        "record-level identity, clinical validity, anonymity, or privacy safety."
    ),
}


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _text(value: Any, default: str = "") -> str:
    return str(value) if value is not None and value != "" else default


def _format_number(value: Any, default: str = "—") -> str:
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def _format_percent(value: Any) -> str:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return "—"
    return f"{round(float(value) * 100, 2):g}%"


def privacy_evaluation_summary(
    db: Session | None,
    generated_dataset_id: str | None,
    generated_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a factual privacy section from the stored evaluation report, if one exists."""
    metadata = _dict(generated_metadata)
    stored_report: dict[str, Any] | None = None
    if db is not None and generated_dataset_id:
        row = db.scalar(
            select(SynthMedEvaluationReport).where(
                SynthMedEvaluationReport.generated_dataset_id == generated_dataset_id,
                SynthMedEvaluationReport.report_type == "privacy",
            )
        )
        if row is not None and isinstance(row.report_json, dict):
            stored_report = row.report_json

    performed = stored_report is not None
    source_aligned_warning = _text(
        metadata.get("privacyEvaluationWarning"),
        "Strict source-aligned generation retains substantial source information and is not anonymous; "
        "no differential privacy mechanism is applied.",
    )
    base: dict[str, Any] = {
        "differentialPrivacyImplemented": False,
        "differentialPrivacyStatus": NO_DIFFERENTIAL_PRIVACY,
        "privacyEvaluationPerformed": performed,
        "status": "Evaluated — heuristic screening" if performed else "Not evaluated",
        "headline": (
            "Heuristic screening performed; not a formal privacy guarantee."
            if performed
            else PRIVACY_NOT_EVALUATED
        ),
        "sourceAlignedWarning": source_aligned_warning,
        "membershipInferenceEvaluated": False,
        "attributeInferenceEvaluated": False,
        "method": None,
        "exactOverlapRecords": None,
        "exactOverlapPercentage": None,
        "syntheticDuplicateRecords": None,
        "realDuplicateRecords": None,
        "nearestNeighbourDistance": None,
        "newRowSynthesisScore": None,
        "newRowSynthesisError": None,
        "riskyColumns": {"identifiers": [], "quasiIdentifiers": []},
        "warnings": [],
        "limitations": [NO_DIFFERENTIAL_PRIVACY, "Generated records are not described as anonymous."],
        "note": (
            "No membership-inference or attribute-inference evaluation was performed. "
            "Passed is not reported unless supported by a formal privacy evaluation."
        ),
    }
    if not stored_report:
        base["warnings"] = [PRIVACY_NOT_EVALUATED, source_aligned_warning]
        return json_safe(base)

    base.update(
        {
            "method": _text(stored_report.get("method")),
            "exactOverlapRecords": stored_report.get("exactOverlapRecords"),
            "exactOverlapPercentage": stored_report.get("exactOverlapPercentage"),
            "syntheticDuplicateRecords": stored_report.get("syntheticDuplicateRecords"),
            "realDuplicateRecords": stored_report.get("realDuplicateRecords"),
            "nearestNeighbourDistance": _dict(stored_report.get("nearestNeighbourDistance")) or None,
            "newRowSynthesisScore": stored_report.get("newRowSynthesisScore"),
            "newRowSynthesisError": _text(stored_report.get("newRowSynthesisError")) or None,
            "riskyColumns": _dict(stored_report.get("riskyColumns")),
            "warnings": [str(item) for item in _list(stored_report.get("warnings"))],
            "limitations": [str(item) for item in _list(stored_report.get("limitations"))],
        }
    )
    if base["newRowSynthesisScore"] is None and base["newRowSynthesisError"]:
        base["headline"] = (
            "Heuristic screening performed (NewRowSynthesis unavailable); not a formal privacy guarantee."
        )
    if source_aligned_warning and source_aligned_warning not in base["warnings"]:
        base["warnings"].append(source_aligned_warning)
    if NO_DIFFERENTIAL_PRIVACY not in base["limitations"]:
        base["limitations"].append(NO_DIFFERENTIAL_PRIVACY)
    return json_safe(base)


def clinical_validation_summary(
    clinical: dict[str, Any] | None,
    generated_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Add status distinctions, required columns and warning details without changing check counts."""
    source_clinical = _dict(clinical)
    metadata = _dict(generated_metadata)
    source_summary = _dict(source_clinical.get("sourceCheckSummary"))
    synthetic_summary = _dict(source_clinical.get("syntheticCheckSummary"))
    source_validation = _dict(source_clinical.get("sourceValidation"))
    schema_validation = _dict(source_clinical.get("schemaValidation") or metadata.get("schemaValidation"))

    details: list[dict[str, Any]] = []
    source_checks = _list(source_summary.get("checks"))
    synthetic_checks = _list(synthetic_summary.get("checks"))
    validation_checks = _list(source_validation.get("relationshipChecks")) + _list(
        _dict(source_validation.get("diseaseChecks")).get("checks")
    )
    validation_by_name = {
        str(item.get("name")): _dict(item)
        for item in validation_checks
        if isinstance(item, dict) and item.get("name")
    }

    seen: set[str] = set()
    for check in source_checks:
        if not isinstance(check, dict):
            continue
        name = str(check.get("name") or "clinical rule")
        if name in seen:
            continue
        seen.add(name)
        rule_info = validation_by_name.get(name, {})
        status = str(check.get("status") or "Not evaluated")
        reason = _text(check.get("reason")) or _text(rule_info.get("reason"))
        details.append(
            {
                "name": name,
                "status": status,
                "requiredColumns": CLINICAL_RULE_REQUIRED_COLUMNS.get(name, []),
                "rule": _text(rule_info.get("rule")) or _text(_dict(metadata.get("clinicalValidation")).get("method")),
                "reason": reason,
                "failedRecords": check.get("failedRecords"),
            }
        )
    for check in synthetic_checks:
        if not isinstance(check, dict):
            continue
        name = str(check.get("name") or "clinical rule")
        if name in seen:
            continue
        seen.add(name)
        rule_info = validation_by_name.get(name, {})
        details.append(
            {
                "name": name,
                "status": str(check.get("status") or "Not evaluated"),
                "requiredColumns": CLINICAL_RULE_REQUIRED_COLUMNS.get(name, []),
                "rule": _text(rule_info.get("rule")),
                "reason": _text(check.get("reason")) or _text(rule_info.get("reason")),
                "failedRecords": check.get("failedRecords"),
            }
        )

    warning_explanations = [
        str(item)
        for item in (
            _list(source_summary.get("warningExplanations"))
            or _list(source_validation.get("warnings"))
        )
    ]
    warning_details = [
        {
            "status": "Warning",
            "message": _text(item).rstrip(".") + ".",
            "requiredColumns": CLINICAL_RULE_REQUIRED_COLUMNS.get(str(item).split(":")[0].strip(), []),
        }
        for item in warning_explanations
    ]
    clinical_assessed = bool(
        source_clinical.get("clinicalValidityAssessed")
        or source_summary.get("clinicalValidityAssessed")
        or synthetic_summary.get("clinicalValidityAssessed")
    )
    evaluated = int(source_summary.get("evaluatedChecks") or 0) + int(synthetic_summary.get("evaluatedChecks") or 0)
    if evaluated == 0:
        clinical_assessed = False

    return json_safe(
        {
            "clinicalValidityAssessed": clinical_assessed,
            "status": "Documented rules screened" if clinical_assessed else "Not assessed",
            "assessmentNote": "" if clinical_assessed else CLINICAL_NOT_ASSESSED,
            "passedChecks": int(source_summary.get("passedChecks") or 0),
            "failedChecks": int(source_summary.get("failedChecks") or 0),
            "warningChecks": len(warning_details),
            "notEvaluatedChecks": int(source_summary.get("notEvaluatedChecks") or 0),
            "syntheticPassedChecks": int(synthetic_summary.get("passedChecks") or 0),
            "syntheticFailedChecks": int(synthetic_summary.get("failedChecks") or 0),
            "syntheticWarningChecks": len(_list(synthetic_summary.get("warningExplanations"))),
            "syntheticNotEvaluatedChecks": int(synthetic_summary.get("notEvaluatedChecks") or 0),
            "checkDetails": details,
            "warnings": warning_details,
            "schemaValidationPassed": bool(schema_validation.get("passed")),
            "schemaValidationNote": (
                "Structural schema validation only; a passed schema does not establish clinical validity."
            ),
            "structuralValidationDistinction": (
                "Generation-stage preservation and schema checks are structural/data-quality checks, "
                "not clinical validity assessments."
            ),
            "limitations": [str(item) for item in _list(source_clinical.get("limitations"))],
        }
    )


def _profile_columns(profile: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(item.get("originalName")): _dict(item)
        for item in _list(profile.get("columns"))
        if isinstance(item, dict) and item.get("originalName")
    }


def column_classification_summary(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Describe detected type, semantic category, confidence and approval for every compared/excluded column."""
    clinical = _dict(report.get("clinical"))
    metadata = _dict(report.get("generatedMetadata"))
    summary = _dict(report.get("summary"))
    source_profile = _dict(clinical.get("sourceMedicalProfile"))
    synthetic_profile = _dict(clinical.get("syntheticMedicalProfile"))
    source_columns = _profile_columns(source_profile)
    synthetic_columns = _profile_columns(synthetic_profile)
    schema_validation = _dict(clinical.get("schemaValidation") or metadata.get("schemaValidation"))
    approved = set(_list(schema_validation.get("approvedColumns")) or _list(metadata.get("approvedOutputColumns")))
    skipped = {
        str(item.get("column")): _text(item.get("reason"))
        for item in _list(summary.get("skippedColumns"))
        if isinstance(item, dict)
    }
    compared = set(_list(summary.get("comparedColumns")))
    compared_metrics = {
        str(item.get("name")): _dict(item)
        for item in _list(report.get("columns"))
        if isinstance(item, dict)
    }

    entries: list[dict[str, Any]] = []
    all_names = list(dict.fromkeys([*compared, *_list(summary.get("onlySourceColumns")), *_list(summary.get("onlySyntheticColumns")), *skipped]))
    for name in all_names:
        source_col = source_columns.get(name, {})
        synthetic_col = synthetic_columns.get(name, {})
        metric = compared_metrics.get(name, {})
        role = _text(source_col.get("role") or synthetic_col.get("role"), "Unclassified")
        confidence = _text(
            source_col.get("mappingConfidence") or synthetic_col.get("mappingConfidence"),
            "Not available",
        )
        mapping_reason = _text(source_col.get("mappingReason") or synthetic_col.get("mappingReason"))
        data_type = _text(source_col.get("dataType") or synthetic_col.get("dataType"), "not detected")
        detected_kind = _text(metric.get("sourceKind") or source_col.get("kind") or synthetic_col.get("kind"), "unknown")
        approved_for_output = bool(
            (source_col or synthetic_col).get("approvedForOutput", name in approved)
        )
        requires_review = (
            role == "Unclassified"
            or confidence.lower() == "low"
            or "unrecognised" in mapping_reason.lower()
            or bool(source_col.get("requiresUnitConfirmation") or synthetic_col.get("requiresUnitConfirmation"))
        )
        only_source = set(_list(summary.get("onlySourceColumns")))
        only_synthetic = set(_list(summary.get("onlySyntheticColumns")))
        if name in skipped:
            comparison_status = "Skipped"
            exclusion_reason = skipped[name]
        elif name in only_source:
            comparison_status = "Excluded from comparison"
            exclusion_reason = "Present only in the original dataset."
        elif name in only_synthetic:
            comparison_status = "Excluded from comparison"
            exclusion_reason = "Present only in the synthetic dataset."
        elif name not in compared:
            comparison_status = "Excluded from comparison"
            exclusion_reason = "Not in the approved shared comparison set."
        else:
            comparison_status = "Compared" if metric.get("similarity") is not None else "Compared (no distance)"
            exclusion_reason = ""

        entries.append(
            {
                "column": name,
                "dataType": data_type,
                "detectedKind": detected_kind,
                "semanticCategory": role,
                "standardisedName": _text(source_col.get("standardisedName") or synthetic_col.get("standardisedName"), name),
                "classificationConfidence": confidence,
                "classificationReason": mapping_reason,
                "classificationSource": (
                    "Automatic" if confidence.lower() in {"high", "medium"} and role != "Unclassified"
                    else "Automatic classification unclassified or low confidence"
                ),
                "approvedForOutput": approved_for_output,
                "approvalSource": (
                    "Manually approved (existing generation schema)"
                    if approved_for_output and requires_review
                    else ("Automatically approved" if approved_for_output else "Not approved for output")
                ),
                "approvedForComparison": name in compared,
                "comparisonStatus": comparison_status,
                "excluded": comparison_status != "Compared",
                "exclusionReason": exclusion_reason,
                "requiresResearcherReview": requires_review,
                "reviewNote": REQUIRES_REVIEW if requires_review else "",
            }
        )
    for name in _list(_dict(source_profile.get("medicalFilter")).get("excludedColumnNames")):
        if any(item["column"] == name for item in entries):
            continue
        entries.append(
            {
                "column": str(name),
                "dataType": "not detected",
                "detectedKind": "excluded identifier",
                "semanticCategory": "Excluded identifier",
                "standardisedName": str(name),
                "classificationConfidence": "High",
                "classificationReason": "Excluded by the source medical filter (identifier/administrative field).",
                "classificationSource": "Automatic",
                "approvedForOutput": False,
                "approvalSource": "Not approved for output",
                "approvedForComparison": False,
                "comparisonStatus": "Excluded at generation",
                "excluded": True,
                "exclusionReason": "Excluded by the source medical filter before generation.",
                "requiresResearcherReview": False,
                "reviewNote": "",
            }
        )
    return json_safe(entries)


def enrich_comparison_report(
    db: Session | None,
    report: dict[str, Any],
    generated_dataset_id: str | None,
    *,
    comparison_id: str = "",
    comparison_name: str = "",
    created_at: str = "",
) -> dict[str, Any]:
    """Return a derived reporting view with privacy, clinical and classification detail.

    The input report is never mutated; stored comparison history remains untouched.
    """
    enriched = copy.deepcopy(report)
    metadata = _dict(enriched.get("generatedMetadata"))
    if comparison_id:
        enriched["comparisonId"] = comparison_id
    if comparison_name:
        enriched["comparisonName"] = comparison_name
    if created_at:
        enriched["createdAt"] = created_at
    enriched["generationStatus"] = _text(metadata.get("status"), "Completed")
    enriched["generationMethod"] = _text(metadata.get("generationStrategyLabel") or metadata.get("generationMode"))
    enriched["generationProfile"] = _text(
        _dict(enriched.get("clinical")).get("generationProfile") or metadata.get("generationProfile"),
        "Standard",
    )
    enriched["privacy"] = privacy_evaluation_summary(db, generated_dataset_id, metadata)
    enriched["clinicalValidation"] = clinical_validation_summary(_dict(enriched.get("clinical")), metadata)
    enriched["columnClassification"] = column_classification_summary(enriched)
    enriched["methodology"] = METHODOLOGY_NOTES
    enriched["methodology"]["interpretation"] = enriched.get("limitations") or []
    return enriched


def comparison_pdf_lines(report: dict[str, Any]) -> list[str]:
    """Render the same essential information as the dashboard into printable PDF lines."""
    summary = _dict(report.get("summary"))
    privacy = _dict(report.get("privacy"))
    clinical = _dict(report.get("clinicalValidation"))
    normalization = _dict(report.get("comparisonNormalization"))
    methodology = _dict(report.get("methodology"))
    metadata = _dict(report.get("generatedMetadata"))
    lines: list[str] = [
        "SynthMed Comparison Report",
        f"Comparison: {_text(report.get('comparisonName'), 'Stored comparison')}",
        f"Comparison ID: {_text(report.get('comparisonId'))}",
        f"Created: {_text(report.get('createdAt'))}",
        f"Original dataset: {_text(report.get('sourceName'))}",
        f"Synthetic dataset: {_text(report.get('generatedName'))}",
        f"Generation method: {_text(report.get('generationMethod') or metadata.get('generationStrategy'))}",
        f"Generation profile: {_text(report.get('generationProfile'), 'Standard')}",
        f"Generation status: {_text(report.get('generationStatus'), 'Completed')}",
        "",
        "A. COMPARISON OVERVIEW",
        f"Normalized overall similarity: {_format_percent(summary.get('overallSimilarity'))}",
        f"Raw unnormalized similarity: {_format_percent(summary.get('rawOverallSimilarity'))}",
        f"Original rows: {_format_number(summary.get('sourceRows'))} | Synthetic rows: {_format_number(summary.get('syntheticRows'))} | Delta: {_format_number(summary.get('rowDifference'))}",
        f"Compared columns: {_format_number(summary.get('comparedColumnCount'))} | Evaluated: {_format_number(summary.get('evaluatedColumnCount'))} | Skipped: {len(_list(summary.get('skippedColumns')))}",
        f"Missingness difference (mean absolute percentage points): {_format_number(summary.get('missingnessDeltaPercentage'))}",
        "Normalized similarity is distribution similarity after documented representation normalization; it is not record-level identity.",
        "Raw similarity compares the stored representations without alignment; neither score is a clinical or privacy guarantee.",
        "",
        "B. CLINICAL VALIDATION",
        f"Clinical validity assessed: {'yes' if clinical.get('clinicalValidityAssessed') else 'no'}",
        f"Status: {_text(clinical.get('status'), 'Not assessed')}",
        f"Passed: {_format_number(clinical.get('passedChecks'), '0')} | Failed: {_format_number(clinical.get('failedChecks'), '0')} | Warning: {_format_number(clinical.get('warningChecks'), '0')} | Not evaluated: {_format_number(clinical.get('notEvaluatedChecks'), '0')}",
        f"Structural schema validation passed: {'yes' if clinical.get('schemaValidationPassed') else 'no'} ({_text(clinical.get('schemaValidationNote'))})",
        "Checks and required columns:",
    ]
    if _list(clinical.get("checkDetails")):
        for check in _list(clinical.get("checkDetails")):
            required = ", ".join(_list(check.get("requiredColumns"))) or "not documented"
            lines.append(
                f"  {_text(check.get('name'))}: {_text(check.get('status'))} | Required columns: {required}"
                + (f" | Reason: {_text(check.get('reason'))}" if check.get("reason") else "")
            )
    else:
        lines.append("  No configured clinical rules recorded.")
    if _list(clinical.get("warnings")):
        lines.append("Warnings:")
        for warning in _list(clinical.get("warnings")):
            lines.append(f"  {_text(warning.get('status'), 'Warning')}: {_text(warning.get('message'))}")
    if _text(clinical.get("assessmentNote")):
        lines.append(_text(clinical.get("assessmentNote")))
    for limitation in _list(clinical.get("limitations")):
        lines.append(f"Clinical limitation: {limitation}")

    nn = _dict(privacy.get("nearestNeighbourDistance"))
    lines.extend(
        [
            "",
            "C. PRIVACY EVALUATION",
            f"Differential privacy implemented: {'yes' if privacy.get('differentialPrivacyImplemented') else 'no'} — {_text(privacy.get('differentialPrivacyStatus'))}",
            f"Privacy evaluation performed: {'yes' if privacy.get('privacyEvaluationPerformed') else 'no'} | Status: {_text(privacy.get('status'))}",
            f"Headline: {_text(privacy.get('headline'))}",
            "Membership-inference evaluated: no | Attribute-inference evaluated: no",
            f"Source-aligned warning: {_text(privacy.get('sourceAlignedWarning'))}",
        ]
    )
    if privacy.get("privacyEvaluationPerformed"):
        lines.extend(
            [
                f"Privacy method: {_text(privacy.get('method'))}",
                f"Exact overlap records: {_format_number(privacy.get('exactOverlapRecords'))} ({_format_number(privacy.get('exactOverlapPercentage'))}%)",
                f"Synthetic duplicate records: {_format_number(privacy.get('syntheticDuplicateRecords'))} | Source duplicate records: {_format_number(privacy.get('realDuplicateRecords'))}",
                f"Nearest-neighbour: threshold {_format_number(nn.get('threshold'))} | suspicious records {_format_number(nn.get('suspiciousRecords'))} | median {_format_number(nn.get('median'))}",
                f"NewRowSynthesis score: {_format_number(privacy.get('newRowSynthesisScore'))}"
                + (f" (error: {_text(privacy.get('newRowSynthesisError'))})" if privacy.get("newRowSynthesisError") else ""),
                f"Risky columns: identifiers={', '.join(_list(_dict(privacy.get('riskyColumns')).get('identifiers'))) or 'none'}; quasi-identifiers={', '.join(_list(_dict(privacy.get('riskyColumns')).get('quasiIdentifiers'))) or 'none'}",
            ]
        )
    for warning in _list(privacy.get("warnings")):
        lines.append(f"Privacy warning: {warning}")
    for limitation in _list(privacy.get("limitations")):
        lines.append(f"Privacy limitation: {limitation}")

    lines.extend(["", "D. NORMALIZATION AND MISSINGNESS"])
    lines.append(f"Normalization applied: {'yes' if normalization.get('applied') else 'no'}")
    lines.append(f"Overall formula: {_text(normalization.get('overallFormula'))}")
    if _text(normalization.get("intervalInclusivity")):
        lines.append(f"Interval inclusivity: {_text(normalization.get('intervalInclusivity'))}")
    if _text(normalization.get("ordinalPolicy")):
        lines.append(f"Ordinal policy: {_text(normalization.get('ordinalPolicy'))}")
    for name, rule in sorted(_dict(normalization.get("columns")).items()):
        rule_dict = _dict(rule)
        lines.append(
            f"  {name}: {_text(rule_dict.get('type'), 'normalization')} | mapped={_format_number(rule_dict.get('mappedValues'))} "
            f"unmapped={_format_number(rule_dict.get('unmappedValues'))} missing={_format_number(rule_dict.get('missingValues'))} | "
            f"{_text(rule_dict.get('rule') or rule_dict.get('reason'))}"
        )
        if rule_dict.get("caveat"):
            lines.append(f"    Caveat: {_text(rule_dict.get('caveat'))}")
    for skipped in _list(summary.get("skippedColumns")):
        lines.append(f"  Skipped: {_text(skipped.get('column'))} — {_text(skipped.get('reason'))}")
    for name in _list(summary.get("onlySourceColumns")):
        lines.append(f"  Original-only: {name}")
    for name in _list(summary.get("onlySyntheticColumns")):
        lines.append(f"  Synthetic-only: {name}")

    lines.extend(["", "E. COLUMN-LEVEL EVALUATION AND CLASSIFICATION"])
    for column in _list(report.get("columns")):
        lines.append(
            f"  {_text(column.get('name'))}: {_text(column.get('sourceKind'))} | "
            f"similarity={_format_percent(column.get('similarity'))} | raw={_format_percent(column.get('rawSimilarity'))} | "
            f"metric={_text(column.get('metric'))}"
        )
        lines.append(
            f"    Missing original/synthetic: {_format_number(column.get('sourceMissingPercentage'))}% / "
            f"{_format_number(column.get('syntheticMissingPercentage'))}% | "
            f"unique original/raw synthetic/normalized synthetic: {_format_number(column.get('sourceUniqueCount'))}/"
            f"{_format_number(column.get('syntheticUniqueCount'))}/{_format_number(column.get('normalizedSyntheticUniqueCount'))}"
        )
    for entry in _list(report.get("columnClassification")):
        lines.append(
            f"  Classification {_text(entry.get('column'))}: type={_text(entry.get('dataType'))}, kind={_text(entry.get('detectedKind'))}, "
            f"category={_text(entry.get('semanticCategory'))}, confidence={_text(entry.get('classificationConfidence'))}, "
            f"source={_text(entry.get('classificationSource'))}, approvedForOutput={'yes' if entry.get('approvedForOutput') else 'no'} "
            f"({_text(entry.get('approvalSource'))}), status={_text(entry.get('comparisonStatus'))}"
            + (f", reason={_text(entry.get('exclusionReason'))}" if entry.get("exclusionReason") else "")
            + (f", {REQUIRES_REVIEW}" if entry.get("requiresResearcherReview") else "")
        )

    lines.extend(["", "F. METHODOLOGY AND LIMITATIONS"])
    for key in ("similarityMeasure", "normalizationEffect", "clinicalValidationScope", "privacyEvaluationScope", "cannotConclude"):
        if methodology.get(key):
            lines.append(f"  {key}: {methodology[key]}")
    for limitation in _list(report.get("limitations")):
        lines.append(f"  Limitation: {limitation}")
    return [str(line) for line in lines]


def _pdf_escape(text: str) -> bytes:
    replacements = {
        "\u2014": "-",
        "\u2013": "-",
        "\u2192": "->",
        "\u00b7": "-",
        "\u2022": "-",
        "\u00a0": " ",
        "\u2212": "-",
    }
    cleaned = str(text)
    for src, dst in replacements.items():
        cleaned = cleaned.replace(src, dst)
    cleaned = str(text).encode("latin-1", errors="replace").decode("latin-1")
    cleaned = "".join(ch if ch == "\t" or ord(ch) >= 32 else "?" for ch in cleaned)
    cleaned = cleaned.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return cleaned.encode("latin-1")


def build_comparison_report_pdf(report: dict[str, Any], *, lines_per_page: int = 52) -> bytes:
    """Dependency-free PDF 1.4 writer matching the project's existing report exports."""
    lines = comparison_pdf_lines(report)
    pages = [lines[index : index + lines_per_page] for index in range(0, len(lines), lines_per_page)] or [[""]]
    font_number = 3
    first_content_number = 4
    page_numbers = [first_content_number + 2 * index for index in range(len(pages))]
    kids = " ".join(f"{number} 0 R" for number in page_numbers)
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode("ascii"),
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    }
    for index, page_lines in enumerate(pages):
        content_number = first_content_number + 2 * index
        page_number = content_number + 1
        stream_lines = [b"BT /F1 9 Tf 36 760 Td 12 TL"]
        for line_index, line in enumerate(page_lines):
            escaped = _pdf_escape(line[:140])
            if line_index == 0:
                stream_lines.append(b"(" + escaped + b") Tj")
            else:
                stream_lines.append(b"T* (" + escaped + b") Tj")
        stream_lines.append(b"ET")
        content = b"\n".join(stream_lines)
        objects[content_number] = (
            b"<< /Length " + str(len(content)).encode("ascii") + b" >>\nstream\n" + content + b"\nendstream"
        )
        objects[page_number] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_number} 0 R >> >> /Contents {content_number} 0 R >>"
        ).encode("ascii")
    out = bytearray(b"%PDF-1.4\n")
    offsets: dict[int, int] = {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out.extend(f"{number} 0 obj\n".encode("ascii"))
        out.extend(objects[number])
        out.extend(b"\nendobj\n")
    xref_offset = len(out)
    size = max(objects) + 1
    out.extend(f"xref\n0 {size}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for number in range(1, size):
        out.extend(f"{offsets[number]:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def pdf_text_lines(pdf_bytes: bytes) -> list[str]:
    """Extract plain text lines from generated PDF content streams (used by tests)."""
    text = pdf_bytes.decode("latin-1", errors="replace")
    lines: list[str] = []
    for stream in text.split("stream\n")[1:]:
        body = stream.split("\nendstream", 1)[0]
        for raw in body.splitlines():
            if raw.startswith("(") or raw.startswith("T* ("):
                start = raw.find("(")
                end = raw.rfind(")")
                if start >= 0 and end > start:
                    lines.append(raw[start + 1 : end].replace("\\(", "(").replace("\\)", ")").replace("\\\\", "\\"))
    return lines
