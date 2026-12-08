"""JobPilot FastAPI backend (bound to 127.0.0.1:8010 by default for local privacy)."""

from __future__ import annotations

import asyncio
import concurrent.futures
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

from jobpilot.browser_runner import BrowserRunner
from jobpilot.config import Config, get_config
from jobpilot.discovery import discover_and_fetch_company, is_safe_http_url
from jobpilot.fact_guard import is_emailed_company_blocked
from jobpilot.gmail_sync import create_gmail_draft, gmail_cli_available, scan_recent_application_emails
from jobpilot.registry import COHORT_LABELS, KNOWN_COMPANIES
from jobpilot.scorer import score_job
from jobpilot.store import VALID_STATUSES, JobStore
from jobpilot.tailor import generate_apply_kit

STATIC_DIR = Path(__file__).resolve().parent / "static"
_SAFE_SCREENSHOT_RE = re.compile(r"^[A-Za-z0-9_.-]+\.png$")


class ScanRequest(BaseModel):
    companies: str = Field(min_length=1, description="Comma or newline separated company names or ATS URLs")
    auto_prepare_top: int = Field(default=3, ge=0, le=10)
    use_ai_kit: bool = False


class CohortScanRequest(BaseModel):
    cohort: str
    auto_prepare_top: int = Field(default=2, ge=0, le=5)


class KitRequest(BaseModel):
    use_ai: bool = False


class JobUpdateRequest(BaseModel):
    status: str | None = None
    notes: str | None = None


class DraftEmailRequest(BaseModel):
    to_email: str
    subject: str | None = None
    body: str | None = None


class AddManualJobRequest(BaseModel):
    company_name: str = Field(min_length=1)
    title: str = Field(min_length=1)
    url: str = Field(min_length=4)
    location: str = "India"
    description: str = ""


class EnqueueJobsRequest(BaseModel):
    job_ids: list[str] = Field(default_factory=list)


class ClearQueueRequest(BaseModel):
    only_done: bool = True


class StartQueueRequest(BaseModel):
    queue_ids: list[str] | None = None


class MarkAppliedRequest(BaseModel):
    capture_screenshot: bool = True
    notes: str | None = None


class SkipQueueRequest(BaseModel):
    reason: str = ""


class VaultUpsertRequest(BaseModel):
    question: str = ""
    answer: str = ""
    field_type: str = "text"
    last_company: str = ""
    aliases: list[str] | None = None


def _scan_one_company(query: str, store: JobStore, cfg: Config, *, auto_prepare_top: int = 3, use_ai_kit: bool = False) -> dict[str, Any]:
    profile = store.get_profile()
    disc = discover_and_fetch_company(query)
    scored_jobs: list[dict[str, Any]] = []
    for raw in disc.jobs:
        s = score_job(
            title=raw["title"],
            location=raw["location"],
            description=raw.get("description", ""),
            department=raw.get("department", ""),
            profile=profile,
        )
        scored_jobs.append({**raw, **s})

    scored_jobs.sort(key=lambda j: (j["is_india"], j["score"]), reverse=True)
    # Keep focused tech/relevant roles so huge global boards (700+ jobs) stay snappy
    if disc.ats != "portal":
        kept = [j for j in scored_jobs if j["score"] >= 20 or (j["is_india"] and j["score"] >= 10)][:120]
        if not kept:
            kept = scored_jobs[:15]
    else:
        kept = scored_jobs

    inserted, updated = store.upsert_jobs(kept)
    india_matches = sum(1 for j in kept if (j["is_india"] or j["is_remote"]) and j["score"] >= 45)
    comp = store.upsert_company(
        key=disc.company_key,
        name=disc.company_name,
        ats=disc.ats,
        slug=disc.slug,
        careers_url=disc.careers_url,
        public_email=disc.public_email,
        note=disc.note,
        total_open_jobs=len(disc.jobs),
        matched_jobs=len(kept),
    )

    # Auto-prepare instant tailored Apply Kits for top N India/Remote matches
    kits_prepared = 0
    if auto_prepare_top > 0:
        priority = sorted(kept, key=lambda j: (j["is_india"] or j["is_remote"], j["score"]), reverse=True)
        for cand in priority[:auto_prepare_top]:
            existing = store.get_job(cand["job_id"])
            if existing and not existing.get("kit"):
                kit = generate_apply_kit(existing, profile, cfg, use_ai=use_ai_kit)
                store.save_kit(cand["job_id"], kit, promote_status=True)
                kits_prepared += 1

    return {
        "query": query,
        "company": comp,
        "total_fetched": len(disc.jobs),
        "stored": len(kept),
        "inserted": inserted,
        "updated": updated,
        "india_remote_good_fit": india_matches,
        "kits_prepared": kits_prepared,
    }


def create_app(
    *,
    config: Config | None = None,
    store: JobStore | None = None,
    runner: BrowserRunner | None = None,
) -> FastAPI:
    cfg = config or get_config()
    db = store or JobStore(cfg.db_path, cfg.profile_path)
    # Ensure profile.json is initialized cleanly on first boot
    db.get_profile()
    browser_runner = runner or BrowserRunner(cfg, db)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        db.recover_stale_queue_items()
        try:
            yield
        finally:
            await browser_runner.shutdown()

    app = FastAPI(
        title="JobPilot — HITL AI Job-Apply Copilot",
        version="0.1.0",
        description="Type any company name -> discover live official ATS roles, score fit, tailor apply kit, pre-fill safely.",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:8010",
            "http://localhost:8010",
            "http://127.0.0.1:5173",
            "http://localhost:5173",
        ],
        allow_origin_regex=r"^(chrome|edge|moz)-extension://.*$",
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _queue_payload(st: dict[str, Any] | None = None, *, include_done: bool = True) -> dict[str, Any]:
        status_obj = st if st is not None else browser_runner.status()
        return {
            "runner": status_obj,
            "runner_state": status_obj.get("runner_state", browser_runner.runner_state),
            "items": db.list_queue(include_done=include_done),
        }

    @app.get("/", response_class=HTMLResponse)
    async def index() -> str:
        html_path = STATIC_DIR / "index.html"
        return html_path.read_text(encoding="utf-8")

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "ai_tailor_enabled": bool(cfg.nvidia_api_key),
            "llm_model": cfg.llm_model,
            "gmail_cli": gmail_cli_available(),
            "known_companies": len(KNOWN_COMPANIES),
            "live_json_boards": sum(1 for c in KNOWN_COMPANIES if c.ats != "portal"),
            "summary": db.summary(),
        }

    @app.get("/api/registry")
    async def registry() -> dict[str, Any]:
        return {
            "cohorts": COHORT_LABELS,
            "companies": [
                {
                    "key": c.key,
                    "name": c.name,
                    "ats": c.ats,
                    "cohort": c.cohort,
                    "careers_url": c.careers_url,
                    "public_email": c.public_email,
                    "note": c.note,
                }
                for c in KNOWN_COMPANIES
            ],
        }

    @app.get("/api/profile")
    async def get_profile() -> dict[str, Any]:
        return db.get_profile()

    @app.put("/api/profile")
    async def put_profile(payload: dict[str, Any]) -> dict[str, Any]:
        current = db.get_profile()
        current.update(payload)
        return db.save_profile(current)

    @app.post("/api/scan")
    async def scan_companies(req: ScanRequest) -> dict[str, Any]:
        names = [x.strip() for x in re.split(r"[,;\n]+", req.companies) if x.strip()]
        if not names:
            raise HTTPException(status_code=400, detail="Enter at least one company name.")
        names = names[:15]

        def _run() -> list[dict[str, Any]]:
            results: list[dict[str, Any]] = []
            for name in names:
                try:
                    results.append(
                        _scan_one_company(
                            name, db, cfg, auto_prepare_top=req.auto_prepare_top, use_ai_kit=req.use_ai_kit
                        )
                    )
                except Exception as exc:
                    results.append({"query": name, "error": f"{type(exc).__name__}: {exc}"[:260]})
            return results

        results = await asyncio.to_thread(_run)
        return {"results": results, "summary": db.summary()}

    @app.post("/api/scan/cohort")
    async def scan_cohort(req: CohortScanRequest) -> dict[str, Any]:
        entries = [c for c in KNOWN_COMPANIES if c.cohort == req.cohort]
        if not entries:
            raise HTTPException(status_code=404, detail=f"Unknown cohort: {req.cohort}")

        def _run_parallel() -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                futs = {
                    pool.submit(_scan_one_company, e.name, db, cfg, auto_prepare_top=req.auto_prepare_top, use_ai_kit=False): e
                    for e in entries
                }
                for fut in concurrent.futures.as_completed(futs):
                    e = futs[fut]
                    try:
                        out.append(fut.result())
                    except Exception as exc:
                        out.append({"query": e.name, "error": f"{type(exc).__name__}: {exc}"[:220]})
            return out

        results = await asyncio.to_thread(_run_parallel)
        return {"cohort": req.cohort, "scanned": len(results), "results": results, "summary": db.summary()}

    @app.get("/api/companies")
    async def list_companies() -> dict[str, Any]:
        return {"companies": db.list_companies()}

    @app.get("/api/jobs")
    async def list_jobs(
        status: str = "all",
        company_key: str = "",
        india_or_remote: bool = False,
        entry_only: bool = False,
        min_score: int = Query(default=0, ge=0, le=100),
        search: str = "",
        limit: int = Query(default=150, ge=1, le=500),
    ) -> dict[str, Any]:
        items = db.list_jobs(
            status=status,
            company_key=company_key,
            india_or_remote=india_or_remote,
            entry_only=entry_only,
            min_score=min_score,
            search=search,
            limit=limit,
        )
        return {"summary": db.summary(), "jobs": items}

    @app.post("/api/jobs/manual")
    async def add_manual_job(req: AddManualJobRequest) -> dict[str, Any]:
        if not is_safe_http_url(req.url):
            raise HTTPException(status_code=400, detail="Job URL must start with http:// or https://")
        import hashlib

        ckey = re.sub(r"[^a-z0-9]+", "", req.company_name.lower()) or "custom"
        jid = "jp-" + hashlib.sha256(f"{ckey}:{req.url}".encode()).hexdigest()[:14]
        profile = db.get_profile()
        sc = score_job(title=req.title, location=req.location, description=req.description, profile=profile)
        db.upsert_company(key=ckey, name=req.company_name.strip(), ats="manual", slug=ckey, careers_url=req.url, total_open_jobs=1, matched_jobs=1)
        db.upsert_jobs([
            {
                "job_id": jid,
                "company_key": ckey,
                "company_name": req.company_name.strip(),
                "ats": "manual",
                "external_id": jid[-6:],
                "title": req.title.strip(),
                "location": req.location.strip() or "India",
                "department": "",
                "url": req.url.strip(),
                "description": req.description[:12_000],
                **sc,
            }
        ])
        job = db.get_job(jid)
        assert job is not None
        kit = generate_apply_kit(job, profile, cfg, use_ai=False)
        return db.save_kit(jid, kit, promote_status=True) or job

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str) -> dict[str, Any]:
        job = db.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        comp = db.get_company(job["company_key"])
        job["company_public_email"] = comp["public_email"] if comp else ""
        return job

    @app.post("/api/jobs/{job_id}/kit")
    async def build_kit(job_id: str, req: KitRequest) -> dict[str, Any]:
        job = db.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        profile = db.get_profile()
        kit = await asyncio.to_thread(generate_apply_kit, job, profile, cfg, use_ai=req.use_ai)
        updated = db.save_kit(job_id, kit, promote_status=True)
        return updated or job

    @app.patch("/api/jobs/{job_id}")
    async def patch_job(job_id: str, req: JobUpdateRequest) -> dict[str, Any]:
        if req.status is not None and req.status not in VALID_STATUSES:
            raise HTTPException(status_code=400, detail=f"Invalid status. Allowed: {VALID_STATUSES}")
        updated = db.update_job(job_id, status=req.status, notes=req.notes)
        if not updated:
            raise HTTPException(status_code=404, detail="Job not found")
        return updated

    @app.post("/api/jobs/{job_id}/gmail-draft")
    async def save_gmail_draft(job_id: str, req: DraftEmailRequest) -> dict[str, Any]:
        """Creates a Gmail DRAFT only (never auto-sends without human review)."""
        job = db.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        blocked, reason = is_emailed_company_blocked(
            company_key=job["company_key"],
            company_name=job["company_name"],
            to_email=req.to_email,
        )
        if blocked:
            raise HTTPException(status_code=409, detail=reason)
        profile = db.get_profile()
        kit = job.get("kit") or generate_apply_kit(job, profile, cfg, use_ai=False)
        res = await asyncio.to_thread(
            create_gmail_draft,
            to_email=req.to_email,
            subject=req.subject or kit["email_subject"],
            markdown_body=req.body or kit["email_body"],
            resume_path=profile.get("resume_path", cfg.resume_path),
            company_key=job["company_key"],
            company_name=job["company_name"],
        )
        if res.get("blocked"):
            raise HTTPException(status_code=409, detail=res.get("error", "Company blocked by safety policy"))
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("error", "Draft failed"))
        db.update_job(job_id, gmail_draft_id=res.get("message", "draft_saved")[:120])
        return res

    @app.get("/api/gmail/sync")
    async def gmail_sync() -> dict[str, Any]:
        return await asyncio.to_thread(scan_recent_application_emails, 12)

    # ---- Batch Apply Queue & Visible Browser Runner (v2) ----
    @app.get("/api/queue")
    async def get_queue(include_done: bool = True) -> dict[str, Any]:
        return _queue_payload(include_done=include_done)

    @app.post("/api/queue")
    async def enqueue_queue(req: EnqueueJobsRequest) -> dict[str, Any]:
        try:
            added = db.enqueue_jobs(req.job_ids)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        payload = _queue_payload()
        payload["added"] = added
        return payload

    @app.delete("/api/queue/{queue_id}")
    async def delete_queue_item(queue_id: str) -> dict[str, Any]:
        try:
            removed = db.remove_queue_item(queue_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if not removed:
            raise HTTPException(status_code=404, detail="Queue item not found")
        payload = _queue_payload()
        payload["deleted"] = True
        payload["queue_id"] = queue_id
        return payload

    @app.post("/api/queue/clear")
    async def clear_queue(req: ClearQueueRequest | None = None) -> dict[str, Any]:
        only_done = req.only_done if req is not None else True
        cleared = db.clear_queue(only_done=only_done)
        return {"cleared": cleared, "items": db.list_queue()}

    @app.post("/api/queue/start")
    async def start_queue(req: StartQueueRequest | None = None) -> dict[str, Any]:
        if browser_runner.runner_state not in ("idle", "error"):
            raise HTTPException(
                status_code=409,
                detail=f"Runner is already in state '{browser_runner.runner_state}'",
            )
        queue_ids = req.queue_ids if req is not None else None
        try:
            st = await browser_runner.start_queue(queue_ids=queue_ids)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        payload = _queue_payload(st)
        payload["message"] = st.get("last_message", "")
        return payload

    @app.post("/api/queue/refill")
    async def refill_queue() -> dict[str, Any]:
        try:
            st = await browser_runner.refill_current()
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _queue_payload(st)

    @app.post("/api/queue/mark-applied")
    async def mark_applied_queue(req: MarkAppliedRequest | None = None) -> dict[str, Any]:
        capture = req.capture_screenshot if req is not None else True
        notes = req.notes if req is not None else None
        try:
            st = await browser_runner.mark_applied_and_next(
                capture_screenshot=capture,
                notes=notes,
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _queue_payload(st)

    @app.post("/api/queue/skip")
    async def skip_queue(req: SkipQueueRequest | None = None) -> dict[str, Any]:
        reason = req.reason if req is not None else ""
        try:
            st = await browser_runner.skip_and_next(reason=reason)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _queue_payload(st)

    @app.post("/api/queue/stop")
    async def stop_queue() -> dict[str, Any]:
        st = await browser_runner.stop()
        return _queue_payload(st)

    @app.get("/api/audit-screenshots/{filename}")
    async def get_audit_screenshot(filename: str) -> FileResponse:
        if (
            not filename
            or "/" in filename
            or "\\" in filename
            or ".." in filename
            or filename.startswith(".")
            or not _SAFE_SCREENSHOT_RE.fullmatch(filename)
        ):
            raise HTTPException(status_code=400, detail="Invalid screenshot filename")
        root = cfg.audit_screenshots_dir.resolve()
        target = (root / filename).resolve()
        if target.parent != root or not target.is_relative_to(root):
            raise HTTPException(status_code=400, detail="Invalid screenshot path")
        if not target.is_file():
            raise HTTPException(status_code=404, detail="Screenshot not found")
        return FileResponse(target, media_type="image/png")

    # ---- Answer Vault & Audit Log (v2) ----
    @app.get("/api/vault")
    async def list_vault(search: str = "") -> dict[str, Any]:
        return {"items": db.list_answer_vault(search)}

    @app.post("/api/vault")
    async def upsert_vault(req: VaultUpsertRequest) -> dict[str, Any]:
        try:
            entry = db.upsert_answer_vault(
                req.question,
                req.answer,
                field_type=req.field_type,
                last_company=req.last_company,
                aliases=req.aliases,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"item": entry, "vault_id": entry["vault_id"]}

    @app.delete("/api/vault/{vault_id}")
    async def delete_vault(vault_id: str) -> dict[str, Any]:
        if not db.delete_answer_vault(vault_id):
            raise HTTPException(status_code=404, detail="Answer Vault entry not found")
        return {"deleted": True, "vault_id": vault_id}

    @app.get("/api/audit")
    async def list_audit(job_id: str | None = None, limit: int = Query(default=50, ge=1, le=500)) -> dict[str, Any]:
        return {"events": db.list_audit_events(job_id=job_id, limit=limit)}

    # ---- Chrome / Edge Auto-Filler Extension Endpoints (HITL-safe read-only) ----
    @app.get("/api/extension/profile")
    async def ext_profile(url: str = "") -> dict[str, Any]:
        prof = db.get_profile()
        matched_job = db.find_job_by_url(url) if url else None
        kit = None
        if matched_job:
            kit = matched_job.get("kit") or generate_apply_kit(matched_job, prof, cfg, use_ai=False)
        return {
            "profile": {
                "full_name": prof.get("full_name", ""),
                "first_name": prof.get("first_name", ""),
                "last_name": prof.get("last_name", ""),
                "email": prof.get("email", ""),
                "phone": prof.get("phone", ""),
                "city": prof.get("city", "Mumbai"),
                "location": prof.get("location", "Mumbai, India"),
                "country": prof.get("country", "India"),
                "university": prof.get("university", ""),
                "degree": prof.get("degree", ""),
                "graduation_year": prof.get("graduation_year", "2026"),
                "cgpa": prof.get("cgpa", "7.8"),
                "github_url": prof.get("github_url", ""),
                "linkedin_url": prof.get("linkedin_url", ""),
                "portfolio_url": prof.get("portfolio_url", ""),
                "notice_period": prof.get("notice_period", "Immediate"),
                "work_authorization": prof.get("work_authorization", ""),
                "years_experience": prof.get("years_experience", "0"),
                "resume_path": prof.get("resume_path", ""),
            },
            "matched_job": (
                {"job_id": matched_job["job_id"], "company_name": matched_job["company_name"], "title": matched_job["title"]}
                if matched_job
                else None
            ),
            "cover_note": (kit or {}).get("cover_note", ""),
            "why_company": (kit or {}).get("why_company", ""),
        }

    return app


app = create_app()
