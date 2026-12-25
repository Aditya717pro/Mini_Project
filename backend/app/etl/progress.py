from __future__ import annotations

import math
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

MEASUREMENT_WINDOW_SECONDS = 1.5
SMOOTHING_ALPHA = 0.35
HEARTBEAT_INTERVAL_SECONDS = 2.0

STAGE_DEFINITIONS: tuple[tuple[str, str, str | None], ...] = (
    ("uploading", "Uploading dataset", "bytes"),
    ("reading", "Reading dataset", "bytes"),
    ("detecting_types", "Detecting data types", "cells"),
    ("analysing_missing", "Analysing missing and invalid values", "cells"),
    ("calculating_percentages", "Calculating valid and missing percentages", "columns"),
    ("identifying_columns_to_remove", "Identifying columns to remove", "columns"),
    ("removing_columns", "Removing columns", "columns"),
    ("removing_invalid_rows", "Removing invalid rows", "cells"),
    ("validating_processed", "Validating processed dataset", "cells"),
    ("saving_artifact", "Saving processed artifact", "bytes"),
    ("generating_report", "Generating ETL report", None),
    ("updating_database", "Updating database records", None),
    ("completing", "Completing the ETL job", None),
)
STAGE_KEYS = tuple(key for key, _, _ in STAGE_DEFINITIONS)
STAGE_LABELS = {key: label for key, label, _ in STAGE_DEFINITIONS}
STAGE_UNITS = {key: unit for key, _, unit in STAGE_DEFINITIONS}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


@dataclass
class StageState:
    key: str
    label: str
    unit: str | None
    status: str = "Queued"
    started_at: datetime | None = None
    ended_at: datetime | None = None
    work_completed: int = 0
    work_total: int | None = None
    speed_per_second: float | None = None
    indeterminate: bool = True
    message: str = ""
    operation: str = ""
    samples: deque[tuple[float, int]] = field(default_factory=lambda: deque(maxlen=40))
    last_sample_at: float | None = None
    last_speed_at: float | None = None


class EtlProgressReporter:
    """Measures real ETL work and derives progress, speed and ETA from those measurements.

    No stage is assigned an arbitrary percentage. Overall progress is the ratio of
    completed normalised work units to total normalised work units across stages.
    Stages that cannot expose internal progress are marked indeterminate and do not
    contribute invented progress.
    """

    def __init__(self, file_size_bytes: int, *, on_update: Any | None = None) -> None:
        self.file_size_bytes = max(0, int(file_size_bytes or 0))
        self.total_rows: int | None = None
        self.total_columns: int | None = None
        self.started_monotonic = time.monotonic()
        self.started_at = datetime.now(UTC)
        self.last_updated_at = self.started_at
        self.completed_at: datetime | None = None
        self._lock = threading.Lock()
        self._on_update = on_update
        self._last_publish = 0.0
        self._cell_rate: float | None = None
        self._eta_seconds: float | None = None
        self._stages: dict[str, StageState] = {
            key: StageState(key=key, label=label, unit=unit)
            for key, label, unit in STAGE_DEFINITIONS
        }
        for index, key in enumerate(STAGE_KEYS):
            self._stages[key].status = "Completed" if index == 0 else "Queued"
        upload = self._stages["uploading"]
        now = self.started_monotonic
        upload.started_at = self.started_at
        upload.ended_at = self.started_at
        upload.work_total = self.file_size_bytes
        upload.work_completed = self.file_size_bytes
        upload.indeterminate = self.file_size_bytes == 0
        upload.message = f"Uploaded {self.file_size_bytes:,} bytes."

    def set_dimensions(self, rows: int, columns: int) -> None:
        with self._lock:
            self.total_rows = max(0, int(rows))
            self.total_columns = max(0, int(columns))
            for key in ("detecting_types", "analysing_missing", "calculating_percentages",
                        "identifying_columns_to_remove", "removing_columns", "removing_invalid_rows",
                        "validating_processed"):
                stage = self._stages[key]
                if key == "detecting_types":
                    stage.work_total = self.total_columns * min(self.total_rows, 5000)
                elif key == "analysing_missing":
                    stage.work_total = self.total_rows * self.total_columns
                elif key in {"calculating_percentages", "identifying_columns_to_remove", "removing_columns"}:
                    stage.work_total = self.total_columns
                elif key == "removing_invalid_rows":
                    stage.work_total = self.total_rows * max(self.total_columns, 1)
                elif key == "validating_processed":
                    stage.work_total = self.total_rows * max(self.total_columns, 1)

    def _bytes_per_cell(self) -> float:
        if self.total_rows and self.total_columns:
            return max(1.0, self.file_size_bytes / max(1, self.total_rows * self.total_columns))
        return 1.0

    def _cell_units(self, stage: StageState, value: int | None) -> float:
        if value is None or stage.unit is None:
            return 0.0
        if stage.unit == "cells":
            return float(value)
        if stage.unit == "rows":
            return float(value) * max(self.total_columns or 1, 1)
        if stage.unit == "columns":
            return float(value) * max(self.total_rows or 0, 0)
        if stage.unit == "bytes":
            return float(value) / self._bytes_per_cell()
        return 0.0

    def start_stage(
        self,
        key: str,
        *,
        message: str = "",
        operation: str | None = None,
        total: int | None = None,
        indeterminate: bool | None = None,
    ) -> None:
        with self._lock:
            stage = self._stages[key]
            now = datetime.now(UTC)
            stage.status = "Running"
            stage.started_at = now
            stage.ended_at = None
            stage.work_completed = 0
            stage.work_total = total
            stage.samples.clear()
            stage.last_sample_at = None
            stage.last_speed_at = None
            stage.speed_per_second = None
            stage.indeterminate = (total is None or total <= 0) if indeterminate is None else indeterminate
            stage.operation = operation if operation is not None else stage.label
            if message:
                stage.message = message
            self.last_updated_at = now
        self._emit(force=True)

    def update_work(
        self,
        key: str,
        completed: int,
        *,
        total: int | None = None,
        message: str | None = None,
        operation: str | None = None,
        force: bool = False,
    ) -> None:
        with self._lock:
            stage = self._stages[key]
            if stage.status != "Running":
                stage.status = "Running"
                stage.started_at = stage.started_at or datetime.now(UTC)
            now = time.monotonic()
            completed = max(0, int(completed))
            if total is not None:
                stage.work_total = max(0, int(total))
            if completed <= stage.work_completed and message is None and operation is None:
                return
            stage.work_completed = max(stage.work_completed, completed)
            if stage.work_total is not None and stage.work_total > 0:
                stage.indeterminate = False
            if message is not None:
                stage.message = message
            if operation is not None:
                stage.operation = operation
            stage.samples.append((now, stage.work_completed))
            stage.last_sample_at = now
            stage.speed_per_second = self._stage_speed(stage, now)
            self.last_updated_at = datetime.now(UTC)
        self._emit(force=force)

    @staticmethod
    def _stage_speed(stage: StageState, now: float) -> float | None:
        if len(stage.samples) < 2 or stage.unit is None:
            return None
        first_t, first_value = stage.samples[0]
        last_t, last_value = stage.samples[-1]
        elapsed = last_t - first_t
        if elapsed <= 0.05 or last_value <= first_value:
            return None
        return (last_value - first_value) / elapsed

    def complete_stage(
        self,
        key: str,
        *,
        completed: int | None = None,
        message: str | None = None,
    ) -> None:
        with self._lock:
            stage = self._stages[key]
            if completed is not None:
                stage.work_completed = max(stage.work_completed, int(completed))
                if stage.work_total is not None:
                    stage.work_completed = min(stage.work_completed, stage.work_total)
            if message:
                stage.message = message
            stage.status = "Completed"
            stage.ended_at = datetime.now(UTC)
            stage.indeterminate = stage.work_total is None or stage.work_total <= 0
            self.last_updated_at = stage.ended_at
        self._emit(force=True)

    def fail_stage(self, key: str, message: str) -> None:
        with self._lock:
            stage = self._stages[key]
            stage.status = "Failed"
            stage.ended_at = datetime.now(UTC)
            stage.message = message[:2000]
            self.last_updated_at = stage.ended_at
        self._emit(force=True)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot_locked()

    def current_stage_key(self) -> str:
        with self._lock:
            running = next((stage for stage in self._stages.values() if stage.status == "Running"), None)
            return running.key if running else "completing"

    def heartbeat(self, *, operation: str | None = None, message: str | None = None) -> None:
        with self._lock:
            running = next((stage for stage in self._stages.values() if stage.status == "Running"), None)
            if running is not None:
                if operation:
                    running.operation = operation
                if message:
                    running.message = message
            self.last_updated_at = datetime.now(UTC)
        self._emit(force=True, persist=False)

    def _emit(self, *, force: bool = False, persist: bool = True) -> None:
        now = time.monotonic()
        with self._lock:
            if not force and now - self._last_publish < 0.2:
                return
            self._last_publish = now
            snapshot = self._snapshot_locked()
        if self._on_update is not None:
            self._on_update(snapshot, persist)

    def finish(self) -> dict[str, Any]:
        with self._lock:
            self.completed_at = datetime.now(UTC)
            for key in STAGE_KEYS:
                stage = self._stages[key]
                if stage.status != "Completed":
                    stage.status = "Completed"
                    stage.ended_at = self.completed_at
            snapshot = self._snapshot_locked()
        self._emit(force=True)
        return snapshot

    def _overall_and_rate_locked(self) -> tuple[float, float | None, float, float, float]:
        completed_units = 0.0
        total_units = 0.0
        rate_samples: list[tuple[float, float]] = []
        now = time.monotonic()
        for stage in self._stages.values():
            done = self._cell_units(stage, stage.work_completed)
            total = self._cell_units(stage, stage.work_total)
            completed_units += done
            total_units += total
            if len(stage.samples) >= 2 and stage.unit is not None:
                first_t, first_value = stage.samples[0]
                last_t, last_value = stage.samples[-1]
                delta = self._cell_units(stage, last_value - first_value)
                elapsed = last_t - first_t
                if delta > 0 and elapsed > 0.05:
                    rate_samples.append((elapsed, delta / elapsed))
                    if stage.status == "Running" and now - last_t <= 3.0:
                        rate_samples.append((elapsed, delta / elapsed))
        progress = 0.0
        if total_units > 0:
            progress = min(99.0, max(0.0, (completed_units / total_units) * 99.0))
        else:
            completed_stages = sum(1 for stage in self._stages.values() if stage.status == "Completed")
            progress = min(99.0, (completed_stages / len(STAGE_KEYS)) * 99.0)
        rate: float | None = None
        if rate_samples:
            recent = rate_samples[-6:]
            rate = sum(value for _, value in recent) / len(recent)
            if self._cell_rate is not None:
                rate = self._cell_rate * (1 - SMOOTHING_ALPHA) + rate * SMOOTHING_ALPHA
        if rate is not None:
            self._cell_rate = rate
        remaining_units = max(0.0, total_units - completed_units)
        return progress, rate, remaining_units, total_units, completed_units

    def _snapshot_locked(self) -> dict[str, Any]:
        progress, rate, remaining_units, total_units, completed_units = self._overall_and_rate_locked()
        running = next((stage for stage in self._stages.values() if stage.status == "Running"), None)
        if running is None:
            running = next((stage for stage in reversed(self._stages.values()) if stage.status == "Completed"), None)
        elapsed = ((self.completed_at or datetime.now(UTC)) - self.started_at).total_seconds()
        eta_seconds: float | None = None
        eta_state = "calculating"
        measurement_ready = elapsed >= MEASUREMENT_WINDOW_SECONDS or self.completed_at is not None
        if running is not None and running.indeterminate and running.status == "Running":
            eta_state = "estimating"
        elif rate is not None and rate > 0 and measurement_ready:
            if total_units > 0 and remaining_units / total_units <= 0.02:
                eta_state = "almost_complete"
                eta_seconds = 0.0
            else:
                raw_eta = remaining_units / rate
                if self._eta_seconds is not None:
                    raw_eta = self._eta_seconds * (1 - SMOOTHING_ALPHA) + raw_eta * SMOOTHING_ALPHA
                self._eta_seconds = raw_eta
                eta_seconds = max(0.0, raw_eta)
                eta_state = "reliable"
        elif self._eta_seconds is not None and measurement_ready and total_units > 0 and remaining_units / total_units <= 0.02:
            eta_state = "almost_complete"
            eta_seconds = 0.0
        rows_per_second: float | None = None
        bytes_per_second: float | None = None
        if rate is not None and rate > 0:
            columns = max(self.total_columns or 1, 1)
            if running is not None and running.unit == "bytes":
                bytes_per_second = rate * self._bytes_per_cell()
                stage_speed = running.speed_per_second
                if stage_speed:
                    bytes_per_second = stage_speed
            else:
                rows_per_second = rate / columns
                if running is not None and running.speed_per_second is not None:
                    if running.unit == "cells":
                        rows_per_second = running.speed_per_second / columns
                    elif running.unit == "rows":
                        rows_per_second = running.speed_per_second
        stages = []
        for stage in self._stages.values():
            duration = None
            if stage.started_at and (stage.ended_at or (stage.status == "Running")):
                duration = round(((stage.ended_at or datetime.now(UTC)) - stage.started_at).total_seconds(), 3)
            stages.append(
                {
                    "key": stage.key,
                    "label": stage.label,
                    "status": stage.status,
                    "startedAt": _iso(stage.started_at),
                    "endedAt": _iso(stage.ended_at),
                    "durationSeconds": duration,
                    "workUnit": stage.unit,
                    "workCompleted": int(stage.work_completed),
                    "workTotal": int(stage.work_total) if stage.work_total is not None else None,
                    "speedPerSecond": round(stage.speed_per_second, 2) if stage.speed_per_second else None,
                    "indeterminate": stage.indeterminate,
                    "message": stage.message,
                    "operation": stage.operation or stage.label,
                }
            )
        return {
            "stageKey": running.key if running else "completing",
            "stageLabel": running.label if running else "Completing the ETL job",
            "stageStatus": running.status if running else "Completed",
            "operation": running.operation if running else "Completed",
            "message": running.message if running else "ETL Process completed.",
            "stageIndeterminate": bool(running.indeterminate) if running else False,
            "overallProgress": round(progress, 2),
            "completedWorkUnits": round(completed_units, 2),
            "totalWorkUnits": round(total_units, 2),
            "rowsPerSecond": round(rows_per_second, 2) if rows_per_second and math.isfinite(rows_per_second) else None,
            "bytesPerSecond": round(bytes_per_second, 2) if bytes_per_second and math.isfinite(bytes_per_second) else None,
            "elapsedSeconds": round(elapsed, 2),
            "etaSeconds": round(eta_seconds, 2) if eta_seconds is not None and math.isfinite(eta_seconds) else None,
            "etaState": eta_state,
            "lastUpdatedAt": _iso(self.last_updated_at),
            "startedAt": _iso(self.started_at),
            "completedAt": _iso(self.completed_at),
            "stages": stages,
        }
