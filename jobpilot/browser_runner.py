"""Visible-only Playwright persistent Chromium runner with HITL checkpoints and state machine."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

from jobpilot.ats_adapters import fill_application_page
from jobpilot.config import Config
from jobpilot.store import JobStore

NAVIGATION_TIMEOUT_MS = 30_000


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _ts_slug() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _validate_target_url(url: str) -> str:
    clean = (url or "").strip()
    parsed = urlparse(clean)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Unsafe or invalid target URL: {clean!r}")
    return clean


def _is_target_closed_error(exc: BaseException) -> bool:
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    return "targetclosed" in name or "has been closed" in msg or "target closed" in msg


class BrowserRunner:
    """Manages a visible persistent Chromium session for queued HITL job applications."""

    def __init__(
        self,
        config: Config,
        store: JobStore,
        *,
        context_factory: Callable[..., Awaitable[Any]] | None = None,
        headless: bool = False,
    ) -> None:
        if getattr(config, "runner_headless", False) or headless:
            raise ValueError("Headless mode is forbidden by JobPilot safety policy.")

        self.config = config
        self.store = store
        self._context_factory = context_factory

        self.runner_state: str = "idle"
        self.active_queue_id: str | None = None
        self.active_job_id: str | None = None
        self.last_message: str = "Idle"

        self._lock = asyncio.Lock()
        self._playwright: Any = None
        self._context: Any = None
        self._context_closed: bool = False
        self._page: Any = None

    def status(self) -> dict[str, Any]:
        return {
            "runner_state": self.runner_state,
            "active_queue_id": self.active_queue_id,
            "active_job_id": self.active_job_id,
            "last_message": self.last_message,
        }

    def _attach_context(self, ctx: Any) -> Any:
        self._context = ctx
        self._context_closed = False

        def _on_close(*_args: Any, **_kwargs: Any) -> None:
            if self._context is ctx:
                self._context_closed = True
                self._page = None

        if hasattr(ctx, "on"):
            try:
                ctx.on("close", _on_close)
            except Exception:
                pass
        return ctx

    def _invalidate_context(self) -> None:
        self._context = None
        self._context_closed = True
        self._page = None

    def _active_non_closed_page(self) -> Any | None:
        if self._context is None or self._context_closed:
            return None
        try:
            pages = [p for p in self._context.pages if not p.is_closed()]
        except Exception:
            self._invalidate_context()
            return None
        if not pages:
            return None
        if self._page is not None and self._page in pages and not self._page.is_closed():
            return self._page
        return pages[-1]

    async def _ensure_context(self) -> Any:
        if self._context is not None and not self._context_closed:
            return self._context

        self._invalidate_context()

        if self._context_factory is not None:
            ctx = await self._context_factory(self.config)
            return self._attach_context(ctx)

        if getattr(self.config, "runner_headless", False):
            raise ValueError("Headless mode is forbidden by JobPilot safety policy.")

        self.config.browser_profile_dir.mkdir(parents=True, exist_ok=True)
        if self._playwright is None:
            self._playwright = await async_playwright().start()
        ctx = await self._playwright.chromium.launch_persistent_context(
            user_data_dir=str(self.config.browser_profile_dir),
            headless=False,
        )
        return self._attach_context(ctx)

    async def _ensure_page(self) -> Any:
        for attempt in range(2):
            ctx = await self._ensure_context()
            existing = self._active_non_closed_page()
            try:
                if existing is not None:
                    await existing.evaluate("() => 1")
                    self._page = existing
                    return self._page
                page = await ctx.new_page()
                await page.evaluate("() => 1")
                self._page = page
                return self._page
            except PlaywrightError as exc:
                if attempt == 0 and _is_target_closed_error(exc):
                    self._invalidate_context()
                    continue
                raise
        raise RuntimeError("Unable to obtain a live Playwright page.")

    async def _close_browser(self) -> None:
        ctx = self._context
        pw = self._playwright
        self._context = None
        self._context_closed = True
        self._page = None
        self._playwright = None

        if ctx is not None:
            try:
                await ctx.close()
            except Exception:
                pass
        if pw is not None:
            try:
                await pw.stop()
            except Exception:
                pass

    @staticmethod
    def _classify_checkpoint(report: dict[str, Any]) -> tuple[str, str]:
        gate = report.get("gate") or {}
        if gate.get("captcha"):
            detail = str(gate.get("detail") or "CAPTCHA challenge detected")
            return "paused_captcha", f"Paused at CAPTCHA gate ({detail})"
        if gate.get("login"):
            detail = str(gate.get("detail") or "Login / OTP wall detected")
            return "paused_login", f"Paused at login/OTP gate ({detail})"

        resume_info = report.get("resume_upload") or {}
        missing_resume = bool(resume_info.get("file_input_found")) and not bool(resume_info.get("verified"))
        unknowns = report.get("unknown_fields") or []
        mismatches = report.get("mismatch_fields") or []
        if unknowns or mismatches or missing_resume:
            reasons: list[str] = []
            if unknowns:
                reasons.append(f"{len(unknowns)} unknown field(s)")
            if mismatches:
                reasons.append(f"{len(mismatches)} read-back mismatch(es)")
            if missing_resume:
                reasons.append("resume upload verification required")
            return "paused_unknown_fields", "Needs review: " + ", ".join(reasons)

        return "paused_review", "Pre-fill verified — review before clicking Submit in browser"

    async def _process_queue_item(self, item: dict[str, Any]) -> dict[str, Any]:
        queue_id = item["queue_id"]
        job_id = item["job_id"]
        job = self.store.get_job(job_id) or {}
        target_url = str(item.get("target_url") or item.get("url") or job.get("url") or "").strip()

        self.active_queue_id = queue_id
        self.active_job_id = job_id
        self.runner_state = "running"
        self.last_message = f"Opening {job.get('title') or job_id}"

        self.store.update_queue_item(
            queue_id,
            state="running",
            checkpoint_reason="Opening application page",
            target_url=target_url,
            error_message="",
        )

        try:
            safe_url = _validate_target_url(target_url)
            self.store.update_queue_item(queue_id, state="filling", checkpoint_reason="Filling application fields")
            profile = self.store.get_profile()
            kit = job.get("kit")
            resume_path = str(profile.get("resume_path") or self.config.resume_path or "")

            active_page = None
            report: dict[str, Any] = {}
            for attempt in range(2):
                try:
                    page = await self._ensure_page()
                    await page.goto(safe_url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS)
                    try:
                        await page.wait_for_timeout(150)
                    except PlaywrightError:
                        pass
                    active_page, report = await fill_application_page(
                        page,
                        profile=profile,
                        kit=kit,
                        store=self.store,
                        resume_path=resume_path,
                    )
                    break
                except PlaywrightError as exc:
                    if attempt == 0 and _is_target_closed_error(exc):
                        self._invalidate_context()
                        continue
                    raise
            self._page = active_page

            ckpt_state, ckpt_reason = self._classify_checkpoint(report)
            self.store.update_queue_item(
                queue_id,
                state=ckpt_state,
                checkpoint_reason=ckpt_reason,
                detected_ats=str(report.get("ats") or ""),
                target_url=str(report.get("target_url") or target_url),
                fill_report=report,
                error_message="",
            )
            self.store.record_audit_event(
                queue_id,
                job_id,
                ckpt_state,
                detail={
                    "ats": report.get("ats"),
                    "counts": report.get("counts"),
                    "submit_clicked": report.get("submit_clicked", False),
                },
            )
            self.runner_state = ckpt_state
            self.last_message = ckpt_reason
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"[:1000]
            self.store.update_queue_item(
                queue_id,
                state="failed",
                checkpoint_reason="Runner error",
                error_message=err,
                completed_at=_now(),
            )
            self.store.record_audit_event(queue_id, job_id, "failed", detail={"error": err})
            self.runner_state = "error"
            self.active_queue_id = None
            self.active_job_id = None
            self.last_message = err

        return self.status()

    def _pick_next_queued(self, queue_ids: list[str] | None = None) -> dict[str, Any] | None:
        if queue_ids:
            for qid in queue_ids:
                item = self.store.get_queue_item(qid)
                if item and item.get("state") == "queued":
                    return item
            return None
        return self.store.get_next_queued_item()

    async def start_queue(self, queue_ids: list[str] | None = None) -> dict[str, Any]:
        async with self._lock:
            if self.runner_state not in ("idle", "error"):
                raise RuntimeError(f"Runner is already active in state '{self.runner_state}'")

            nxt = self._pick_next_queued(queue_ids)
            if nxt is None:
                self.runner_state = "idle"
                self.active_queue_id = None
                self.active_job_id = None
                self.last_message = "Queue is empty"
                return self.status()

            return await self._process_queue_item(nxt)

    async def refill_current(self) -> dict[str, Any]:
        async with self._lock:
            if not self.active_queue_id or not self.runner_state.startswith("paused"):
                raise RuntimeError("No active paused queue item.")

            item = self.store.get_queue_item(self.active_queue_id)
            if not item:
                raise RuntimeError("Active queue item no longer exists.")

            job_id = item["job_id"]
            job = self.store.get_job(job_id) or {}
            target_url = str(item.get("target_url") or item.get("url") or job.get("url") or "").strip()

            try:
                safe_url = _validate_target_url(target_url)
                self.store.update_queue_item(item["queue_id"], state="filling", checkpoint_reason="Re-filling page")
                profile = self.store.get_profile()
                kit = job.get("kit")
                resume_path = str(profile.get("resume_path") or self.config.resume_path or "")

                active_page = None
                report: dict[str, Any] = {}
                for attempt in range(2):
                    try:
                        page = self._active_non_closed_page()
                        if page is None:
                            page = await self._ensure_page()
                            await page.goto(safe_url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS)
                        else:
                            await page.evaluate("() => 1")

                        active_page, report = await fill_application_page(
                            page,
                            profile=profile,
                            kit=kit,
                            store=self.store,
                            resume_path=resume_path,
                        )
                        break
                    except PlaywrightError as exc:
                        if attempt == 0 and _is_target_closed_error(exc):
                            self._invalidate_context()
                            continue
                        raise
                self._page = active_page

                ckpt_state, ckpt_reason = self._classify_checkpoint(report)
                self.store.update_queue_item(
                    item["queue_id"],
                    state=ckpt_state,
                    checkpoint_reason=ckpt_reason,
                    detected_ats=str(report.get("ats") or ""),
                    target_url=str(report.get("target_url") or target_url),
                    fill_report=report,
                    error_message="",
                )
                self.store.record_audit_event(
                    item["queue_id"],
                    job_id,
                    "refilled",
                    detail={"state": ckpt_state, "counts": report.get("counts")},
                )
                self.runner_state = ckpt_state
                self.last_message = ckpt_reason
            except Exception as exc:
                err = f"{type(exc).__name__}: {exc}"[:1000]
                self.store.update_queue_item(
                    item["queue_id"],
                    state="failed",
                    checkpoint_reason="Refill error",
                    error_message=err,
                    completed_at=_now(),
                )
                self.store.record_audit_event(item["queue_id"], job_id, "failed", detail={"error": err})
                self.runner_state = "error"
                self.active_queue_id = None
                self.active_job_id = None
                self.last_message = err

            return self.status()

    async def mark_applied_and_next(
        self,
        *,
        capture_screenshot: bool = True,
        notes: str | None = None,
    ) -> dict[str, Any]:
        async with self._lock:
            if not self.active_queue_id or not self.runner_state.startswith("paused"):
                raise RuntimeError("No active paused queue item.")

            queue_id = self.active_queue_id
            job_id = self.active_job_id or ""
            shot_name = ""

            if capture_screenshot:
                page = self._active_non_closed_page()
                if page is not None:
                    try:
                        self.config.audit_screenshots_dir.mkdir(parents=True, exist_ok=True)
                        cand_name = f"{job_id}_{_ts_slug()}.png"
                        shot_path = self.config.audit_screenshots_dir / cand_name
                        await page.screenshot(path=str(shot_path), timeout=NAVIGATION_TIMEOUT_MS)
                        shot_name = cand_name
                    except Exception:
                        shot_name = ""

            self.store.mark_queue_job_applied(queue_id, screenshot_path=shot_name, notes=notes)
            self.active_queue_id = None
            self.active_job_id = None
            self.runner_state = "idle"

            nxt = self.store.get_next_queued_item()
            if nxt is None:
                self.last_message = "Batch apply queue completed."
                return self.status()

            return await self._process_queue_item(nxt)

    async def skip_and_next(self, reason: str = "") -> dict[str, Any]:
        async with self._lock:
            if not self.active_queue_id or not self.runner_state.startswith("paused"):
                raise RuntimeError("No active paused queue item.")

            queue_id = self.active_queue_id
            job_id = self.active_job_id or ""
            clean_reason = reason.strip() or "Skipped by user"

            self.store.update_queue_item(
                queue_id,
                state="skipped",
                checkpoint_reason=clean_reason,
                completed_at=_now(),
            )
            self.store.record_audit_event(queue_id, job_id, "skipped", detail={"reason": clean_reason})
            self.active_queue_id = None
            self.active_job_id = None
            self.runner_state = "idle"

            nxt = self.store.get_next_queued_item()
            if nxt is None:
                self.last_message = "Batch apply queue completed."
                return self.status()

            return await self._process_queue_item(nxt)

    async def stop(self) -> dict[str, Any]:
        async with self._lock:
            if self.active_queue_id:
                item = self.store.get_queue_item(self.active_queue_id)
                if item and item.get("state") not in ("applied", "skipped", "failed"):
                    self.store.update_queue_item(
                        self.active_queue_id,
                        state="queued",
                        checkpoint_reason="Stopped by user",
                    )
                    self.store.record_audit_event(self.active_queue_id, item["job_id"], "stopped")

            await self._close_browser()
            self.runner_state = "idle"
            self.active_queue_id = None
            self.active_job_id = None
            self.last_message = "Browser stopped"
            return self.status()

    async def shutdown(self) -> None:
        async with self._lock:
            await self._close_browser()
