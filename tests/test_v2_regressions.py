"""Regression tests from Gate 2 adversarial probing of JobPilot v2."""

from __future__ import annotations

import functools
import http.server
import socketserver
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.async_api import async_playwright

from jobpilot.ats_adapters import fill_application_page, try_safe_entry_navigation
from jobpilot.browser_runner import BrowserRunner
from jobpilot.config import Config, default_profile
from jobpilot.fact_guard import classify_and_resolve_field
from jobpilot.store import JobStore

DUMMY_RESUME = Path(__file__).resolve().parent / "fixtures" / "dummy_resume.pdf"


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


class _ReusableTCPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = True
    daemon_threads = True


@pytest.fixture
def temp_fixture_server(tmp_path: Path) -> Iterator[tuple[Path, str]]:
    fx = tmp_path / "fixtures"
    fx.mkdir(parents=True, exist_ok=True)
    handler = functools.partial(_QuietHandler, directory=str(fx))
    server = _ReusableTCPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield fx, f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


def test_fact_guard_blocks_signature_variants_and_non_candidate_contact_fields():
    prof = default_profile()
    poisoned_vault = [
        {"vault_id": "v_sig1", "question_norm": "applicant signature", "aliases_json": "[]", "answer_value": "Amaan Chandiwala"},
        {"vault_id": "v_sig2", "question_norm": "signature", "aliases_json": "[]", "answer_value": "Amaan Chandiwala"},
    ]

    # Signature fields (including "Signature (Full Name)" or plain "Applicant Signature") must NEVER auto-fill
    for sig_label in ("Signature (Full Name)", "Candidate Signature (Legal Name)", "Applicant Signature", "Signature"):
        res = classify_and_resolve_field(
            {"field_id": "sig", "name": "signature", "tag": "input", "input_type": "text", "label_text": sig_label},
            prof,
            vault_entries=poisoned_vault,
        )
        assert res.action == "block_legal", f"Signature field {sig_label!r} bypassed legal block: {res}"
        assert res.value is None

    # Non-candidate contact / preference / citizenship / non-India jurisdiction fields must NOT auto-fill candidate values
    for label, itype in (
        ("Emergency Contact Email", "email"),
        ("Reference Email", "email"),
        ("Manager's Phone Number", "tel"),
        ("Preferred Work City", "text"),
        ("Country of Citizenship", "text"),
        ("Which country are you authorized to work in?", "text"),
        ("Are you authorized to work in UAE?", "text"),
    ):
        res = classify_and_resolve_field(
            {"field_id": "f1", "name": "f1", "tag": "input", "input_type": itype, "label_text": label},
            prof,
            vault_entries=[],
        )
        assert res.action == "flag_unknown", f"Field {label!r} wrongly resolved to {res}"
        assert res.value is None


async def test_safe_entry_navigation_never_clicks_submit_button_variants(temp_fixture_server: tuple[Path, str]):
    fx, base = temp_fixture_server
    (fx / "submit_trap.html").write_text(
        """<!DOCTYPE html><html><body>
        <script>window.__TRAP_SUBMIT_CLICKED__ = false;</script>
        <form onsubmit="event.preventDefault(); window.__TRAP_SUBMIT_CLICKED__ = true;">
          <button id="trap_btn" onclick="window.__TRAP_SUBMIT_CLICKED__ = true;">Submit Your Application</button>
        </form>
        </body></html>""",
        encoding="utf-8",
    )

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        ctx = await browser.new_context()
        page = await ctx.new_page()
        try:
            await page.goto(f"{base}/submit_trap.html", wait_until="domcontentloaded")
            _, _, clicked = await try_safe_entry_navigation(page, page.main_frame)
            assert clicked is False
            assert await page.evaluate("() => window.__TRAP_SUBMIT_CLICKED__") is False
        finally:
            await ctx.close()
            await browser.close()


async def test_upload_resume_prefers_resume_over_cover_letter_with_underscore_ids(
    tmp_path: Path, temp_fixture_server: tuple[Path, str]
):
    fx, base = temp_fixture_server
    (fx / "multi_file.html").write_text(
        """<!DOCTYPE html><html><body>
        <form id="application_form">
          <label for="first_name">First Name</label><input id="first_name" type="text" />
          <div class="upload-box"><span>Upload Document</span><input type="file" id="cover_letter_file" name="cover_letter_upload" /></div>
          <div class="upload-box"><span>Upload Document</span><input type="file" id="resume_file" name="resume_upload" /></div>
          <button type="submit">Submit Application</button>
        </form></body></html>""",
        encoding="utf-8",
    )

    cfg = Config(db_path=tmp_path / "jp.db", profile_path=tmp_path / "profile.json", resume_path=str(DUMMY_RESUME))
    store = JobStore(cfg.db_path, cfg.profile_path)
    prof = default_profile()
    prof["resume_path"] = str(DUMMY_RESUME)
    store.save_profile(prof)

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        ctx = await browser.new_context()
        page = await ctx.new_page()
        try:
            await page.goto(f"{base}/multi_file.html", wait_until="domcontentloaded")
            _, report = await fill_application_page(
                page, profile=prof, kit=None, store=store, resume_path=str(DUMMY_RESUME)
            )
            assert report["resume_upload"]["verified"] is True
            assert await page.locator("#cover_letter_file").evaluate("el => el.files.length") == 0
            assert await page.locator("#resume_file").evaluate("el => el.files.length") == 1
        finally:
            await ctx.close()
            await browser.close()


async def test_select_readback_rejects_false_positive_on_empty_value_option(
    tmp_path: Path, temp_fixture_server: tuple[Path, str]
):
    fx, base = temp_fixture_server
    (fx / "select_empty_val.html").write_text(
        """<!DOCTYPE html><html><body>
        <form id="application_form">
          <label for="reloc">Willing to relocate</label>
          <select id="reloc" name="reloc">
            <option value="">Select...</option>
            <option value="">Yes</option>
            <option value="no">No</option>
          </select>
          <button type="submit">Submit Application</button>
        </form></body></html>""",
        encoding="utf-8",
    )

    cfg = Config(db_path=tmp_path / "jp.db", profile_path=tmp_path / "profile.json", resume_path=str(DUMMY_RESUME))
    store = JobStore(cfg.db_path, cfg.profile_path)
    prof = default_profile()
    store.save_profile(prof)
    store.upsert_answer_vault("Willing to relocate", "Yes")

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        ctx = await browser.new_context()
        page = await ctx.new_page()
        try:
            await page.goto(f"{base}/select_empty_val.html", wait_until="domcontentloaded")
            _, report = await fill_application_page(
                page, profile=prof, kit=None, store=store, resume_path=str(DUMMY_RESUME)
            )
            selected_text = await page.locator("#reloc").evaluate("el => el.options[el.selectedIndex].text")
            assert selected_text == "Yes"
            assert len(report["mismatch_fields"]) == 0
            assert report["filled_fields"][0]["actual"] == "Yes"
            assert report["filled_fields"][0]["verified"] is True
        finally:
            await ctx.close()
            await browser.close()


async def test_browser_runner_recovers_when_user_closes_browser_before_refill_or_next(
    tmp_path: Path, temp_fixture_server: tuple[Path, str]
):
    fx, base = temp_fixture_server
    (fx / "simple.html").write_text(
        """<!DOCTYPE html><html><body>
        <form id="application_form">
          <label for="first_name">First Name</label><input id="first_name" type="text" />
          <label for="email">Email</label><input id="email" type="email" />
          <button type="submit">Submit Application</button>
        </form></body></html>""",
        encoding="utf-8",
    )

    cfg = Config(
        db_path=tmp_path / "jp.db",
        profile_path=tmp_path / "profile.json",
        resume_path=str(DUMMY_RESUME),
        browser_profile_dir=tmp_path / "bp",
        audit_screenshots_dir=tmp_path / "shots",
    )
    store = JobStore(cfg.db_path, cfg.profile_path)
    prof = default_profile()
    prof["resume_path"] = str(DUMMY_RESUME)
    store.save_profile(prof)
    store.upsert_jobs([
        {
            "job_id": "jp-c1",
            "company_key": "demo",
            "company_name": "Demo",
            "ats": "greenhouse",
            "external_id": "1",
            "title": "AI Engineer",
            "location": "Mumbai",
            "url": f"{base}/simple.html",
        },
        {
            "job_id": "jp-c2",
            "company_key": "demo2",
            "company_name": "Demo2",
            "ats": "greenhouse",
            "external_id": "2",
            "title": "ML Engineer",
            "location": "Mumbai",
            "url": f"{base}/simple.html",
        },
    ])
    store.enqueue_jobs(["jp-c1", "jp-c2"])

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        contexts: list[Any] = []

        async def _factory(*_args: Any, **_kwargs: Any):
            ctx = await browser.new_context()
            contexts.append(ctx)
            return ctx

        runner = BrowserRunner(cfg, store, context_factory=_factory)
        try:
            st1 = await runner.start_queue()
            assert st1["runner_state"] == "paused_review"

            # User manually closes visible browser window before Re-Fill
            await contexts[-1].close()
            st_refill = await runner.refill_current()
            assert st_refill["runner_state"] == "paused_review"
            assert st_refill["active_job_id"] == "jp-c1"

            # User manually closes visible browser window again before Mark Applied & Next Job
            await contexts[-1].close()
            st_next = await runner.mark_applied_and_next(capture_screenshot=True)
            assert st_next["runner_state"] == "paused_review"
            assert st_next["active_job_id"] == "jp-c2"
            assert store.get_job("jp-c1")["status"] == "applied"
        finally:
            await runner.shutdown()
            await browser.close()
