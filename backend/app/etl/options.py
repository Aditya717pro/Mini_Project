from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from app.etl.missing_values import STRATEGY_LABELS, MissingValueConfig

PRESERVATION_POLICY = (
    "Automatic majority-based missing-value handling is applied by default. Columns with more than 50% "
    "valid values are retained and rows with missing/invalid values in those retained columns are removed; "
    "columns with 50% or fewer valid values are removed without deleting rows for them; when no column "
    "exceeds 50% valid values, all columns are kept and rows with empty values are removed instead. The "
    "original uploaded file is immutable; medical-only selection, imputation and exact duplicate-row removal remain "
    "opt-in."
)


@dataclass(frozen=True)
class EtlOptions:
    medical_only: bool = False
    remove_duplicates: bool = False
    deduplicate_columns: list[str] = field(default_factory=list)
    drop_empty_columns: bool = False
    majority_cleanup: bool = True
    missing_values: MissingValueConfig = field(default_factory=MissingValueConfig)

    def as_dict(self) -> dict[str, Any]:
        mode = "medical_only" if self.medical_only else "majority_based_cleanup"
        return {
            "medicalOnly": self.medical_only,
            "removeDuplicates": self.remove_duplicates,
            "deduplicateColumns": list(self.deduplicate_columns),
            "dropEmptyColumns": self.drop_empty_columns,
            "majorityCleanup": self.majority_cleanup,
            "missingValues": self.missing_values.as_dict(),
            "missingValueStrategy": "majority_cleanup" if self.majority_cleanup else self.missing_values.strategy,
            "missingValueStrategyLabel": (
                "Automatic Majority-Based Cleanup"
                if self.majority_cleanup
                else STRATEGY_LABELS[self.missing_values.strategy]
            ),
            "columnSelection": mode,
            "policy": PRESERVATION_POLICY,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> EtlOptions:
        payload = value or {}
        if not isinstance(payload, dict):
            return cls()
        columns = payload.get("deduplicateColumns", payload.get("deduplicate_columns", []))
        if not isinstance(columns, (list, tuple)):
            columns = []
        return cls(
            medical_only=bool(payload.get("medicalOnly", payload.get("medical_only", False))),
            remove_duplicates=bool(
                payload.get("removeDuplicates", payload.get("remove_duplicates", False))
            ),
            deduplicate_columns=[str(column) for column in columns if str(column).strip()],
            drop_empty_columns=bool(
                payload.get("dropEmptyColumns", payload.get("drop_empty_columns", False))
            ),
            majority_cleanup=bool(payload.get("majorityCleanup", True)),
            missing_values=MissingValueConfig.from_dict(
                payload.get("missingValues", payload.get("missing_values", {}))
            ),
        )

    @classmethod
    def from_profile(cls, profile: dict[str, Any] | None) -> EtlOptions:
        return cls.from_dict((profile or {}).get("etlOptions"))


def preservation_summary(frame: pd.DataFrame, options: EtlOptions) -> dict[str, Any]:
    columns = [str(column) for column in frame.columns]
    return {
        "columnsIn": len(columns),
        "columnsRetained": len(columns),
        "columnsExcluded": 0,
        "retainedColumns": columns,
        "excludedColumnNames": [],
        "medicalOnly": options.medical_only,
        "policy": (
            "All original columns are preserved in their original order."
            if not options.medical_only
            else "Medical-only column selection was explicitly requested."
        ),
    }
