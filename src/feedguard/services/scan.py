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

    def get(self, scan_id: UUID) -> ScanResult:
        with self.database.session() as session:
            row = session.get(ScanRow, str(scan_id))
            if row is None:
                raise NotFoundError("scan", str(scan_id))
            return ScanResult.model_validate_json(row.result_json)
