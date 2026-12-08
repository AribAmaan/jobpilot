"""Automated unit & API tests for JobPilot."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from jobpilot.api import create_app
from jobpilot.config import Config, default_profile
from jobpilot.discovery import (
    DiscoveryResult,
    _parse_direct_ats_url,
    is_safe_http_url,
    strip_html,
)
from jobpilot.registry import KNOWN_COMPANIES, find_known_company
from jobpilot.scorer import score_job
from jobpilot.store import JobStore
from jobpilot.tailor import generate_apply_kit


def test_url_safety_and_html_strip():
    assert is_safe_http_url("https://boards.greenhouse.io/stripe/jobs/123") is True
    assert is_safe_http_url("http://127.0.0.1:8010") is True
    assert is_safe_http_url("javascript:alert(1)") is False
    assert is_safe_http_url("data:text/html,<script>") is False
    assert is_safe_http_url("") is False

    cleaned = strip_html("<p>Hello &amp; <b>world</b></p><ul><li>Python</li><li>FastAPI</li></ul>")
    assert "Hello & world" in cleaned
    assert "Python" in cleaned
    assert "<" not in cleaned


def test_registry_and_direct_ats_url_parsing():
    assert find_known_company("Sarvam") is not None
    assert find_known_company("razorpay").slug == "razorpaysoftwareprivatelimited"
    assert find_known_company("google india").ats == "portal"
    assert len(KNOWN_COMPANIES) >= 60

    assert _parse_direct_ats_url("https://boards.greenhouse.io/acme/jobs/12")[:2] == ("greenhouse", "acme")
    assert _parse_direct_ats_url("https://jobs.ashbyhq.com/composio")[:2] == ("ashby", "composio")
    assert _parse_direct_ats_url("https://jobs.lever.co/meesho")[:2] == ("lever", "meesho")


def test_scorer_ranks_india_entry_ai_high_and_flags_senior():
    prof = default_profile()
    hi = score_job(
        title="AI Engineer — New Grad (2026)",
        location="Mumbai, India",
        description="Build LangGraph multi-agent MCP workflows with FastAPI, Python, Docker, and RAG using pgvector.",
        profile=prof,
    )
    assert hi["score"] >= 80
    assert hi["is_india"] is True
    assert hi["is_entry_level"] is True
    assert hi["seniority_warning"] == ""
    assert hi["recommended_projects"][0]["id"] in ("cidoctor", "mnemo")

    gst = score_job(
        title="ML Engineer - Document AI & OCR",
        location="Bengaluru, India",
        description="Extract Hindi and Marathi GST invoices using OpenCV, VLM, PyTorch, LightGBM calibration.",
        profile=prof,
    )
    assert gst["recommended_projects"][0]["id"] == "indicdoc"

    sen = score_job(
        title="Staff Software Engineer",
        location="San Francisco, CA",
        description="Requires 10+ years of experience in distributed systems.",
        profile=prof,
    )
    assert sen["seniority_warning"] != ""
    assert sen["score"] < hi["score"]


def test_store_upsert_preserves_user_status_notes_and_kit(tmp_path: Path):
    store = JobStore(tmp_path / "jp.db", tmp_path / "profile.json")
    job = {
        "job_id": "jp-abc123",
        "company_key": "acme",
        "company_name": "Acme AI",
        "ats": "ashby",
        "external_id": "99",
        "title": "Junior AI Engineer",
        "location": "Mumbai, India",
        "url": "https://jobs.ashbyhq.com/acme/99",
        "description": "Python FastAPI LangGraph",
        "is_india": True,
        "is_remote": False,
        "is_entry_level": True,
        "score": 88,
        "matched_skills": ["python", "fastapi", "langgraph"],
        "recommended_projects": [],
        "reasons": ["Direct match"],
    }
    ins, upd = store.upsert_jobs([job])
    assert (ins, upd) == (1, 0)
    store.update_job("jp-abc123", status="applied", notes="Sent via referral")
    kit = generate_apply_kit(job, store.get_profile(), Config())
    store.save_kit("jp-abc123", kit, promote_status=True)

    # Re-scan updates title/score WITHOUT wiping 'applied' status, notes, or kit!
    job2 = {**job, "title": "Junior AI Engineer (Updated)", "score": 92}
    ins2, upd2 = store.upsert_jobs([job2])
    assert (ins2, upd2) == (0, 1)
    saved = store.get_job("jp-abc123")
    assert saved is not None
    assert saved["status"] == "applied"
    assert saved["notes"] == "Sent via referral"
    assert saved["score"] == 92
    assert saved["kit"] is not None
    assert "Acme AI" in saved["kit"]["cover_note"]


def test_api_scan_manual_job_and_extension_lookup(tmp_path: Path, monkeypatch):
    def fake_discover(query: str) -> DiscoveryResult:
        return DiscoveryResult(
            company_key="demoai",
            company_name="Demo AI",
            ats="ashby",
            slug="demoai",
            careers_url="https://jobs.ashbyhq.com/demoai",
            public_email="careers@demo.ai",
            note="mock",
            jobs=[
                {
                    "job_id": "jp-demo-1",
                    "company_key": "demoai",
                    "company_name": "Demo AI",
                    "ats": "ashby",
                    "external_id": "d1",
                    "title": "Entry-Level AI Engineer",
                    "location": "Bengaluru, India",
                    "department": "AI",
                    "url": "https://jobs.ashbyhq.com/demoai/d1",
                    "description": "Python, FastAPI, Kafka, Redis, Kubernetes, LLM guardrails",
                    "posted_at": "2026-12-07",
                }
            ],
        )

    monkeypatch.setattr("jobpilot.api.discover_and_fetch_company", fake_discover)
    cfg = Config(db_path=tmp_path / "jp.db", profile_path=tmp_path / "prof.json")
    app = create_app(config=cfg)
    client = TestClient(app)

    assert client.get("/").status_code == 200
    assert client.get("/api/health").json()["status"] == "ok"

    scan = client.post("/api/scan", json={"companies": "Demo AI", "auto_prepare_top": 2})
    assert scan.status_code == 200
    assert scan.json()["results"][0]["kits_prepared"] == 1

    jobs = client.get("/api/jobs?india_or_remote=true").json()["jobs"]
    assert len(jobs) == 1
    assert jobs[0]["status"] == "kit_ready"

    # Reject unsafe javascript: URL on manual job creation
    bad = client.post("/api/jobs/manual", json={"company_name": "X", "title": "Y", "url": "javascript:alert(1)"})
    assert bad.status_code == 400

    # Extension endpoint matches open job tab URL and returns tailored cover note
    ext = client.get("/api/extension/profile", params={"url": "https://jobs.ashbyhq.com/demoai/d1?ref=li"})
    assert ext.status_code == 200
    assert ext.json()["matched_job"]["company_name"] == "Demo AI"
    assert "Sentinel" in ext.json()["cover_note"]
