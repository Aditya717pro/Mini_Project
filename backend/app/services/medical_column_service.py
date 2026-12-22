from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from app.etl.transform import COMMON_SCHEMA
from app.synthmed.services.medical_schema_service import (
    DEMOGRAPHIC_ALIASES,
    DISEASE_ALIASES,
    MEASUREMENTS,
)

RETAINED_CATEGORIES = {"age", "gender", "medical_detail", "medical_measurement", "other_tabular"}
EXCLUDED_CATEGORIES = {
    "personal_identifier",
    "location",
    "institution",
    "family_contact",
    "date_of_birth",
    "administrative",
    "non_medical",
    "internal_review",
}

DOB_PATTERN = re.compile(
    r"(^|[^a-z])(dob|birthdate|birth_date|birthday|date_of_birth|born_on|birth)([^a-z]|$)"
)
REFERENCE_DATE_PATTERN = re.compile(
    r"(^|[^a-z])(assessment_date|collection_date|encounter_date|visit_date|admission_date|record_date|"
    r"observation_date|measurement_date|reference_date|index_date|date)([^a-z]|$)"
)
PERSONAL_ID_PATTERN = re.compile(
    r"(^|[^a-z])(patient_id|patientid|subject_id|subjectid|participant_id|participantid|record_id|recordid|"
    r"case_id|caseid|member_id|memberid|user_id|userid|medical_record|medicalrecord|mrn|nhs|ssn|uuid|guid|"
    r"passport|license|licence|national_id|aadhaar|ic_number|insurance_id|policy_id)([^a-z]|$)"
)
NAME_PATTERN = re.compile(
    r"(^|[^a-z])(full_name|fullname|first_name|firstname|last_name|lastname|surname|patient_name|name)([^a-z]|$)"
)
CONTACT_PATTERN = re.compile(
    r"(^|[^a-z])(email|e_mail|phone|mobile|telephone|fax|contact_number|contactno)([^a-z]|$)"
)
FAMILY_PATTERN = re.compile(
    r"(^|[^a-z])(father|mother|parent|guardian|spouse|husband|wife|child|sibling|brother|sister|"
    r"next_of_kin|emergency_contact|relative|family|contact_person|dependent)([^a-z]|$)"
)
INSTITUTION_PATTERN = re.compile(
    r"(^|[^a-z])(hospital|clinic|doctor|physician|nurse|department|ward|provider|site|centre|center|"
    r"laboratory|lab_name|school|college|employer)([^a-z]|$)"
)
LOCATION_PATTERN = re.compile(
    r"(^|[^a-z])(address|street|road|lane|landmark|house|housenumber|building|flat|apartment|plot|door|"
    r"city|district|state|county|country|region|geography|location|postcode|zip|zipcode|pincode|village|"
    r"town|latitude|longitude|geo)([^a-z]|$)"
)
ADMIN_PATTERN = re.compile(
    r"(^|[^a-z])(visit|encounter|admission|discharge|appointment|registration|insurance|billing|account|"
    r"payment|claim|invoice|policy|consent|ethics|authorisation|authorization|approval|status|timestamp|"
    r"created_at|updated_at|deleted_at|source|filename|file_name|batch|import|upload|download|sequence|"
    r"queue|job|version|report|form|questionnaire|survey|notes?|comments?)([^a-z]|$)"
)
INTERNAL_PATTERN = re.compile(
    r"(^|[^a-z])(review|reviewer|audit|qc|quality|validation|flag|internal|private|secret|hash|token|"
    r"original__|_source_row_number|_duplicate_record|_validation_flags|row_id|index)([^a-z]|$)"
)
DATE_PATTERN = re.compile(r"(^|[^a-z])(date|time|year|month|day|week|timestamp)([^a-z]|$)")
AGE_PATTERN = re.compile(r"(^|[^a-z])(age|age_years|ageyrs|age_year|patient_age)([^a-z]|$)")
GENDER_PATTERN = re.compile(r"(^|[^a-z])(gender|sex|sex_at_birth|gender_identity)([^a-z]|$)")
MEDICAL_DETAIL_PATTERN = re.compile(
    r"(^|[^a-z])(disease|diagnosis|diagnoses|condition|disorder|syndrome|infection|symptom|sign|finding|"
    r"severity|stage|grade|risk_level|disease_level|outcome|target|label|history|comorbidity|allergy|"
    r"medication|treatment|therapy|procedure|immunisation|immunization|vaccine|pregnan|gestation|trimester|"
    r"glucose_context|measurement_context|fasting_status|pain|fever|cough|bleeding|rash|vomit|diarrhea|"
    r"diarrhoea|anaemia|anemia|asthma|diabetes|cancer|tumour|tumor|bp|blood_pressure|heart_rate|pulse|"
    r"temperature|oxygen|saturation|respiratory|respiration|cholesterol|haemoglobin|hemoglobin|creatinine|"
    r"bmi|height|weight|circumference|measurement|value|level|count|score|scale|index)([^a-z]|$)"
)
MEASUREMENT_NAME_KEYS = {
    "".join(character for character in str(name).lower() if character.isalnum())
    for definition in MEASUREMENTS
    for name in definition.all_names
}
UNIT_SUFFIX_KEYS = {
    "mgdl",
    "mmoll",
    "mmhg",
    "bpm",
    "c",
    "f",
    "kgm2",
    "gdl",
    "gl",
    "breathsmin",
    "umoll",
    "cm",
    "kg",
    "percent",
    "pct",
    "ratio",
}
ALIAS_KEYS = {
    "".join(character for character in str(alias).lower() if character.isalnum())
    for groups in (DEMOGRAPHIC_ALIASES, DISEASE_ALIASES)
    for aliases in groups.values()
    for alias in aliases
}
EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
PHONE_PATTERN = re.compile(r"(?:\+?\d[\d\s().-]{6,}\d)")
LONG_ID_PATTERN = re.compile(r"^(?:[A-Z]{1,4}[-_]?\d{4,}|\d{7,})$")
REFERENCE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%m/%d/%Y", "%Y-%m-%d %H:%M:%S")


@dataclass(frozen=True)
class MedicalColumnDecision:
    source: str
    output: str
    category: str
    reason: str
    approved: bool
    common_target: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class MedicalFilterResult:
    frame: pd.DataFrame
    decisions: list[MedicalColumnDecision]
    summary: dict[str, Any]
    mapping: dict[str, str | None]
    output_columns: list[str]

    @property
    def retained_columns(self) -> list[str]:
        return [decision.source for decision in self.decisions if decision.approved]

    @property
    def excluded_columns(self) -> list[str]:
        return [decision.source for decision in self.decisions if not decision.approved]


def normalise_name(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value).lower()).strip("_")


def compact_name(value: Any) -> str:
    return "".join(character for character in str(value).lower() if character.isalnum())


def _measurement_with_unit(name: Any) -> str | None:
    compact = compact_name(name)
    for definition in MEASUREMENTS:
        for alias in definition.all_names:
            alias_key = compact_name(alias)
            if compact == alias_key:
                return definition.canonical
            if compact.startswith(alias_key) and compact[len(alias_key) :] in UNIT_SUFFIX_KEYS:
                return definition.canonical
    return None


def _key(value: Any) -> str:
    return f"_{normalise_name(value)}_"


def classify_column_name(name: str) -> tuple[str, str]:
    key = _key(name)
    compact = compact_name(name)
    if DOB_PATTERN.search(key) or compact in {"dob", "dateofbirth", "birthdate", "birthday", "bornon"}:
        return "date_of_birth", "Date of birth is excluded; derive age only with a reliable reference date."
    if FAMILY_PATTERN.search(key):
        return "family_contact", "Family or emergency-contact detail is not a medical measurement."
    if CONTACT_PATTERN.search(key):
        return "personal_identifier", "Contact detail is a direct identifier."
    if NAME_PATTERN.search(key):
        return "personal_identifier", "Personal name is a direct identifier."
    if PERSONAL_ID_PATTERN.search(key) or compact.endswith("id") and compact not in {"valid", "void"}:
        return "personal_identifier", "Identifier-style column name."
    if INSTITUTION_PATTERN.search(key):
        return "institution", "Institution, provider or site detail is not a medical measurement."
    if LOCATION_PATTERN.search(key):
        return "location", "Location or geography is not a medical measurement."
    if INTERNAL_PATTERN.search(key):
        return "internal_review", "Internal review, audit or operational metadata is excluded."
    if ADMIN_PATTERN.search(key):
        return "administrative", "Administrative encounter or record metadata is excluded."
    if DATE_PATTERN.search(key):
        return "administrative", "Date or time columns are excluded unless used to derive age from DOB."
    if AGE_PATTERN.search(key):
        return "age", "Recognised age alias."
    if GENDER_PATTERN.search(key):
        return "gender", "Recognised sex or gender alias."
    if compact in ALIAS_KEYS:
        if compact in {"age", "ages", "ageyears", "ageyear", "patientage"}:
            return "age", "Recognised age alias."
        if compact in {"gender", "sex", "sexatbirth", "genderidentity"}:
            return "gender", "Recognised gender alias."
        return "medical_detail", "Recognised disease or severity alias."
    if compact in MEASUREMENT_NAME_KEYS or _measurement_with_unit(name):
        return "medical_measurement", "Recognised clinical measurement alias or unit-bearing measurement name."
    if MEDICAL_DETAIL_PATTERN.search(key):
        return "medical_detail", "Recognised medical detail terminology."
    return "other_tabular", "No reliable PII/administrative signal detected; retained as a non-PII tabular column."


_NUM_RANGE_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*-\s*(-?\d+(?:\.\d+)?)\s*$")
_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_MONTH_RANGE_RE = re.compile(
    r"^\s*(?:(?P<a>\d{1,2})\s*-\s*(?P<bmon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)|"
    r"(?P<amon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\s*-\s*(?P<b>\d{1,2}))\s*$",
    re.IGNORECASE,
)


def _looks_like_numeric_interval(value: str) -> bool:
    text = str(value).strip()
    if not text:
        return False
    match = _NUM_RANGE_RE.match(text)
    if match:
        try:
            low = float(match.group(1))
            high = float(match.group(2))
        except ValueError:
            return False
        return low <= high
    month = _MONTH_RANGE_RE.match(text)
    if not month:
        return False
    if month.group("a") is not None:
        left = int(month.group("a"))
        right = _MONTHS[month.group("bmon").lower()]
    else:
        left = _MONTHS[month.group("amon").lower()]
        right = int(month.group("b"))
    return 0 <= min(left, right) <= 31 and 0 <= max(left, right) <= 31 and left <= right


def _content_reason(series: pd.Series, category: str) -> str | None:
    values = series.dropna().astype(str).str.strip()
    values = values[values != ""]
    if values.empty:
        return None
    sample = values.head(200)
    if sample.str.match(EMAIL_PATTERN).mean() >= 0.1:
        return "email_address_pattern"
    if sample.str.match(PHONE_PATTERN).mean() >= 0.4:
        return "phone_number_pattern"
    if sample.str.match(LONG_ID_PATTERN).mean() >= 0.5:
        return "identifier_like_token_pattern"
    if category in RETAINED_CATEGORIES:
        return None
    interval_share = float(sample.map(_looks_like_numeric_interval).mean())
    if interval_share >= 0.5:
        return None
    parsed = pd.to_datetime(sample, errors="coerce", format="mixed")
    if parsed.notna().mean() >= 0.8:
        return "date_like_values"
    unique_share = sample.nunique() / len(sample)
    if unique_share >= 0.9 and sample.str.len().median() >= 12:
        return "high_cardinality_free_text"
    return None


def _parse_reference(series: pd.Series) -> pd.Series:
    parsed = pd.to_datetime(series, errors="coerce", format="mixed")
    count = int(parsed.notna().sum())
    if count == 0 or count / max(len(parsed), 1) < 0.9:
        return pd.Series(pd.NaT, index=series.index, dtype="datetime64[ns]")
    years = parsed.dt.year
    if bool(((years < 1900) | (years > datetime.now().year + 1)).fillna(True).any()):
        return pd.Series(pd.NaT, index=series.index, dtype="datetime64[ns]")
    return parsed


def _derive_age(
    frame: pd.DataFrame,
    dob_column: str,
    reference_column: str | None,
    reference_date: date | datetime | str | None,
) -> tuple[pd.Series | None, dict[str, Any]]:
    dob = _parse_reference(frame[dob_column])
    if dob.isna().all():
        return None, {"derived": False, "reason": "DOB values are not parseable"}
    if reference_column and reference_column in frame.columns:
        reference = _parse_reference(frame[reference_column])
    elif reference_date is not None:
        try:
            parsed_reference = pd.to_datetime(str(reference_date), errors="raise")
        except Exception:
            return None, {"derived": False, "reason": "Reference date is not parseable"}
        reference = pd.Series(parsed_reference, index=frame.index)
    else:
        return None, {"derived": False, "reason": "No reliable reference date is available"}
    if reference.isna().all() or reference.isna().sum() > 0:
        return None, {"derived": False, "reason": "Reference date is incomplete"}
    delta_days = (reference - dob).dt.days
    if delta_days.isna().any():
        return None, {"derived": False, "reason": "Some DOB values are not parseable"}
    age = np.floor(delta_days / 365.2425).astype("Int64")
    if bool((age < 0).any()) or bool((age > 130).any()):
        return None, {"derived": False, "reason": "Derived age is outside the human age envelope"}
    return pd.Series(age, index=frame.index), {
        "derived": True,
        "source": dob_column,
        "referenceColumn": reference_column,
        "referenceDate": str(reference_date) if reference_date is not None else None,
    }


def _canonical_name(name: str, series: pd.Series, category: str) -> str:
    if category == "age":
        return "Age"
    if category == "gender":
        return "Gender"
    if category in {"medical_detail", "medical_measurement"}:
        compact = compact_name(name)
        for canonical, aliases in DEMOGRAPHIC_ALIASES.items():
            if compact == compact_name(canonical) or any(compact == compact_name(alias) for alias in aliases):
                return canonical
        for canonical, aliases in DISEASE_ALIASES.items():
            if compact == compact_name(canonical) or any(compact == compact_name(alias) for alias in aliases):
                return canonical
        for definition in MEASUREMENTS:
            aliases = {compact_name(alias) for alias in definition.all_names}
            if compact in aliases or compact.startswith(compact_name(definition.canonical)):
                return definition.canonical
    return str(name).strip() or "Unnamed"


def _unique_output(name: str, used: set[str]) -> str:
    candidate = name
    suffix = 2
    while candidate in used:
        candidate = f"{name}_{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


def _common_target(output: str, category: str) -> str | None:
    key = normalise_name(output)
    for target, rule in COMMON_SCHEMA.items():
        aliases = {normalise_name(alias) for alias in rule["aliases"]}
        if key == target or key in aliases:
            if target in {"participant_id", "region", "visit_date"}:
                return None
            return target
    if category == "age":
        return "age_years"
    if category == "gender":
        return "sex_at_birth"
    if category == "medical_detail" and key in {"disease", "diagnosis", "condition", "outcome", "label", "target"}:
        return "label"
    return None


def filter_medical_columns(
    frame: pd.DataFrame,
    *,
    reference_date: date | datetime | str | None = None,
) -> MedicalFilterResult:
    decisions: list[MedicalColumnDecision] = []
    retained: dict[str, pd.Series] = {}
    used_outputs: set[str] = set()
    dob_columns: list[str] = []
    references: list[str] = []

    for column in frame.columns:
        source = str(column)
        key = _key(source)
        compact = compact_name(source)
        if DOB_PATTERN.search(key) or compact in {"dob", "dateofbirth", "birthdate", "birthday", "bornon"}:
            dob_columns.append(source)
            continue
        if REFERENCE_DATE_PATTERN.search(key) and not DOB_PATTERN.search(key):
            references.append(source)

        category, reason = classify_column_name(source)
        content_reason = _content_reason(frame[column], category)
        if content_reason:
            identifying_content = any(token in content_reason for token in ("identifier", "email", "phone"))
            category = "personal_identifier" if identifying_content else "ambiguous"
            reason = f"Excluded by content evidence: {content_reason}."
        approved = category in RETAINED_CATEGORIES
        output = _unique_output(source, used_outputs) if approved else source
        if approved:
            retained[output] = frame[column].copy()
        decisions.append(
            MedicalColumnDecision(
                source=source,
                output=output,
                category=category,
                reason=reason,
                approved=approved,
                common_target=_common_target(output, category) if approved else None,
                evidence={
                    "contentReason": content_reason or "",
                    "standardisedName": _canonical_name(source, frame[column], category) if approved else "",
                },
            )
        )

    derived: dict[str, Any] = {"derived": False, "reason": "No DOB column detected"}
    if any(decision.approved and decision.category == "age" for decision in decisions):
        derived = {"derived": False, "reason": "Age column already present; DOB discarded"}
    for dob_column in (
        dob_columns if not any(decision.approved and decision.category == "age" for decision in decisions) else []
    ):
        reference_column = next((column for column in references if column != dob_column), None)
        age_values, detail = _derive_age(frame, dob_column, reference_column, reference_date)
        derived = {"source": dob_column, **detail}
        if age_values is not None:
            output = _unique_output("Age", used_outputs)
            retained[output] = age_values
            decisions.append(
                MedicalColumnDecision(
                    source=dob_column,
                    output=output,
                    category="age",
                    reason="Age derived from DOB and a reliable reference date.",
                    approved=True,
                    common_target="age_years",
                    evidence={"derivedFromDob": True, **detail},
                )
            )
            break

    output_columns = list(retained.keys())
    result_frame = pd.DataFrame(retained, index=frame.index).copy()
    mapping = {
        decision.source: decision.common_target if decision.approved and decision.common_target else None
        for decision in decisions
    }
    retained_counts: dict[str, int] = {}
    excluded_counts: dict[str, int] = {}
    for decision in decisions:
        counts = retained_counts if decision.approved else excluded_counts
        counts[decision.category] = counts.get(decision.category, 0) + 1
    summary = {
        "columnsIn": int(len(frame.columns)),
        "columnsRetained": int(len(output_columns)),
        "columnsExcluded": int(len(frame.columns) - len(output_columns)),
        "retainedCategories": dict(sorted(retained_counts.items())),
        "excludedCategories": dict(sorted(excluded_counts.items())),
        "retainedColumns": output_columns,
        "excludedColumnNames": [decision.source for decision in decisions if not decision.approved],
        "derivedAge": derived,
        "policy": "Medical measurements, medical details, age and gender are retained. "
        "Identifiers, location, institution, family contact, dates and administrative fields are excluded.",
    }
    return MedicalFilterResult(
        frame=result_frame,
        decisions=decisions,
        summary=summary,
        mapping=mapping,
        output_columns=output_columns,
    )


def _normalise_missing_tokens(frame: pd.DataFrame) -> pd.DataFrame:
    missing_tokens = {"?", "NA", "N/A", "na", "n/a", "null", "NULL", "None", "nan", "NaN", ""}
    return frame.map(
        lambda value: pd.NA if isinstance(value, str) and value.strip() in missing_tokens else value
    )


def read_medical_bytes(
    content: bytes,
    file_format: str,
    *,
    reference_date: date | datetime | str | None = None,
) -> pd.DataFrame:
    fmt = str(file_format).upper()
    buffer = io.BytesIO(content)
    if fmt == "CSV":
        frame = pd.read_csv(buffer, dtype=str, keep_default_na=False)
        frame = _normalise_missing_tokens(frame)
    elif fmt == "XLSX":
        frame = pd.read_excel(buffer, dtype=object)
        frame = _normalise_missing_tokens(frame)
    elif fmt == "JSON":
        frame = pd.read_json(buffer)
        frame = _normalise_missing_tokens(frame)
    else:
        raise ValueError(f"Unsupported format: {file_format}")
    result = filter_medical_columns(frame, reference_date=reference_date)
    if len(result.frame.columns) == 0:
        raise ValueError("No medical columns were detected in the uploaded dataset.")
    return result.frame


def read_medical_frame(
    path: str | Path,
    file_format: str,
    *,
    reference_date: date | datetime | str | None = None,
) -> pd.DataFrame:
    return read_medical_bytes(
        Path(path).read_bytes(),
        file_format,
        reference_date=reference_date,
    )


def serialize_filtered_frame(frame: pd.DataFrame, file_format: str) -> tuple[bytes, str]:
    fmt = str(file_format).upper()
    buffer = io.BytesIO()
    if fmt == "CSV":
        return frame.to_csv(index=False).encode("utf-8"), "text/csv"
    if fmt == "XLSX":
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            frame.to_excel(writer, index=False, sheet_name="medical_data")
        return buffer.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    if fmt == "JSON":
        return (
            frame.to_json(orient="records", date_format="iso").encode("utf-8"),
            "application/json",
        )
    raise ValueError(f"Unsupported format: {file_format}")
