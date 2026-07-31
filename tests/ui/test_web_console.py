from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from feedguard.api.app import create_app
from feedguard.persistence.database import Database


def _hidden(html: str, name: str) -> str:
    match = re.search(rf'name="{re.escape(name)}" value="([^"]+)"', html)
    assert match is not None, f"hidden form field {name!r} was not found"
    return match.group(1)


def _form(html: str, action: str) -> str:
    match = re.search(
        rf'<form[^>]+action="{re.escape(action)}"[^>]*>.*?</form>',
        html,
        flags=re.DOTALL,
    )
    assert match is not None, f"form action {action!r} was not found"
    return match.group(0)


@pytest.fixture
def web_console(tmp_path: Path):
    database = Database(f"sqlite:///{(tmp_path / 'web.db').as_posix()}")
    app = create_app(
        database=database,
        bundle_root=Path("artifacts/production"),
        feedback_export_root=tmp_path / "feedback",
        ui_session_secret="test-session-secret-with-at-least-32-bytes",
    )
    with TestClient(app) as client:
        yield database, client
    database.close()


def _login(client: TestClient, api_key: str) -> None:
    page = client.get("/ui/login")
    assert page.status_code == 200
    cookie = page.headers["set-cookie"]
    assert "httponly" in cookie.lower()
    assert "samesite=strict" in cookie.lower()
    response = client.post(
        "/ui/login",
        data={
            "api_key": api_key,
            "csrf": _hidden(page.text, "csrf"),
            "next": "/ui/",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/ui/"


def _scan_review_candidate(client: TestClient) -> str:
    scan = client.post(
        "/v1/scans",
        json={
            "products": [
                {
                    "offer_id": "ui-review-offer",
                    "source_product_id": "ui-review-source",
                    "title": "Sony WH-1000XM5 Wireless Noise Cancelling Headphones Black",
                    "description": "Bluetooth over-ear headphones",
                    "brand": "Sony",
                    "price": {"value": "399.99", "currency": "USD"},
                }
            ]
        },
        headers={"X-API-Key": "dev-reviewer-key"},
    )
    assert scan.status_code == 200
    queue = client.get(
        "/v2/reviews?limit=10&status=OPEN",
        headers={"X-API-Key": "dev-reviewer-key"},
    )
    return str(queue.json()["items"][0]["review_task_id"])


def _scan_brand_patch(client: TestClient, offer_id: str) -> str:
    scan = client.post(
        "/v1/scans",
        json={
            "products": [
                {
                    "offer_id": offer_id,
                    "source_product_id": "src-missing-brand-sony",
                    "title": "Sony WH-1000XM5",
                }
            ]
        },
        headers={"X-API-Key": "dev-operator-key"},
    )
    assert scan.status_code == 200
    return str(scan.json()["patches"][0]["patch_id"])


@pytest.mark.e2e
def test_login_navigation_logout_and_tampered_session_fail_closed(web_console) -> None:
    _database, client = web_console
    protected = client.get("/ui/", follow_redirects=False)
    assert protected.status_code == 303
    assert protected.headers["location"].startswith("/ui/login")

    _login(client, "dev-reviewer-key")
    overview = client.get("/ui/")
    assert overview.status_code == 200
    assert "Operational state at a glance" in overview.text
    assert "reviewer" in overview.text
    for path, heading in (
        ("/ui/reviews", "Prioritized product pairs"),
        ("/ui/patches", "Safe brand patches"),
        ("/ui/monitoring", "Monitoring gates"),
        ("/ui/releases", "Model release state"),
        ("/ui/audit", "Recent audit events"),
    ):
        response = client.get(path)
        assert response.status_code == 200
        assert heading in response.text
        if path == "/ui/releases":
            assert "Signed release evidence" in response.text
            assert "2055f60268ecb516" in response.text

    logout = client.post(
        "/ui/logout",
        data={"csrf": _hidden(overview.text, "csrf")},
        follow_redirects=False,
    )
    assert logout.status_code == 303
    assert client.get("/ui/", follow_redirects=False).status_code == 303

    client.cookies.set("feedguard_session", "tampered.invalid.signature")
    assert client.get("/ui/", follow_redirects=False).status_code == 303


@pytest.mark.e2e
def test_review_ui_csrf_idempotency_and_append_only_correction(web_console) -> None:
    _database, client = web_console
    _login(client, "dev-reviewer-key")
    task_id = _scan_review_candidate(client)
    detail = client.get(f"/ui/reviews/{task_id}")
    assert detail.status_code == 200
    assert "Candidate only" in detail.text
    assert "review threshold" in detail.text.lower()
    assert "Offline / unavailable" in detail.text
    assert "Abstention" in detail.text
    action = f"/ui/reviews/{task_id}/decisions"
    decision_form = _form(detail.text, action)
    idempotency_key = _hidden(decision_form, "idempotency_key")

    rejected = client.post(
        action,
        data={
            "label": "DUPLICATE",
            "reason_code": "exact_model_match",
            "idempotency_key": "missing-csrf",
            "csrf": "",
        },
        follow_redirects=True,
    )
    assert "invalid or missing CSRF token" in rejected.text
    assert "feedguard_ui_csrf_denials_total 1.0" in client.get("/metrics").text

    detail = client.get(f"/ui/reviews/{task_id}")
    saved = client.post(
        action,
        data={
            "label": "DUPLICATE",
            "reason_code": "exact_model_match",
            "note": "UI review",
            "idempotency_key": idempotency_key,
            "csrf": _hidden(detail.text, "csrf"),
        },
        follow_redirects=True,
    )
    assert "No merge, delete, or catalog mutation was created" in saved.text
    assert 'feedguard_review_decisions_total{label="DUPLICATE"} 1.0' in client.get("/metrics").text

    replay_page = client.get(f"/ui/reviews/{task_id}")
    replay = client.post(
        action,
        data={
            "label": "DUPLICATE",
            "reason_code": "exact_model_match",
            "note": "UI review",
            "idempotency_key": idempotency_key,
            "csrf": _hidden(replay_page.text, "csrf"),
        },
        follow_redirects=True,
    )
    assert "idempotent replay" in replay.text

    correction_page = client.get(f"/ui/reviews/{task_id}")
    correction_form = _form(correction_page.text, action)
    correction = client.post(
        action,
        data={
            "label": "NOT_DUPLICATE",
            "reason_code": "different_capacity_or_size",
            "idempotency_key": _hidden(correction_form, "idempotency_key"),
            "csrf": _hidden(correction_form, "csrf"),
        },
        follow_redirects=True,
    )
    assert correction.text.count("DUPLICATE") >= 1
    assert "NOT_DUPLICATE" in correction.text
    assert "supersedes" in correction.text


@pytest.mark.e2e
def test_operator_can_approve_apply_verify_patch_without_swagger(web_console) -> None:
    _database, client = web_console
    patch_id = _scan_brand_patch(client, "ui-operator-patch")
    _login(client, "dev-operator-key")
    page = client.get("/ui/patches")
    approve_form = _form(page.text, f"/ui/patches/{patch_id}/approve")
    approve = client.post(
        f"/ui/patches/{patch_id}/approve",
        data={
            "reason": "Exact master record evidence checked",
            "csrf": _hidden(approve_form, "csrf"),
            "idempotency_key": _hidden(approve_form, "idempotency_key"),
        },
        follow_redirects=True,
    )
    assert "Patch approved" in approve.text

    apply_page = client.get("/ui/patches")
    apply_form = _form(apply_page.text, f"/ui/patches/{patch_id}/apply")
    assert 'name="confirmation"' in apply_form
    applied = client.post(
        f"/ui/patches/{patch_id}/apply",
        data={
            "confirmation": "APPLY",
            "csrf": _hidden(apply_form, "csrf"),
            "idempotency_key": _hidden(apply_form, "idempotency_key"),
        },
        follow_redirects=True,
    )
    assert "Patch state: VERIFIED; verification passed" in applied.text


@pytest.mark.e2e
@pytest.mark.safety
def test_reviewer_patch_mutation_is_hidden_and_denied_server_side(web_console) -> None:
    _database, client = web_console
    patch_id = _scan_brand_patch(client, "ui-reviewer-denied")
    _login(client, "dev-reviewer-key")
    page = client.get("/ui/patches")
    assert "Reviewer accounts cannot approve or apply patches" in page.text
    assert f'action="/ui/patches/{patch_id}/approve"' not in page.text
    denied = client.post(
        f"/ui/patches/{patch_id}/approve",
        data={
            "reason": "Reviewer must remain read only",
            "csrf": _hidden(page.text, "csrf"),
            "idempotency_key": "reviewer-denied-approval",
        },
        follow_redirects=True,
    )
    assert "operator or admin role is required" in denied.text
    assert "PROPOSED" in denied.text
