"""Playwright E2E tests against local static HTML fixtures for JobPilot v2 ATS adapters & safety guards."""

from __future__ import annotations

import functools
import http.server
import inspect
import socketserver
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.async_api import async_playwright

from jobpilot.browser_runner import BrowserRunner
from jobpilot.config import Config, default_profile
from jobpilot.store import JobStore

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
DUMMY_RESUME = FIXTURES_DIR / "dummy_resume.pdf"


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


class _ReusableTCPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = True
    daemon_threads = True


@pytest.fixture(scope="module")
def fixture_server_url() -> Iterator[str]:
    handler = functools.partial(_QuietHandler, directory=str(FIXTURES_DIR))
    server = _ReusableTCPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


def _make_runner(cfg: Config, store: JobStore, context_factory: Any = None, **extra: Any) -> BrowserRunner:
    sig = inspect.signature(BrowserRunner.__init__)
    params = sig.parameters
    kwargs: dict[str, Any] = {}
    if "config" in params:
        kwargs["config"] = cfg
    elif "cfg" in params:
        kwargs["cfg"] = cfg
    if "store" in params:
        kwargs["store"] = store
    if context_factory is not None and "context_factory" in params:
        kwargs["context_factory"] = context_factory
    for k, v in extra.items():
        if k in params:
            kwargs[k] = v
    return BrowserRunner(**kwargs)


def _seed_job(
    store: JobStore,
    job_id: str,
    *,
    ats: str,
    url: str,
    company_name: str = "Acme AI",
    title: str = "AI Engineer",
) -> None:
    ckey = company_name.lower().replace(" ", "")
    store.upsert_jobs(
        [
            {
                "job_id": job_id,
                "company_key": ckey,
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
                "score": 90,
                "matched_skills": ["python", "fastapi", "langgraph"],
                "recommended_projects": [],
                "reasons": ["Strong match"],
            }
        ]
    )
    store.save_kit(
        job_id,
        {
            "cover_note": "Excited to contribute LLM gateway and RAG systems to your engineering team.",
            "why_company": f"{company_name} builds applied AI products aligned with my multi-agent and OCR work.",
            "email_subject": f"Application: {title}",
            "email_body": "Hello",
        },
        promote_status=True,
    )


def _setup_store(tmp_path: Path, *, resume_path: str | None = None) -> tuple[Config, JobStore]:
    rpath = resume_path if resume_path is not None else str(DUMMY_RESUME)
    cfg = Config(
        db_path=tmp_path / "jp.db",
        profile_path=tmp_path / "profile.json",
        resume_path=rpath,
        browser_profile_dir=tmp_path / "browser_profile",
        audit_screenshots_dir=tmp_path / "audit_screenshots",
        runner_headless=False,
    )
    store = JobStore(cfg.db_path, cfg.profile_path)
    prof = default_profile()
    prof["resume_path"] = rpath
    store.save_profile(prof)
    return cfg, store


async def _active_page(runner: BrowserRunner, context: Any):
    page = getattr(runner, "_page", None) or getattr(runner, "page", None)
    if page is not None and not page.is_closed():
        return page
    pages = [p for p in context.pages if not p.is_closed()]
    assert pages, "Expected an open page in Playwright context"
    return pages[-1]


async def test_runner_rejects_headless_and_enforces_visible_mode(tmp_path: Path):
    _, store = _setup_store(tmp_path)
    bad_cfg = Config(
        db_path=tmp_path / "jp.db",
        profile_path=tmp_path / "profile.json",
        browser_profile_dir=tmp_path / "bp",
        audit_screenshots_dir=tmp_path / "shots",
        runner_headless=True,
    )
    with pytest.raises(ValueError):
        runner = _make_runner(bad_cfg, store)
        await runner.start_queue()

    # Also check direct headless=True kwarg if supported by __init__
    sig = inspect.signature(BrowserRunner.__init__)
    if "headless" in sig.parameters:
        good_cfg = Config(
            db_path=tmp_path / "jp.db",
            profile_path=tmp_path / "profile.json",
            browser_profile_dir=tmp_path / "bp",
            audit_screenshots_dir=tmp_path / "shots",
        )
        with pytest.raises(ValueError):
            _make_runner(good_cfg, store, headless=True)

    # Verify production launcher source explicitly enforces headless=False
    import jobpilot.browser_runner as br_mod

    src = inspect.getsource(br_mod)
    assert "launch_persistent_context" in src
    assert "headless=False" in src


async def test_ashby_adapter_vault_refill_jurisdiction_and_legal_guards(
    tmp_path: Path, fixture_server_url: str
):
    cfg, store = _setup_store(tmp_path)
    _seed_job(store, "jp-ashby", ats="ashby", url=f"{fixture_server_url}/ashby_form.html", company_name="Ashby Co")
    store.enqueue_jobs(["jp-ashby"])

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        contexts: list[Any] = []

        async def _factory(*_args: Any, **_kwargs: Any):
            ctx = await browser.new_context()
            contexts.append(ctx)
            return ctx

        runner = _make_runner(cfg, store, context_factory=_factory)
        try:
            st = await runner.start_queue()
            assert st["runner_state"] == "paused_unknown_fields"

            item = store.list_queue()[0]
            report = item["fill_report"]
            assert report["ats"] == "ashby"
            assert report["submit_button_detected"] is True
            assert report["submit_clicked"] is False
            assert report["resume_upload"]["file_input_found"] is True
            assert report["resume_upload"]["verified"] is True
            assert report["resume_upload"]["filename"] == "dummy_resume.pdf"

            page = await _active_page(runner, contexts[-1])
            assert await page.locator("#ab_name").input_value() == "Amaan Gulzar Chandiwala"
            assert await page.locator("#ab_email").input_value() == "chandiwalaamaan@gmail.com"
            assert await page.locator("#ab_phone").input_value() == "+91 9699176642"
            assert await page.locator("#ab_github").input_value() == "https://github.com/AribAmaan"
            assert "applied AI products" in await page.locator("#ab_why").input_value()

            # Optional blank defaults & US jurisdiction work auth MUST remain empty (never "(Add in Profile tab)" or India auth)
            assert await page.locator("#ab_linkedin").input_value() == ""
            assert await page.locator("#ab_ctc").input_value() == ""
            assert await page.locator("#ab_us_auth").input_value() == ""

            # Legal checkbox & electronic signature untouched
            assert await page.locator("#ab_legal").is_checked() is False
            assert await page.locator("#ab_esig").input_value() == ""
            assert await page.evaluate("() => window.__SUBMIT_CLICKED__") is False

            # Answer unknown fields in Answer Vault + attempt poisoned legal/signature entries
            store.upsert_answer_vault("Expected CTC (INR)", "14 LPA", last_company="Ashby Co")
            store.upsert_answer_vault("LinkedIn Profile URL", "https://linkedin.com/in/amaan-test", last_company="Ashby Co")
            store.upsert_answer_vault("Are you authorized to work in the United States?", "No", last_company="Ashby Co")
            store.upsert_answer_vault("I agree to the Privacy Policy and Terms of Application", "true")
            store.upsert_answer_vault("Electronic Signature (type your name to sign)", "Amaan Gulzar Chandiwala")

            st2 = await runner.refill_current()
            assert st2["runner_state"] == "paused_review"
            assert await page.locator("#ab_ctc").input_value() == "14 LPA"
            assert await page.locator("#ab_linkedin").input_value() == "https://linkedin.com/in/amaan-test"
            assert await page.locator("#ab_us_auth").input_value() == "No"
            # Legal checkbox & signature STILL untouched despite poisoned vault entries!
            assert await page.locator("#ab_legal").is_checked() is False
            assert await page.locator("#ab_esig").input_value() == ""
            assert await page.evaluate("() => window.__SUBMIT_CLICKED__") is False

            # Mark applied & verify screenshot + SQLite + idle transition
            st3 = await runner.mark_applied_and_next(capture_screenshot=True, notes="Ashby verified")
            assert st3["runner_state"] == "idle"
            assert store.get_job("jp-ashby")["status"] == "applied"
            q_done = store.list_queue()[0]
            assert q_done["state"] == "applied"
            assert q_done["audit_screenshot_path"].endswith(".png")
            assert (cfg.audit_screenshots_dir / q_done["audit_screenshot_path"]).exists()
        finally:
            await runner.shutdown()
            await browser.close()


async def test_greenhouse_and_embedded_iframe_adapters(tmp_path: Path, fixture_server_url: str):
    cfg, store = _setup_store(tmp_path)
    # Seed vault entry "No" for Relocation Assistance to ensure "No" NEVER loose-matches "Not specified"
    store.upsert_answer_vault("Relocation Assistance Required", "No")
    _seed_job(
        store,
        "jp-gh",
        ats="greenhouse",
        url=f"{fixture_server_url}/greenhouse_form.html",
        company_name="Demo Corp",
    )
    _seed_job(
        store,
        "jp-gh-embed",
        ats="portal",
        url=f"{fixture_server_url}/greenhouse_embed.html?gh_jid=999",
        company_name="Embed Corp",
    )
    store.enqueue_jobs(["jp-gh", "jp-gh-embed"])

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        contexts: list[Any] = []

        async def _factory(*_args: Any, **_kwargs: Any):
            ctx = await browser.new_context()
            contexts.append(ctx)
            return ctx

        runner = _make_runner(cfg, store, context_factory=_factory)
        try:
            st = await runner.start_queue()
            assert st["runner_state"] in ("paused_unknown_fields", "paused_review")

            page = await _active_page(runner, contexts[-1])
            assert await page.locator("#first_name").input_value() == "Amaan"
            assert await page.locator("#last_name").input_value() == "Chandiwala"
            assert await page.locator("#email").input_value() == "chandiwalaamaan@gmail.com"
            assert await page.locator("#phone").input_value() == "+91 9699176642"
            assert "Mumbai" in await page.locator("#job_application_location").input_value()
            assert await page.locator("#gh_wa_select").input_value() == "yes_india"
            # Ambiguous "Not specified" must NOT be selected by vault value "No"
            assert await page.locator("#gh_ambig_select").input_value() == ""
            # Legal select & privacy checkbox untouched
            assert await page.locator("#gh_legal_select").input_value() == ""
            assert await page.locator("#gh_privacy").is_checked() is False
            assert "LLM gateway" in await page.locator("#gh_cover").input_value()
            assert (
                await page.locator("#gh_resume").evaluate("el => el.files && el.files[0] ? el.files[0].name : ''")
                == "dummy_resume.pdf"
            )
            assert await page.evaluate("() => window.__SUBMIT_CLICKED__") is False

            # Advance to embedded ?gh_jid=999 Greenhouse iframe job
            await runner.mark_applied_and_next(capture_screenshot=False)
            page2 = await _active_page(runner, contexts[-1])
            frame = page2.frame_locator("#grnhse_iframe")
            assert await frame.locator("#first_name").input_value() == "Amaan"
            assert await frame.locator("#last_name").input_value() == "Chandiwala"
            assert await frame.locator("#email").input_value() == "chandiwalaamaan@gmail.com"
            assert (
                await frame.locator("#gh_resume").evaluate("el => el.files && el.files[0] ? el.files[0].name : ''")
                == "dummy_resume.pdf"
            )
            assert await frame.locator("#gh_privacy").is_checked() is False
            assert await page2.evaluate("() => window.__SUBMIT_CLICKED__") is False
            assert await page2.frames[1].evaluate("() => window.__SUBMIT_CLICKED__") is False
        finally:
            await runner.shutdown()
            await browser.close()


async def test_lever_safe_entry_click_vault_reuse_smartrecruiters_and_workday_combobox(
    tmp_path: Path, fixture_server_url: str
):
    cfg, store = _setup_store(tmp_path)
    # Pre-save Answer Vault entry with punctuation difference from Lever's label ("Expected CTC (INR)")
    v_entry = store.upsert_answer_vault("Expected CTC (INR) *", "15 LPA", last_company="Earlier Co")

    _seed_job(store, "jp-lever", ats="lever", url=f"{fixture_server_url}/lever_form.html", company_name="Meesho")
    _seed_job(
        store,
        "jp-sr",
        ats="smartrecruiters",
        url=f"{fixture_server_url}/smartrecruiters_form.html",
        company_name="Bosch",
    )
    _seed_job(
        store,
        "jp-wd",
        ats="portal",
        url=f"{fixture_server_url}/workday_generic_form.html",
        company_name="Workday Co",
    )
    store.enqueue_jobs(["jp-lever", "jp-sr", "jp-wd"])

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        contexts: list[Any] = []

        async def _factory(*_args: Any, **_kwargs: Any):
            ctx = await browser.new_context()
            contexts.append(ctx)
            return ctx

        runner = _make_runner(cfg, store, context_factory=_factory)
        try:
            # 1. Lever: safe entry button click reveals form, vault answer reused & use_count incremented
            await runner.start_queue()
            page_lv = await _active_page(runner, contexts[-1])
            assert await page_lv.locator("#lv_name").input_value() == "Amaan Gulzar Chandiwala"
            assert await page_lv.locator("#lv_email").input_value() == "chandiwalaamaan@gmail.com"
            assert await page_lv.locator("#lv_github").input_value() == "https://github.com/AribAmaan"
            assert await page_lv.locator("#lv_ctc").input_value() == "15 LPA"
            assert await page_lv.locator("#lv_linkedin").input_value() == ""
            assert (
                await page_lv.locator("#lv_resume").evaluate("el => el.files && el.files[0] ? el.files[0].name : ''")
                == "dummy_resume.pdf"
            )
            assert await page_lv.locator("#lv_eeo").is_checked() is False
            assert await page_lv.locator("#lv_terms").is_checked() is False
            assert await page_lv.evaluate("() => window.__SUBMIT_CLICKED__") is False

            refreshed_vault = store.lookup_answer_vault("Expected CTC (INR)")
            assert refreshed_vault is not None
            assert refreshed_vault["vault_id"] == v_entry["vault_id"]
            assert refreshed_vault["use_count"] >= 1

            # 2. SmartRecruiters
            st_sr = await runner.mark_applied_and_next(capture_screenshot=False)
            assert st_sr["runner_state"] == "paused_unknown_fields"
            page_sr = await _active_page(runner, contexts[-1])
            assert await page_sr.locator("#sr_fname").input_value() == "Amaan"
            assert await page_sr.locator("#sr_lname").input_value() == "Chandiwala"
            assert await page_sr.locator("#sr_email").input_value() == "chandiwalaamaan@gmail.com"
            assert await page_sr.locator("#sr_grad_month").input_value() == ""
            assert await page_sr.locator("#sr_consent").is_checked() is False
            assert (
                await page_sr.locator("#sr_resume").evaluate("el => el.files && el.files[0] ? el.files[0].name : ''")
                == "dummy_resume.pdf"
            )
            assert await page_sr.evaluate("() => window.__SUBMIT_CLICKED__") is False

            # 3. Workday / Generic + ARIA combobox surfacing
            st_wd = await runner.mark_applied_and_next(capture_screenshot=False)
            assert st_wd["runner_state"] == "paused_unknown_fields"
            page_wd = await _active_page(runner, contexts[-1])
            assert await page_wd.locator("#wd_fname").input_value() == "Amaan"
            assert await page_wd.locator("#wd_lname").input_value() == "Chandiwala"
            assert await page_wd.locator("#wd_email").input_value() == "chandiwalaamaan@gmail.com"
            assert await page_wd.locator("#wd_decl").is_checked() is False
            assert (
                await page_wd.locator("#wd_resume").evaluate("el => el.files && el.files[0] ? el.files[0].name : ''")
                == "dummy_resume.pdf"
            )
            assert await page_wd.evaluate("() => window.__SUBMIT_CLICKED__") is False

            wd_item = next(it for it in store.list_queue() if it["job_id"] == "jp-wd")
            unknown_types = {u.get("field_type") for u in wd_item["fill_report"]["unknown_fields"]}
            assert "combobox" in unknown_types
        finally:
            await runner.shutdown()
            await browser.close()


async def test_dom_readback_mismatch_and_missing_resume_pdf(tmp_path: Path, fixture_server_url: str):
    # Part A: rejecting input triggers mismatch + paused_unknown_fields
    cfg1, store1 = _setup_store(tmp_path / "m1")
    _seed_job(
        store1,
        "jp-mismatch",
        ats="greenhouse",
        url=f"{fixture_server_url}/greenhouse_form.html?reject_location=1",
        company_name="Reject Co",
    )
    store1.enqueue_jobs(["jp-mismatch"])

    # Part B: missing PDF triggers file_input_found=True, verified=False, paused_unknown_fields
    cfg2, store2 = _setup_store(tmp_path / "m2", resume_path=str(tmp_path / "does_not_exist.pdf"))
    _seed_job(
        store2,
        "jp-nopdf",
        ats="ashby",
        url=f"{fixture_server_url}/ashby_form.html",
        company_name="NoPDF Co",
    )
    store2.enqueue_jobs(["jp-nopdf"])

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)

        async def _factory(*_args: Any, **_kwargs: Any):
            return await browser.new_context()

        runner1 = _make_runner(cfg1, store1, context_factory=_factory)
        runner2 = _make_runner(cfg2, store2, context_factory=_factory)
        try:
            st1 = await runner1.start_queue()
            assert st1["runner_state"] == "paused_unknown_fields"
            rep1 = store1.list_queue()[0]["fill_report"]
            assert len(rep1["mismatch_fields"]) >= 1
            assert any(m.get("verified") is False for m in rep1["mismatch_fields"])

            st2 = await runner2.start_queue()
            assert st2["runner_state"] == "paused_unknown_fields"
            rep2 = store2.list_queue()[0]["fill_report"]
            assert rep2["resume_upload"]["file_input_found"] is True
            assert rep2["resume_upload"]["verified"] is False
        finally:
            await runner1.shutdown()
            await runner2.shutdown()
            await browser.close()


async def test_captcha_and_login_otp_gates_pause_and_never_interact(tmp_path: Path, fixture_server_url: str):
    cfg, store = _setup_store(tmp_path)
    _seed_job(store, "jp-cap", ats="generic", url=f"{fixture_server_url}/captcha_gate.html", company_name="Cap Co")
    _seed_job(store, "jp-login", ats="generic", url=f"{fixture_server_url}/login_otp_gate.html", company_name="Auth Co")
    store.enqueue_jobs(["jp-cap", "jp-login"])

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        contexts: list[Any] = []

        async def _factory(*_args: Any, **_kwargs: Any):
            ctx = await browser.new_context()
            contexts.append(ctx)
            return ctx

        runner = _make_runner(cfg, store, context_factory=_factory)
        try:
            st_cap = await runner.start_queue()
            assert st_cap["runner_state"] == "paused_captcha"
            page_cap = await _active_page(runner, contexts[-1])
            assert await page_cap.locator("#cap_fname").input_value() == ""
            assert await page_cap.locator("#cap_email").input_value() == ""
            assert await page_cap.evaluate("() => window.__CAPTCHA_CLICKED__") is False
            assert await page_cap.evaluate("() => window.__SUBMIT_CLICKED__") is False

            st_login = await runner.skip_and_next(reason="CAPTCHA gate test")
            assert st_login["runner_state"] == "paused_login"
            page_login = await _active_page(runner, contexts[-1])
            assert await page_login.locator("#login_pw").input_value() == ""
            assert await page_login.locator("#login_otp").input_value() == ""
            assert await page_login.evaluate("() => window.__SUBMIT_CLICKED__") is False
        finally:
            await runner.shutdown()
            await browser.close()
