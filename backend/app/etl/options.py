from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from app.etl.missing_values import STRATEGY_LABELS, MissingValueConfig

PRESERVATION_POLICY = (
    "All original columns and rows are preserved by default. Recognised missing values are standardised "
    "and retained. Medical-only column selection, missing-value imputation/deletion and exact duplicate-row "
    "removal are opt-in."
)


@dataclass(frozen=True)
class EtlOptions:
    medical_only: bool = False
    remove_duplicates: bool = False
    deduplicate_columns: list[str] = field(default_factory=list)
    drop_empty_columns: bool = False
    missing_values: MissingValueConfig = field(default_factory=MissingValueConfig)

    def as_dict(self) -> dict[str, Any]:
        mode = "medical_only" if self.medical_only else "preserve_all_columns"
        return {
            "medicalOnly": self.medical_only,
            "removeDuplicates": self.remove_duplicates,
            "deduplicateColumns": list(self.deduplicate_columns),
            "dropEmptyColumns": self.drop_empty_columns,
            "missingValues": self.missing_values.as_dict(),
            "missingValueStrategy": self.missing_values.strategy,
            "missingValueStrategyLabel": STRATEGY_LABELS[self.missing_values.strategy],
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
