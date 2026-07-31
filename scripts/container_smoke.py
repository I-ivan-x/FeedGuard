from __future__ import annotations

import argparse
import json
import re
from uuid import uuid4

import httpx


def _require(response: httpx.Response, status: int = 200) -> httpx.Response:
    if response.status_code != status:
        raise RuntimeError(
            f"{response.request.method} {response.request.url} "
            f"returned {response.status_code}: {response.text[:500]}"
        )
    return response


def run(base_url: str) -> dict[str, object]:
    operator_headers = {"X-API-Key": "dev-operator-key"}
    reviewer_headers = {"X-API-Key": "dev-reviewer-key"}
    evidence: dict[str, object] = {}
    with httpx.Client(base_url=base_url, timeout=15.0, follow_redirects=False) as client:
        ready = _require(client.get("/health/ready")).json()
        if ready.get("schema_revision") != "0003_audit" or not ready.get("model_available"):
            raise RuntimeError(f"readiness contract failed: {ready}")
        evidence["ready"] = ready

        login_page = _require(client.get("/ui/login"))
        token_match = re.search(r'name="csrf" value="([^"]+)"', login_page.text)
        if token_match is None:
            raise RuntimeError("login CSRF token missing")
        login = _require(
            client.post(
                "/ui/login",
                data={
                    "api_key": "dev-operator-key",
                    "csrf": token_match.group(1),
                    "next": "/ui/",
                },
            ),
            303,
        )
        overview = _require(client.get(login.headers["location"]))
        if "FeedGuard" not in overview.text:
            raise RuntimeError("authenticated UI overview missing")
        evidence["ui"] = "authenticated_overview_passed"

        suffix = uuid4().hex[:8]
        scan = _require(
            client.post(
                "/v1/scans",
                headers=operator_headers,
                json={
                    "products": [
                        {
                            "offer_id": f"container-offer-{suffix}",
                            "source_product_id": "src-missing-brand-sony",
                            "title": "Sony WH-1000XM5 Wireless Headphones",
                            "brand": None,
                            "price": {"value": "399.00", "currency": "USD"},
                            "availability": "in_stock",
                        }
                    ]
                },
            )
        ).json()
        if not scan["patches"]:
            raise RuntimeError("container scan did not create the expected safe patch")
        evidence["scan_id"] = scan["scan_id"]

        reviews = _require(
            client.get("/v2/reviews?limit=10&offset=0", headers=reviewer_headers)
        ).json()
        if not reviews["items"]:
            raise RuntimeError("container scan did not create a review task")
        task_id = reviews["items"][0]["review_task_id"]
        decision = _require(
            client.post(
                f"/v2/reviews/{task_id}/decisions",
                headers={**reviewer_headers, "Idempotency-Key": f"smoke-review-{suffix}"},
                json={
                    "label": "DUPLICATE",
                    "reason_code": "exact_model_match",
                    "note": "Container release smoke only.",
                },
            )
        ).json()
        evidence["review_decision_id"] = decision["decision_id"]

        patch_id = scan["patches"][0]["patch_id"]
        _require(
            client.post(
                f"/v1/patches/{patch_id}/approve",
                headers={**operator_headers, "Idempotency-Key": f"smoke-approve-{suffix}"},
                json={"reason": "Container smoke verified the master record."},
            )
        )
        applied = _require(
            client.post(
                f"/v1/patches/{patch_id}/apply",
                headers={**operator_headers, "Idempotency-Key": f"smoke-apply-{suffix}"},
            )
        ).json()
        if applied["status"] != "VERIFIED":
            raise RuntimeError(f"patch did not verify: {applied}")
        evidence["patch"] = applied["status"]

        drift = _require(client.get("/v2/monitoring/drift", headers=reviewer_headers)).json()
        if drift["status"] not in {"INSUFFICIENT_DATA", "OK", "WARNING", "CRITICAL"}:
            raise RuntimeError(f"unexpected drift status: {drift}")
        evidence["drift"] = drift["status"]

        audit = _require(client.get("/v2/audit/verify", headers=reviewer_headers)).json()
        if not audit["valid"] or audit["event_count"] < 4:
            raise RuntimeError(f"audit smoke failed: {audit}")
        evidence["audit"] = audit

        metrics = _require(client.get("/metrics")).text
        for name in (
            "feedguard_audit_chain_valid",
            "feedguard_drift_window_size",
            "feedguard_review_decisions_total",
        ):
            if name not in metrics:
                raise RuntimeError(f"Prometheus metric missing: {name}")
        evidence["metrics"] = "passed"
    return evidence


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--output")
    args = parser.parse_args()
    report = run(args.base_url)
    encoded = json.dumps(report, indent=2, sort_keys=True)
    if args.output:
        from pathlib import Path

        target = Path(args.output)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(encoded, encoding="utf-8")
    print(encoded)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
