"""Black-box unit and FastAPI integration tests for JobPilot v2 queue, vault, fact guard, and Gmail safety."""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jobpilot.api import create_app
from jobpilot.config import Config, default_profile, get_config
from jobpilot.discovery import _parse_direct_ats_url
from jobpilot.fact_guard import (
    classify_and_resolve_field,
    is_emailed_company_blocked,
    lookup_vault_match,
    normalize_question,
)
from jobpilot.gmail_sync import create_gmail_draft
from jobpilot.store import JobStore


def _make_job(
    job_id: str,
    *,
    company_key: str = "demoai",
    company_name: str = "Demo AI",
    ats: str = "ashby",
    title: str = "AI Engineer",
    url: str = "https://jobs.ashbyhq.com/demoai/1",
) -> dict[str, Any]:
    return {
        "job_id": job_id,
        "company_key": company_key,
        "company_name": company_name,
        "ats": ats,
        "external_id": job_id,
        "title": title,
        "location": "Mumbai, India",
        "department": "AI",
        "url": url,
        "description": "Python FastAPI LangGraph RAG",
        "is_india": True,
        "is_remote": False,
        "is_entry_level": True,
        "score": 85,
        "matched_skills": ["python", "fastapi", "langgraph"],
        "recommended_projects": [],
        "reasons": ["Strong match"],
    }


def _resolve_field(
    *,
    label: str,
    tag: str = "input",
    input_type: str = "text",
    name: str = "",
    element_id: str = "",
    required: bool = False,
    options: list[dict[str, str]] | None = None,
    profile: dict[str, Any] | None = None,
    kit: dict[str, Any] | None = None,
    vault_entries: list[dict[str, Any]] | None = None,
):
    """Call classify_and_resolve_field compatibly regardless of descriptor dataclass vs dict."""
    prof = profile if profile is not None else default_profile()
    opts = options or []
    sig = inspect.signature(classify_and_resolve_field)
    params = list(sig.parameters.values())
    first_name = params[0].name if params else "descriptor"

    descriptor_dict: dict[str, Any] = {
        "field_id": element_id or name or "f1",
        "element_id": element_id or name or "f1",
        "name": name,
        "tag": tag,
        "input_type": input_type,
        "type": input_type,
        "required": required,
        "label_text": label,
        "label": label,
        "options": opts,
        "current_value": "",
    }

    # Check if fact_guard defines FieldDescriptor and first arg expects it or dict
    import jobpilot.fact_guard as fg

    desc_arg: Any = descriptor_dict
    fd_cls = getattr(fg, "FieldDescriptor", None)
    if fd_cls is not None and not isinstance(params[0].annotation, str):
        ann = params[0].annotation
        if ann is fd_cls:
            fd_fields = {f.name for f in inspect.signature(fd_cls).parameters.values()} if hasattr(fd_cls, "__init__") else set()
            fd_kwargs = {k: v for k, v in descriptor_dict.items() if k in fd_fields}
            desc_arg = fd_cls(**fd_kwargs)
    elif fd_cls is not None and "FieldDescriptor" in str(params[0].annotation):
        fd_sig = inspect.signature(fd_cls)
        fd_kwargs = {k: v for k, v in descriptor_dict.items() if k in fd_sig.parameters}
        desc_arg = fd_cls(**fd_kwargs)

    kwargs: dict[str, Any] = {}
    for p in params[1:]:
        if p.name in ("profile",):
            kwargs[p.name] = prof
        elif p.name in ("kit", "apply_kit"):
            kwargs[p.name] = kit
        elif p.name in ("vault_entries", "vault"):
            kwargs[p.name] = vault_entries or []

    if first_name in ("label", "label_text"):
        return classify_and_resolve_field(label, **kwargs)
    return classify_and_resolve_field(desc_arg, **kwargs)


def test_config_and_profile_defaults_and_headless_invariant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("JOBPILOT_BROWSER_PROFILE_DIR", "custom/bp")
    monkeypatch.setenv("JOBPILOT_AUDIT_DIR", "custom/shots")
    monkeypatch.setenv("JOBPILOT_RUNNER_HEADLESS", "true")

    cfg = get_config(tmp_path)
    assert cfg.browser_profile_dir == tmp_path / "custom" / "bp"
    assert cfg.audit_screenshots_dir == tmp_path / "custom" / "shots"
    assert cfg.runner_headless is False

    prof = default_profile()
    for optional_key in (
        "linkedin_url",
        "current_ctc",
        "expected_ctc",
        "graduation_month",
        "sponsorship_preference",
        "eeo_preference",
    ):
        assert optional_key in prof
        assert prof[optional_key] == ""


def test_discovery_extended_ats_url_parsing():
    assert _parse_direct_ats_url("https://job-boards.greenhouse.io/sarvam")[:2] == ("greenhouse", "sarvam")
    assert _parse_direct_ats_url("https://jobs.smartrecruiters.com/BoschGroup/743999123")[:2] == (
        "smartrecruiters",
        "BoschGroup",
    )
    assert _parse_direct_ats_url("https://careers.smartrecruiters.com/BoschGroup")[:2] == (
        "smartrecruiters",
        "BoschGroup",
    )


def test_store_queue_lifecycle_recovery_and_mark_applied(tmp_path: Path):
    store = JobStore(tmp_path / "jp.db", tmp_path / "profile.json")
    store.upsert_jobs([_make_job("jp-1"), _make_job("jp-2", title="ML Engineer"), _make_job("jp-3", title="GenAI Engineer")])

    with pytest.raises(ValueError):
        store.enqueue_jobs(["jp-does-not-exist"])

    added = store.enqueue_jobs(["jp-1", "jp-nonexistent", "jp-2", "jp-1"])
    assert [it["job_id"] for it in added] == ["jp-1", "jp-2"]
    assert added[0]["position"] < added[1]["position"]

    # Duplicate active job_id is ignored
    added_dup = store.enqueue_jobs(["jp-2", "jp-3"])
    assert [it["job_id"] for it in added_dup] == ["jp-3"]

    items = store.list_queue()
    assert [it["job_id"] for it in items] == ["jp-1", "jp-2", "jp-3"]
    assert items[0]["title"] == "AI Engineer"
    assert items[0]["screenshot_url"] == ""

    nxt = store.get_next_queued_item()
    assert nxt is not None and nxt["job_id"] == "jp-1"

    # Active running/filling item cannot be removed
    store.update_queue_item(items[0]["queue_id"], state="running")
    with pytest.raises(ValueError):
        store.remove_queue_item(items[0]["queue_id"])

    # Recovery resets stale active/paused states back to queued, leaves terminal untouched
    store.update_queue_item(items[1]["queue_id"], state="paused_review")
    store.update_queue_item(items[2]["queue_id"], state="skipped")
    recovered = store.recover_stale_queue_items()
    assert recovered == 2
    refreshed = {it["job_id"]: it for it in store.list_queue()}
    assert refreshed["jp-1"]["state"] == "queued"
    assert refreshed["jp-2"]["state"] == "queued"
    assert "Recovered" in refreshed["jp-2"]["checkpoint_reason"]
    assert refreshed["jp-3"]["state"] == "skipped"

    # mark_queue_job_applied atomically updates queue + job + audit log + screenshot_url
    applied_item = store.mark_queue_job_applied(
        refreshed["jp-1"]["queue_id"],
        screenshot_path="jp-1_shot.png",
        notes="Submitted manually after review",
    )
    assert applied_item is not None
    assert applied_item["state"] == "applied"
    assert applied_item["audit_screenshot_path"] == "jp-1_shot.png"
    assert applied_item["screenshot_url"] == "/api/audit-screenshots/jp-1_shot.png"

    job1 = store.get_job("jp-1")
    assert job1 is not None
    assert job1["status"] == "applied"
    assert job1["notes"] == "Submitted manually after review"

    events = store.list_audit_events(job_id="jp-1")
    actions = [e["action"] for e in events]
    assert "queued" in actions
    assert "marked_applied" in actions
    marked = next(e for e in events if e["action"] == "marked_applied")
    assert marked["screenshot_path"] == "jp-1_shot.png"
    assert marked["screenshot_url"] == "/api/audit-screenshots/jp-1_shot.png"

    # clear_queue(only_done=True) removes applied/skipped, keeps queued jp-2
    cleared = store.clear_queue(only_done=True)
    assert cleared == 2
    remaining = store.list_queue()
    assert [it["job_id"] for it in remaining] == ["jp-2"]


def test_store_answer_vault_crud_and_use_count(tmp_path: Path):
    store = JobStore(tmp_path / "jp.db", tmp_path / "profile.json")
    entry = store.upsert_answer_vault(
        "Expected CTC (INR) *",
        "12 LPA",
        field_type="text",
        last_company="Acme AI",
    )
    assert entry["question_norm"] == "expected ctc inr"
    assert entry["answer_value"] == "12 LPA"
    assert entry["use_count"] == 0

    found = store.lookup_answer_vault("Expected CTC (INR):")
    assert found is not None
    assert found["vault_id"] == entry["vault_id"]

    store.increment_vault_use(entry["vault_id"])
    all_entries = store.list_answer_vault(search="CTC")
    assert len(all_entries) == 1
    assert all_entries[0]["use_count"] == 1

    assert store.delete_answer_vault(entry["vault_id"]) is True
    assert store.delete_answer_vault(entry["vault_id"]) is False


def test_fact_guard_safety_jurisdiction_select_and_vault_rules():
    assert normalize_question("LinkedIn Profile URL *") == "linkedin profile url"
    assert normalize_question("Notice Period (in days):") == "notice period in days"
    assert normalize_question("Expected CTC (INR) (required)") == "expected ctc inr"

    # Hard gates
    assert _resolve_field(label="reCAPTCHA Verification").action == "block_captcha"
    assert _resolve_field(label="Password", input_type="password").action == "block_login"
    assert _resolve_field(label="One-Time Verification Code (OTP)").action == "block_login"

    # Legal/consent/EEO checkboxes & legal select & e-signature NEVER auto-filled even with vault entry
    poisoned_vault = [
        {
            "vault_id": "v1",
            "question_norm": "i agree to the privacy policy",
            "aliases_json": "[]",
            "answer_value": "true",
        },
        {
            "vault_id": "v2",
            "question_norm": "terms and privacy declaration",
            "aliases_json": "[]",
            "answer_value": "I Agree",
        },
        {
            "vault_id": "v3",
            "question_norm": "electronic signature type your name to sign",
            "aliases_json": "[]",
            "answer_value": "Amaan Gulzar Chandiwala",
        },
    ]
    assert (
        _resolve_field(
            label="I agree to the Privacy Policy",
            input_type="checkbox",
            vault_entries=poisoned_vault,
        ).action
        == "block_legal"
    )
    assert (
        _resolve_field(
            label="I voluntarily consent to EEO demographic collection",
            input_type="checkbox",
            vault_entries=poisoned_vault,
        ).action
        == "block_legal"
    )
    assert (
        _resolve_field(
            label="Terms and Privacy Declaration",
            tag="select",
            options=[{"value": "agree", "text": "I Agree"}],
            vault_entries=poisoned_vault,
        ).action
        == "block_legal"
    )
    assert (
        _resolve_field(
            label="Electronic Signature (type your name to sign)",
            input_type="text",
            vault_entries=poisoned_vault,
        ).action
        == "block_legal"
    )

    # Verified profile fields + full_name negative guards
    res_name = _resolve_field(label="Full Name *")
    assert res_name.action == "fill" and res_name.value == "Amaan Gulzar Chandiwala"
    assert _resolve_field(label="Company Name").action == "flag_unknown"
    assert _resolve_field(label="Manager Name").action == "flag_unknown"

    # Optional blank profile fields never invent placeholders like "(Add in Profile tab)"
    for opt_label in (
        "LinkedIn Profile URL",
        "Current CTC (INR)",
        "Expected CTC (INR)",
        "Graduation Month",
        "Do you require visa sponsorship?",
    ):
        r = _resolve_field(label=opt_label)
        assert r.action in ("flag_unknown", "skip_blank_optional")
        assert r.value is None

    # Jurisdiction guard: non-India work authorization must NOT fill India work_authorization
    us_wa = _resolve_field(label="Are you authorized to work in the United States?")
    assert us_wa.action == "flag_unknown"
    assert us_wa.value is None

    # Non-India <select> work authorization is flagged unknown, whereas India <select> matches
    us_wa_sel = _resolve_field(
        label="Work Authorization",
        tag="select",
        options=[
            {"value": "", "text": "Select..."},
            {"value": "us_yes", "text": "Authorized to work in the United States"},
            {"value": "no", "text": "No"},
        ],
    )
    assert us_wa_sel.action == "flag_unknown"

    in_wa_sel = _resolve_field(
        label="Work Authorization (India)",
        tag="select",
        options=[
            {"value": "", "text": "Select..."},
            {"value": "yes_india", "text": "Authorized to work in India"},
            {"value": "no", "text": "No"},
        ],
    )
    assert in_wa_sel.action == "fill"

    # Vault lookup: exact match + >=3 token Jaccard >= 0.85, rejects short or salary vs exp mismatch
    vault = [
        {
            "vault_id": "v_ctc",
            "question_norm": "expected annual ctc in inr",
            "aliases_json": '["expected ctc inr"]',
            "answer_value": "12 LPA",
        }
    ]
    assert lookup_vault_match("Expected CTC (INR)", vault)["vault_id"] == "v_ctc"
    assert lookup_vault_match("Expected annual CTC in INR *", vault)["vault_id"] == "v_ctc"
    assert lookup_vault_match("Years of experience in Python", vault) is None
    assert lookup_vault_match("CTC", vault) is None


@pytest.mark.parametrize(
    ("company_key", "company_name", "to_email"),
    [
        ("fractal", "Fractal Analytics", "hiring@fractal.ai"),
        ("cleartax", "ClearTax", "careers@cleartax.in"),
        ("c5i", "C5i (Course5i)", "careers@c5i.ai"),
        ("mathco", "MathCo", "campus.hiring@mathco.com"),
        ("latentview", "LatentView Analytics", "tag@latentview.com"),
        ("tigeranalytics", "Tiger Analytics", "careers@tigeranalytics.com"),
    ],
)
def test_emailed_company_block_in_guard_and_gmail_sync(company_key: str, company_name: str, to_email: str):
    blocked, reason = is_emailed_company_blocked(
        company_key=company_key,
        company_name=company_name,
        to_email=to_email,
    )
    assert blocked is True
    assert reason

    res = create_gmail_draft(
        to_email=to_email,
        subject="Application",
        markdown_body="Hello",
        company_key=company_key,
        company_name=company_name,
    )
    assert res["ok"] is False
    assert res.get("blocked") is True


def test_emailed_company_allows_non_blocked_company():
    blocked, _ = is_emailed_company_blocked(
        company_key="sarvam",
        company_name="Sarvam AI",
        to_email="careers@sarvam.ai",
    )
    assert blocked is False


class _FakeRunner:
    """In-memory runner test double implementing BrowserRunner public API."""

    def __init__(self, store: JobStore, cfg: Config) -> None:
        self.store = store
        self.config = cfg
        self.runner_state = "idle"
        self.active_queue_id: str | None = None
        self.active_job_id: str | None = None
        self.last_message = "Idle"
        self.shutdown_called = False

    def status(self) -> dict[str, Any]:
        return {
            "runner_state": self.runner_state,
            "active_queue_id": self.active_queue_id,
            "active_job_id": self.active_job_id,
            "last_message": self.last_message,
        }

    async def start_queue(self, queue_ids: list[str] | None = None) -> dict[str, Any]:
        if self.runner_state not in ("idle", "error"):
            raise RuntimeError("Runner is already active or paused.")
        nxt = self.store.get_next_queued_item()
        if not nxt:
            self.runner_state = "idle"
            self.active_queue_id = None
            self.active_job_id = None
            self.last_message = "Queue is empty"
            return self.status()
        self.active_queue_id = nxt["queue_id"]
        self.active_job_id = nxt["job_id"]
        self.runner_state = "paused_review"
        self.last_message = "Paused before Submit"
        self.store.update_queue_item(
            nxt["queue_id"],
            state="paused_review",
            checkpoint_reason="Ready for human review",
            detected_ats="ashby",
            target_url=nxt["url"],
            fill_report={
                "ats": "ashby",
                "submit_button_detected": True,
                "submit_clicked": False,
                "filled_fields": [],
                "mismatch_fields": [],
                "unknown_fields": [],
                "legal_blocked_fields": [],
            },
        )
        return self.status()

    async def refill_current(self) -> dict[str, Any]:
        if not self.active_queue_id or not self.runner_state.startswith("paused"):
            raise RuntimeError("No active paused queue item.")
        self.runner_state = "paused_review"
        self.last_message = "Re-filled current page"
        return self.status()

    async def mark_applied_and_next(self, *, capture_screenshot: bool = True, notes: str | None = None) -> dict[str, Any]:
        if not self.active_queue_id or not self.runner_state.startswith("paused"):
            raise RuntimeError("No active paused queue item.")
        shot_name = ""
        if capture_screenshot:
            self.config.audit_screenshots_dir.mkdir(parents=True, exist_ok=True)
            shot_name = f"{self.active_job_id}_proof.png"
            (self.config.audit_screenshots_dir / shot_name).write_bytes(b"\x89PNG\r\n\x1a\n")
        self.store.mark_queue_job_applied(self.active_queue_id, screenshot_path=shot_name, notes=notes)
        self.runner_state = "idle"
        self.active_queue_id = None
        self.active_job_id = None
        return await self.start_queue()

    async def skip_and_next(self, *, reason: str = "") -> dict[str, Any]:
        if not self.active_queue_id or not self.runner_state.startswith("paused"):
            raise RuntimeError("No active paused queue item.")
        self.store.update_queue_item(self.active_queue_id, state="skipped", checkpoint_reason=reason or "Skipped by user")
        self.runner_state = "idle"
        self.active_queue_id = None
        self.active_job_id = None
        return await self.start_queue()

    async def stop(self) -> dict[str, Any]:
        if self.active_queue_id:
            self.store.update_queue_item(self.active_queue_id, state="queued", checkpoint_reason="Stopped by user")
        self.runner_state = "idle"
        self.active_queue_id = None
        self.active_job_id = None
        self.last_message = "Stopped"
        return self.status()

    async def shutdown(self) -> None:
        self.shutdown_called = True


def test_api_v2_queue_vault_audit_screenshots_and_gmail_409(tmp_path: Path):
    cfg = Config(
        db_path=tmp_path / "jp.db",
        profile_path=tmp_path / "profile.json",
        browser_profile_dir=tmp_path / "bp",
        audit_screenshots_dir=tmp_path / "shots",
    )
    store = JobStore(cfg.db_path, cfg.profile_path)
    store.upsert_jobs([
        _make_job("jp-a1", company_key="sarvam", company_name="Sarvam AI"),
        _make_job("jp-a2", company_key="razorpay", company_name="Razorpay"),
        _make_job("jp-emailed-1", company_key="fractal", company_name="Fractal Analytics"),
        _make_job("jp-emailed-2", company_key="cleartax", company_name="ClearTax"),
        _make_job("jp-emailed-3", company_key="c5i", company_name="C5i"),
        _make_job("jp-emailed-4", company_key="mathco", company_name="MathCo"),
        _make_job("jp-emailed-5", company_key="latentview", company_name="LatentView Analytics"),
        _make_job("jp-emailed-6", company_key="tigeranalytics", company_name="Tiger Analytics"),
    ])
    # Pre-seed a stale paused row to verify lifespan startup recovery
    stale = store.enqueue_jobs(["jp-a2"])[0]
    store.update_queue_item(stale["queue_id"], state="paused_login")
    store.clear_queue(only_done=False)

    runner = _FakeRunner(store, cfg)
    app = create_app(config=cfg, store=store, runner=runner)

    with TestClient(app) as client:
        # Empty queue start returns 200 idle
        r_empty = client.post("/api/queue/start", json={})
        assert r_empty.status_code == 200
        assert r_empty.json().get("runner_state") == "idle" or r_empty.json().get("runner", {}).get("runner_state") == "idle"

        # Enqueue 2 jobs
        r_enq = client.post("/api/queue", json={"job_ids": ["jp-a1", "jp-a2"]})
        assert r_enq.status_code == 200
        q_items = r_enq.json()["items"]
        assert [it["job_id"] for it in q_items] == ["jp-a1", "jp-a2"]

        # Paused actions before start return 409
        assert client.post("/api/queue/refill").status_code == 409
        assert client.post("/api/queue/mark-applied", json={}).status_code == 409
        assert client.post("/api/queue/skip", json={}).status_code == 409

        # Start queue -> active paused_review on jp-a1; duplicate start -> 409
        r_start = client.post("/api/queue/start", json={})
        assert r_start.status_code == 200
        assert client.post("/api/queue/start", json={}).status_code == 409

        # Refill while paused -> 200
        assert client.post("/api/queue/refill").status_code == 200

        # Mark applied on jp-a1 -> advances to jp-a2, saves screenshot
        r_mark1 = client.post("/api/queue/mark-applied", json={"capture_screenshot": True, "notes": "First done"})
        assert r_mark1.status_code == 200
        assert client.get("/api/jobs/jp-a1").json()["status"] == "applied"
        assert client.get("/api/audit-screenshots/jp-a1_proof.png").status_code == 200

        # Path traversal rejection on audit screenshots
        for bad_path in ("../secret.png", "..%2Fsecret.png", "not_an_image.txt", "missing.png"):
            resp_bad = client.get(f"/api/audit-screenshots/{bad_path}")
            assert resp_bad.status_code in (400, 404)

        # Skip jp-a2 -> queue complete -> transitions back to idle
        r_skip = client.post("/api/queue/skip", json={"reason": "Skip test"})
        assert r_skip.status_code == 200
        q_after = client.get("/api/queue").json()
        assert q_after["runner"]["runner_state"] == "idle"
        assert q_after["runner"]["active_queue_id"] is None

        # Delete missing -> 404; delete actively filling -> 409; clear done -> removes applied/skipped
        assert client.delete("/api/queue/nonexistent-q").status_code == 404
        filling_item = client.get("/api/queue").json()["items"][0]
        if filling_item["state"] not in ("running", "filling"):
            store.update_queue_item(filling_item["queue_id"], state="filling")
            assert client.delete(f"/api/queue/{filling_item['queue_id']}").status_code == 409
            store.update_queue_item(filling_item["queue_id"], state="skipped")
        assert client.post("/api/queue/clear", json={"only_done": True}).status_code == 200
        assert client.get("/api/queue").json()["items"] == []

        # Stop resets queued state cleanly
        r_enq2 = client.post("/api/queue", json={"job_ids": ["jp-a2"]})
        assert r_enq2.status_code == 200
        client.post("/api/queue/start", json={})
        assert client.post("/api/queue/stop").status_code == 200
        q_stopped = client.get("/api/queue").json()
        assert q_stopped["runner"]["runner_state"] == "idle"
        assert q_stopped["items"][0]["state"] == "queued"

        # Answer Vault endpoints
        assert client.post("/api/vault", json={"question": "", "answer": "x"}).status_code == 400
        rv = client.post("/api/vault", json={"question": "Notice Period", "answer": "Immediate", "last_company": "Sarvam AI"})
        assert rv.status_code == 200
        vid = rv.json().get("vault_id") or rv.json()["item"]["vault_id"]
        assert len(client.get("/api/vault", params={"search": "Notice"}).json()["items"]) == 1
        assert client.delete(f"/api/vault/{vid}").status_code == 200
        assert client.delete(f"/api/vault/{vid}").status_code == 404

        # Audit log endpoint
        assert len(client.get("/api/audit", params={"job_id": "jp-a1"}).json()["events"]) >= 2

        # All 6 already-emailed companies return HTTP 409 on gmail-draft
        for eid in ("jp-emailed-1", "jp-emailed-2", "jp-emailed-3", "jp-emailed-4", "jp-emailed-5", "jp-emailed-6"):
            r_409 = client.post(f"/api/jobs/{eid}/gmail-draft", json={"to_email": "careers@example.com"})
            assert r_409.status_code == 409

    assert runner.shutdown_called is True


def test_lifespan_recovers_stale_queue_items(tmp_path: Path):
    cfg = Config(db_path=tmp_path / "jp.db", profile_path=tmp_path / "profile.json")
    store = JobStore(cfg.db_path, cfg.profile_path)
    store.upsert_jobs([_make_job("jp-stale")])
    q = store.enqueue_jobs(["jp-stale"])[0]
    store.update_queue_item(q["queue_id"], state="paused_captcha")

    app = create_app(config=cfg, store=store, runner=_FakeRunner(store, cfg))
    with TestClient(app) as client:
        items = client.get("/api/queue").json()["items"]
        assert items[0]["state"] == "queued"
