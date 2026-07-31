from __future__ import annotations

import json
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import select

from feedguard.config import MONITORING_CONFIG
from feedguard.domain.models import DriftReport
from feedguard.monitoring.drift import analyze_drift
from feedguard.monitoring.profile import (
    observations_from_scans,
    payload_checksum,
)
from feedguard.monitoring.schema import MonitoringBaseline, MonitoringObservation
from feedguard.persistence.database import Database
from feedguard.persistence.models import DriftWindowRow, ScanRow


def load_baseline(path: Path) -> MonitoringBaseline | None:
    try:
        return MonitoringBaseline.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError, ValueError):
        return None


class MonitoringService:
    def __init__(self, database: Database, baseline_path: Path) -> None:
        self.database = database
        self.baseline_path = baseline_path

    def observations(self) -> tuple[list[MonitoringObservation], str]:
        maximum = int(MONITORING_CONFIG["window_max_rows"])
        with self.database.session() as session:
            rows = session.execute(
                select(ScanRow.scan_id, ScanRow.request_json, ScanRow.result_json)
                .where(ScanRow.status == "completed")
                .order_by(ScanRow.created_at.desc())
                .limit(maximum)
            ).all()
        observations = observations_from_scans(
            [(row.request_json, row.result_json) for row in rows]
        )[:maximum]
        newest = rows[0].scan_id[:8] if rows else "empty"
        return observations, f"local-scans-{len(observations)}-{newest}"

    def current_report(self) -> DriftReport:
        observations, version = self.observations()
        return analyze_drift(
            load_baseline(self.baseline_path),
            observations,
            window_version=version,
        )

    def evaluate(
        self,
        observations: list[MonitoringObservation],
        *,
        window_version: str,
        synthetic: bool = False,
        persist: bool = False,
    ) -> DriftReport:
        report = analyze_drift(
            load_baseline(self.baseline_path),
            observations,
            window_version=window_version,
            synthetic=synthetic,
        )
        if persist:
            payload = report.model_dump(mode="json")
            checksum = payload_checksum(payload)
            with self.database.session() as session:
                existing = session.scalar(
                    select(DriftWindowRow).where(DriftWindowRow.window_version == window_version)
                )
                if existing is None:
                    session.add(
                        DriftWindowRow(
                            baseline_version=report.baseline_version,
                            window_version=report.window_version,
                            sample_count=report.sample_count,
                            status=report.status.value,
                            report_json=json.dumps(payload, sort_keys=True),
                            report_checksum=checksum,
                            synthetic=int(synthetic),
                        )
                    )
                    session.commit()
        return report
