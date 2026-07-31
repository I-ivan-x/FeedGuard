from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import pandas as pd
from sqlalchemy.orm import Session

from feedguard.config import RULESET
from feedguard.domain.errors import NotFoundError
from feedguard.domain.models import (
    Evidence,
    Finding,
    FindingKind,
    MasterRecord,
    MatchDecision,
    MatchResult,
    PatchProposal,
    ProductInput,
    ReviewTask,
    ScanRequest,
    ScanResult,
)
from feedguard.matching.artifact import ProductionBundle
from feedguard.persistence.database import Database
from feedguard.persistence.models import (
    FindingRow,
    MasterRecordRow,
    PatchRow,
    ProductRow,
    ReviewTaskRow,
    ScanRow,
)
from feedguard.validators.product import validate_product


def _json(payload: Any) -> str:
    if hasattr(payload, "model_dump_json"):
        return str(payload.model_dump_json())
    return json.dumps(payload, separators=(",", ":"), default=str)


def _product_payload(product: ProductInput, revision: int) -> dict[str, Any]:
    payload = product.model_dump(mode="json")
    payload["revision"] = revision
    return payload


def _upsert_product(session: Session, product: ProductInput) -> ProductInput:
    row = session.get(ProductRow, product.offer_id)
    incoming = product.model_dump(mode="json", exclude={"revision"})
    if row is None:
        payload = _product_payload(product, product.revision)
        session.add(
            ProductRow(
                offer_id=product.offer_id,
                source_product_id=product.source_product_id,
                payload_json=json.dumps(payload),
                revision=product.revision,
            )
        )
        return product
    current = json.loads(row.payload_json)
    comparable = dict(current)
    comparable.pop("revision", None)
    if comparable != incoming:
        row.revision += 1
        row.source_product_id = product.source_product_id
        current = _product_payload(product, row.revision)
        row.payload_json = json.dumps(current)
    return ProductInput.model_validate(current)


def _master(session: Session, source_product_id: str) -> MasterRecord | None:
    row = session.get(MasterRecordRow, source_product_id)
    if row is None:
        return None
    return MasterRecord(
        source_product_id=row.source_product_id,
        canonical_brand=row.canonical_brand,
        manufacturer=row.manufacturer,
        revision=row.revision,
    )


def _pair_frame(product: ProductInput, candidates: list[dict[str, Any]]) -> pd.DataFrame:
    left = {
        "title": product.title,
        "description": product.description or "",
        "brand": product.brand or "",
        "price": str(product.price.value) if product.price else "",
        "priceCurrency": product.price.currency if product.price else "",
    }
    rows: list[dict[str, Any]] = []
    for candidate in candidates:
        right = candidate["record"]
        row: dict[str, Any] = {}
        for field in ("title", "description", "brand", "price", "priceCurrency"):
            row[f"{field}_left"] = left[field]
            row[f"{field}_right"] = right.get(field, "")
        rows.append(row)
    return pd.DataFrame(rows)


class ScanService:
    def __init__(self, database: Database, bundle: ProductionBundle | None) -> None:
        self.database = database
        self.bundle = bundle

    def scan(self, request: ScanRequest) -> ScanResult:
        result = ScanResult(
            model_available=self.bundle is not None,
            ruleset_version=str(RULESET["version"]),
            findings=[],
            matches={},
            patches=[],
        )
        with self.database.session() as session:
            scan_row = ScanRow(
                scan_id=str(result.scan_id),
                status="running",
                request_json=request.model_dump_json(),
                result_json="{}",
            )
            session.add(scan_row)
            session.flush()
            for incoming in request.products:
                product = _upsert_product(session, incoming)
                # Product is the parent of Finding; flush explicitly because the ORM models
                # intentionally avoid relationship cascades.
                session.flush()
                master = _master(session, product.source_product_id)
                for issue in validate_product(product, master):
                    finding = Finding(
                        scan_id=result.scan_id,
                        offer_id=product.offer_id,
                        kind=issue.kind,
                        message=issue.message,
                        evidence=issue.evidence,
                    )
                    result.findings.append(finding)
                    session.add(
                        FindingRow(
                            finding_id=str(finding.finding_id),
                            scan_id=str(result.scan_id),
                            offer_id=product.offer_id,
                            kind=finding.kind.value,
                            status=finding.status.value,
                            message=finding.message,
                            evidence_json=finding.evidence.model_dump_json(),
                        )
                    )
                    if issue.proposed_field and issue.proposed_value:
                        proposal = PatchProposal(
                            finding_id=finding.finding_id,
                            offer_id=product.offer_id,
                            field_name=issue.proposed_field,
                            before_value=product.brand,
                            after_value=issue.proposed_value,
                            expected_revision=product.revision,
                            evidence=issue.evidence,
                        )
                        result.patches.append(proposal)
                        session.add(
                            PatchRow(
                                patch_id=str(proposal.patch_id),
                                finding_id=str(finding.finding_id),
                                offer_id=product.offer_id,
                                field_name=proposal.field_name,
                                before_value=proposal.before_value,
                                after_value=proposal.after_value,
                                expected_revision=proposal.expected_revision,
                                status=proposal.status.value,
                                evidence_json=proposal.evidence.model_dump_json(),
                            )
                        )
                finding_count = len(result.findings)
                try:
                    result.matches[product.offer_id] = self._match(product, result)
                except Exception:
                    # Matching is advisory. Runtime matcher failures must not suppress
                    # deterministic field findings or create model-derived findings.
                    result.model_available = False
                    result.model_status_reason = "runtime_matcher_failure"
                    result.matches[product.offer_id] = []
                self._persist_review_tasks(
                    session,
                    product=product,
                    matches=result.matches[product.offer_id],
                    scan_id=result.scan_id,
                )
                for finding in result.findings[finding_count:]:
                    session.add(
                        FindingRow(
                            finding_id=str(finding.finding_id),
                            scan_id=str(result.scan_id),
                            offer_id=product.offer_id,
                            kind=finding.kind.value,
                            status=finding.status.value,
                            message=finding.message,
                            evidence_json=finding.evidence.model_dump_json(),
                        )
                    )
            scan_row.status = "completed"
            scan_row.result_json = result.model_dump_json()
            session.commit()
        return result

    def _match(self, product: ProductInput, result: ScanResult) -> list[MatchResult]:
        if self.bundle is None:
            return []
        candidates = self.bundle.blocker.retrieve(
            {
                "id": product.offer_id,
                "title": product.title,
                "brand": product.brand,
            },
            top_k=20,
        )
        if not candidates:
            return []
        profile = "match_prevalence_10pct_v1"
        scores = self.bundle.matcher.calibrated_scores(_pair_frame(product, candidates), profile)
        threshold = self.bundle.matcher.thresholds[profile]
        matches: list[MatchResult] = []
        for candidate, score in zip(candidates, scores, strict=True):
            decision = (
                MatchDecision.REVIEW_CANDIDATE
                if score >= threshold
                else MatchDecision.INSUFFICIENT_EVIDENCE
            )
            match = MatchResult(
                catalog_id=candidate["catalog_id"],
                score=float(score),
                calibration_profile=profile,
                blocking_version=self.bundle.blocker.config.version,
                matcher_version=self.bundle.matcher.version,
                threshold_version=str(self.bundle.manifest["threshold_version"]),
                decision=decision,
                evidence={
                    "blocking_score": candidate["score"],
                    "catalog_record": candidate["record"],
                    "ranked_for_human_review_only": True,
                },
            )
            matches.append(match)
            if decision == MatchDecision.REVIEW_CANDIDATE:
                finding = Finding(
                    scan_id=result.scan_id,
                    offer_id=product.offer_id,
                    kind=FindingKind.DUPLICATE_REVIEW,
                    message="Candidate exceeds the review threshold; no automatic merge is allowed.",
                    evidence=Evidence(
                        source="calibrated_matcher",
                        rule_version=str(RULESET["version"]),
                        details=match.model_dump(mode="json"),
                    ),
                )
                result.findings.append(finding)
        return matches

    def _persist_review_tasks(
        self,
        session: Session,
        *,
        product: ProductInput,
        matches: list[MatchResult],
        scan_id: UUID,
    ) -> None:
        if self.bundle is None:
            return
        profile = "match_prevalence_10pct_v1"
        threshold = float(self.bundle.matcher.thresholds[profile])
        uncertainty_margin = 0.08
        for match in matches:
            distance = abs(match.score - threshold)
            if (
                match.decision != MatchDecision.REVIEW_CANDIDATE
                and distance > uncertainty_margin
                and not match.model_disagreement
            ):
                continue

            priority = 0.0
            reasons: list[str] = []
            if match.model_disagreement:
                priority += 4.0
                reasons.append("champion_challenger_disagreement")
            if distance <= uncertainty_margin:
                priority += 3.0 * (1.0 - (distance / uncertainty_margin))
                reasons.append("threshold_uncertainty")
            blocking_score = float(match.evidence.get("blocking_score", 0.0))
            if match.decision == MatchDecision.INSUFFICIENT_EVIDENCE and blocking_score >= 0.5:
                priority += 2.0
                reasons.append("hard_negative_risk")
            missing_fields = [
                field
                for field, value in (
                    ("brand", product.brand),
                    ("description", product.description),
                )
                if not value
            ]
            if missing_fields:
                priority += 1.0
                reasons.append("missing_input_fields")
            if match.decision == MatchDecision.REVIEW_CANDIDATE:
                priority += 1.0
                reasons.append("review_threshold_exceeded")

            task = ReviewTask(
                scan_id=scan_id,
                query_offer_id=product.offer_id,
                catalog_id=match.catalog_id,
                champion_score=match.score,
                champion_version=match.matcher_version,
                challenger_score=match.challenger_score,
                challenger_version=match.challenger_version,
                calibration_profile=match.calibration_profile,
                priority=priority,
                priority_reasons=reasons,
                evidence={
                    "query_snapshot": product.model_dump(mode="json"),
                    "catalog_snapshot": match.evidence.get("catalog_record", {}),
                    "match_snapshot": match.model_dump(mode="json"),
                    "review_threshold": threshold,
                    "source_bundle_release": self.bundle.manifest["release"],
                    "data_manifest_sha256": self.bundle.manifest["data_manifest_sha256"],
                    "catalog_version": self.bundle.manifest["blocking"]["catalog_version"],
                    "catalog_checksum": self.bundle.manifest["blocking"]["catalog_checksum"],
                },
            )
            session.add(
                ReviewTaskRow(
                    review_task_id=str(task.review_task_id),
                    scan_id=str(scan_id),
                    query_offer_id=product.offer_id,
                    catalog_id=task.catalog_id,
                    champion_score=task.champion_score,
                    champion_version=task.champion_version,
                    challenger_score=task.challenger_score,
                    challenger_version=task.challenger_version,
                    calibration_profile=task.calibration_profile,
                    priority=task.priority,
                    priority_reasons_json=json.dumps(task.priority_reasons),
                    evidence_json=json.dumps(task.evidence),
                    status=task.status.value,
                )
            )

    def get(self, scan_id: UUID) -> ScanResult:
        with self.database.session() as session:
            row = session.get(ScanRow, str(scan_id))
            if row is None:
                raise NotFoundError("scan", str(scan_id))
            return ScanResult.model_validate_json(row.result_json)
