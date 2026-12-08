"""SQLite WAL persistence for JobPilot (watchlist companies, discovered jobs, tailored apply kits, status)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jobpilot.config import default_profile
from jobpilot.fact_guard import lookup_vault_match, normalize_question

VALID_STATUSES = (
    "new",
    "shortlisted",
    "kit_ready",
    "applied",
    "referral_sent",
    "interview",
    "offer",
    "rejected",
    "archived",
)

QUEUE_ACTIVE_STATES = (
    "queued",
    "running",
    "filling",
    "paused_login",
    "paused_captcha",
    "paused_unknown_fields",
    "paused_review",
)
QUEUE_TERMINAL_STATES = ("applied", "skipped", "failed")
QUEUE_STATES = QUEUE_ACTIVE_STATES + QUEUE_TERMINAL_STATES
QUEUE_STALE_STATES = (
    "running",
    "filling",
    "paused_login",
    "paused_captcha",
    "paused_unknown_fields",
    "paused_review",
)


def _bare_filename(path_str: str) -> str:
    if not path_str:
        return ""
    name = Path(path_str).name
    if not name or name in (".", ".."):
        return ""
    return name


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class JobStore:
    def __init__(self, db_path: Path | str, profile_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.profile_path = Path(profile_path) if profile_path else self.db_path.parent / "profile.json"
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS companies (
                    key TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    ats TEXT NOT NULL,
                    slug TEXT NOT NULL,
                    careers_url TEXT NOT NULL,
                    public_email TEXT DEFAULT '',
                    note TEXT DEFAULT '',
                    last_scanned_at TEXT,
                    total_open_jobs INTEGER DEFAULT 0,
                    matched_jobs INTEGER DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    company_key TEXT NOT NULL,
                    company_name TEXT NOT NULL,
                    ats TEXT NOT NULL,
                    external_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    location TEXT NOT NULL,
                    department TEXT DEFAULT '',
                    url TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    is_india INTEGER DEFAULT 0,
                    is_remote INTEGER DEFAULT 0,
                    is_entry_level INTEGER DEFAULT 0,
                    seniority_warning TEXT DEFAULT '',
                    score INTEGER DEFAULT 0,
                    matched_skills_json TEXT DEFAULT '[]',
                    recommended_projects_json TEXT DEFAULT '[]',
                    reasons_json TEXT DEFAULT '[]',
                    status TEXT DEFAULT 'new',
                    notes TEXT DEFAULT '',
                    kit_json TEXT DEFAULT '',
                    gmail_draft_id TEXT DEFAULT '',
                    posted_at TEXT DEFAULT '',
                    discovered_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_score ON jobs(score DESC)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_company ON jobs(company_key)")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS apply_queue (
                    queue_id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    state TEXT NOT NULL DEFAULT 'queued',
                    checkpoint_reason TEXT DEFAULT '',
                    detected_ats TEXT DEFAULT '',
                    target_url TEXT DEFAULT '',
                    fill_report_json TEXT DEFAULT '{}',
                    audit_screenshot_path TEXT DEFAULT '',
                    error_message TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT DEFAULT ''
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_queue_state_pos ON apply_queue(state, position)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_queue_job ON apply_queue(job_id)")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS answer_vault (
                    vault_id TEXT PRIMARY KEY,
                    question_raw TEXT NOT NULL,
                    question_norm TEXT NOT NULL UNIQUE,
                    aliases_json TEXT DEFAULT '[]',
                    answer_value TEXT NOT NULL,
                    field_type TEXT DEFAULT 'text',
                    source TEXT DEFAULT 'user',
                    last_company TEXT DEFAULT '',
                    use_count INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_vault_norm ON answer_vault(question_norm)")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS apply_audit_log (
                    audit_id TEXT PRIMARY KEY,
                    queue_id TEXT NOT NULL,
                    job_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    detail_json TEXT DEFAULT '{}',
                    screenshot_path TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_job ON apply_audit_log(job_id, created_at DESC)")
            conn.commit()

    # ---- Profile JSON ----
    def get_profile(self) -> dict[str, Any]:
        if not self.profile_path.exists():
            prof = default_profile()
            self.save_profile(prof)
            return prof
        try:
            data = json.loads(self.profile_path.read_text(encoding="utf-8"))
            merged = default_profile()
            merged.update(data)
            return merged
        except Exception:
            return default_profile()

    def save_profile(self, profile: dict[str, Any]) -> dict[str, Any]:
        self.profile_path.parent.mkdir(parents=True, exist_ok=True)
        self.profile_path.write_text(json.dumps(profile, indent=2, ensure_ascii=False), encoding="utf-8")
        return profile

    # ---- Companies ----
    def upsert_company(
        self,
        *,
        key: str,
        name: str,
        ats: str,
        slug: str,
        careers_url: str,
        public_email: str = "",
        note: str = "",
        total_open_jobs: int = 0,
        matched_jobs: int = 0,
    ) -> dict[str, Any]:
        now = _now()
        with closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT INTO companies (key, name, ats, slug, careers_url, public_email, note, last_scanned_at, total_open_jobs, matched_jobs)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    name = excluded.name,
                    ats = excluded.ats,
                    slug = excluded.slug,
                    careers_url = excluded.careers_url,
                    public_email = CASE WHEN excluded.public_email != '' THEN excluded.public_email ELSE companies.public_email END,
                    note = CASE WHEN excluded.note != '' THEN excluded.note ELSE companies.note END,
                    last_scanned_at = excluded.last_scanned_at,
                    total_open_jobs = excluded.total_open_jobs,
                    matched_jobs = excluded.matched_jobs
                """,
                (key, name, ats, slug, careers_url, public_email, note, now, total_open_jobs, matched_jobs),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM companies WHERE key = ?", (key,)).fetchone()
        return dict(row)

    def list_companies(self) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM companies ORDER BY last_scanned_at DESC").fetchall()
        return [dict(r) for r in rows]

    def get_company(self, key: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM companies WHERE key = ?", (key,)).fetchone()
        return dict(row) if row else None

    # ---- Jobs ----
    def upsert_jobs(self, jobs: list[dict[str, Any]]) -> tuple[int, int]:
        """Insert or refresh jobs while preserving user status, notes, tailored kit, and Gmail draft ID."""
        now = _now()
        inserted = 0
        updated = 0
        with closing(self._connect()) as conn:
            for j in jobs:
                existing = conn.execute("SELECT job_id FROM jobs WHERE job_id = ?", (j["job_id"],)).fetchone()
                if existing:
                    updated += 1
                    conn.execute(
                        """
                        UPDATE jobs SET
                            title = ?, location = ?, department = ?, url = ?, description = ?,
                            is_india = ?, is_remote = ?, is_entry_level = ?, seniority_warning = ?,
                            score = ?, matched_skills_json = ?, recommended_projects_json = ?,
                            reasons_json = ?, posted_at = ?, updated_at = ?
                        WHERE job_id = ?
                        """,
                        (
                            j["title"],
                            j["location"],
                            j.get("department", ""),
                            j["url"],
                            j.get("description", ""),
                            int(bool(j.get("is_india"))),
                            int(bool(j.get("is_remote"))),
                            int(bool(j.get("is_entry_level"))),
                            j.get("seniority_warning", ""),
                            int(j.get("score", 0)),
                            json.dumps(j.get("matched_skills", [])),
                            json.dumps(j.get("recommended_projects", [])),
                            json.dumps(j.get("reasons", [])),
                            j.get("posted_at", ""),
                            now,
                            j["job_id"],
                        ),
                    )
                else:
                    inserted += 1
                    conn.execute(
                        """
                        INSERT INTO jobs (
                            job_id, company_key, company_name, ats, external_id,
                            title, location, department, url, description,
                            is_india, is_remote, is_entry_level, seniority_warning,
                            score, matched_skills_json, recommended_projects_json, reasons_json,
                            status, notes, kit_json, gmail_draft_id, posted_at, discovered_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            j["job_id"],
                            j["company_key"],
                            j["company_name"],
                            j["ats"],
                            j["external_id"],
                            j["title"],
                            j["location"],
                            j.get("department", ""),
                            j["url"],
                            j.get("description", ""),
                            int(bool(j.get("is_india"))),
                            int(bool(j.get("is_remote"))),
                            int(bool(j.get("is_entry_level"))),
                            j.get("seniority_warning", ""),
                            int(j.get("score", 0)),
                            json.dumps(j.get("matched_skills", [])),
                            json.dumps(j.get("recommended_projects", [])),
                            json.dumps(j.get("reasons", [])),
                            j.get("status", "new"),
                            "",
                            "",
                            "",
                            j.get("posted_at", ""),
                            now,
                            now,
                        ),
                    )
            conn.commit()
        return inserted, updated

    @staticmethod
    def _row_to_job(row: sqlite3.Row, *, include_description: bool = True) -> dict[str, Any]:
        d = dict(row)
        d["is_india"] = bool(d["is_india"])
        d["is_remote"] = bool(d["is_remote"])
        d["is_entry_level"] = bool(d["is_entry_level"])
        d["matched_skills"] = json.loads(d.pop("matched_skills_json") or "[]")
        d["recommended_projects"] = json.loads(d.pop("recommended_projects_json") or "[]")
        d["reasons"] = json.loads(d.pop("reasons_json") or "[]")
        raw_kit = d.pop("kit_json") or ""
        d["kit"] = json.loads(raw_kit) if raw_kit else None
        if not include_description:
            d["description_preview"] = (d.pop("description") or "")[:240]
        return d

    def list_jobs(
        self,
        *,
        status: str = "all",
        company_key: str = "",
        india_or_remote: bool = False,
        entry_only: bool = False,
        min_score: int = 0,
        search: str = "",
        limit: int = 150,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = ["score >= ?"]
        params: list[Any] = [min_score]
        if status and status != "all":
            clauses.append("status = ?")
            params.append(status)
        else:
            clauses.append("status != 'archived'")
        if company_key:
            clauses.append("company_key = ?")
            params.append(company_key)
        if india_or_remote:
            clauses.append("(is_india = 1 OR is_remote = 1)")
        if entry_only:
            clauses.append("(is_entry_level = 1 OR seniority_warning = '')")
        if search.strip():
            like = f"%{search.strip()}%"
            clauses.append("(title LIKE ? OR company_name LIKE ? OR location LIKE ?)")
            params.extend([like, like, like])
        where = " AND ".join(clauses)
        params.append(limit)
        with closing(self._connect()) as conn:
            rows = conn.execute(
                f"SELECT * FROM jobs WHERE {where} ORDER BY score DESC, updated_at DESC LIMIT ?",
                params,
            ).fetchall()
        return [self._row_to_job(r, include_description=False) for r in rows]

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        return self._row_to_job(row, include_description=True) if row else None

    def find_job_by_url(self, url: str) -> dict[str, Any] | None:
        clean = url.split("?")[0].rstrip("/")
        if not clean:
            return None
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM jobs WHERE url LIKE ? LIMIT 1", (f"{clean}%",)).fetchone()
        return self._row_to_job(row, include_description=True) if row else None

    def save_kit(self, job_id: str, kit: dict[str, Any], *, promote_status: bool = True) -> dict[str, Any] | None:
        now = _now()
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT status FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if not row:
                return None
            new_status = "kit_ready" if (promote_status and row["status"] in ("new", "shortlisted")) else row["status"]
            conn.execute(
                "UPDATE jobs SET kit_json = ?, status = ?, updated_at = ? WHERE job_id = ?",
                (json.dumps(kit, ensure_ascii=False), new_status, now, job_id),
            )
            conn.commit()
        return self.get_job(job_id)

    def update_job(
        self,
        job_id: str,
        *,
        status: str | None = None,
        notes: str | None = None,
        gmail_draft_id: str | None = None,
    ) -> dict[str, Any] | None:
        updates: list[str] = ["updated_at = ?"]
        params: list[Any] = [_now()]
        if status is not None:
            if status not in VALID_STATUSES:
                raise ValueError(f"Invalid status: {status}")
            updates.append("status = ?")
            params.append(status)
        if notes is not None:
            updates.append("notes = ?")
            params.append(notes[:4000])
        if gmail_draft_id is not None:
            updates.append("gmail_draft_id = ?")
            params.append(gmail_draft_id)
        params.append(job_id)
        with closing(self._connect()) as conn:
            conn.execute(f"UPDATE jobs SET {', '.join(updates)} WHERE job_id = ?", params)
            conn.commit()
        return self.get_job(job_id)

    def summary(self) -> dict[str, Any]:
        with closing(self._connect()) as conn:
            total = conn.execute("SELECT COUNT(*) FROM jobs WHERE status != 'archived'").fetchone()[0]
            companies = conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
            rows = conn.execute("SELECT status, COUNT(*) AS c FROM jobs GROUP BY status").fetchall()
            counts = {r["status"]: r["c"] for r in rows}
            high_fit = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE status != 'archived' AND score >= 65 AND (is_india = 1 OR is_remote = 1)"
            ).fetchone()[0]
        return {
            "total_jobs": total,
            "companies_watched": companies,
            "high_fit_india_remote": high_fit,
            "kit_ready": counts.get("kit_ready", 0),
            "applied": counts.get("applied", 0),
            "referral_sent": counts.get("referral_sent", 0),
            "interview": counts.get("interview", 0),
            "by_status": counts,
        }

    # ---- Batch Apply Queue ----
    @staticmethod
    def _serialize_queue_row(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        raw_report = d.pop("fill_report_json", "{}") or "{}"
        try:
            d["fill_report"] = json.loads(raw_report)
        except Exception:
            d["fill_report"] = {}
        shot = _bare_filename(str(d.get("audit_screenshot_path") or ""))
        d["audit_screenshot_path"] = shot
        d["screenshot_url"] = f"/api/audit-screenshots/{shot}" if shot else ""
        return d

    @staticmethod
    def _serialize_vault_row(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        raw_aliases = d.pop("aliases_json", "[]") or "[]"
        try:
            d["aliases"] = json.loads(raw_aliases)
        except Exception:
            d["aliases"] = []
        return d

    @staticmethod
    def _serialize_audit_row(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        raw_detail = d.pop("detail_json", "{}") or "{}"
        try:
            d["detail"] = json.loads(raw_detail)
        except Exception:
            d["detail"] = {}
        shot = _bare_filename(str(d.get("screenshot_path") or ""))
        d["screenshot_path"] = shot
        d["screenshot_url"] = f"/api/audit-screenshots/{shot}" if shot else ""
        return d

    def enqueue_jobs(self, job_ids: list[str]) -> list[dict[str, Any]]:
        seen: set[str] = set()
        unique_ids = [jid for jid in job_ids if jid and not (jid in seen or seen.add(jid))]
        if not unique_ids:
            raise ValueError("No valid job_ids provided.")

        now = _now()
        added_ids: list[str] = []
        valid_count = 0
        placeholders = ",".join("?" for _ in QUEUE_ACTIVE_STATES)

        with closing(self._connect()) as conn:
            max_pos_row = conn.execute("SELECT COALESCE(MAX(position), 0) AS m FROM apply_queue").fetchone()
            pos = int(max_pos_row["m"] if max_pos_row else 0)

            for jid in unique_ids:
                job_row = conn.execute(
                    "SELECT job_id, ats, url FROM jobs WHERE job_id = ?",
                    (jid,),
                ).fetchone()
                if not job_row:
                    continue
                valid_count += 1
                active_row = conn.execute(
                    f"SELECT queue_id FROM apply_queue WHERE job_id = ? AND state IN ({placeholders}) LIMIT 1",
                    (jid, *QUEUE_ACTIVE_STATES),
                ).fetchone()
                if active_row:
                    continue

                pos += 1
                queue_id = f"q-{uuid.uuid4().hex[:12]}"
                conn.execute(
                    """
                    INSERT INTO apply_queue (
                        queue_id, job_id, position, state, checkpoint_reason,
                        detected_ats, target_url, fill_report_json, audit_screenshot_path,
                        error_message, created_at, updated_at, completed_at
                    ) VALUES (?, ?, ?, 'queued', '', ?, ?, '{}', '', '', ?, ?, '')
                    """,
                    (queue_id, jid, pos, job_row["ats"], job_row["url"], now, now),
                )
                audit_id = f"au-{uuid.uuid4().hex[:12]}"
                conn.execute(
                    """
                    INSERT INTO apply_audit_log (audit_id, queue_id, job_id, action, detail_json, screenshot_path, created_at)
                    VALUES (?, ?, ?, 'queued', ?, '', ?)
                    """,
                    (audit_id, queue_id, jid, json.dumps({"position": pos}), now),
                )
                added_ids.append(queue_id)

            if valid_count == 0:
                raise ValueError("No valid job_ids found to enqueue.")
            conn.commit()

        return [item for qid in added_ids if (item := self.get_queue_item(qid)) is not None]

    def list_queue(self, *, include_done: bool = True) -> list[dict[str, Any]]:
        query = (
            "SELECT q.*, j.company_key, j.company_name, j.title, j.location, "
            "j.ats, j.url, j.status AS job_status, j.score "
            "FROM apply_queue q LEFT JOIN jobs j ON q.job_id = j.job_id "
        )
        params: list[Any] = []
        if not include_done:
            placeholders = ",".join("?" for _ in QUEUE_ACTIVE_STATES)
            query += f"WHERE q.state IN ({placeholders}) "
            params.extend(QUEUE_ACTIVE_STATES)
        query += "ORDER BY q.position ASC, q.created_at ASC"
        with closing(self._connect()) as conn:
            rows = conn.execute(query, params).fetchall()
        return [self._serialize_queue_row(r) for r in rows]

    def get_queue_item(self, queue_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT q.*, j.company_key, j.company_name, j.title, j.location,
                       j.ats, j.url, j.status AS job_status, j.score
                FROM apply_queue q
                LEFT JOIN jobs j ON q.job_id = j.job_id
                WHERE q.queue_id = ?
                """,
                (queue_id,),
            ).fetchone()
        return self._serialize_queue_row(row) if row else None

    def get_next_queued_item(self) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT q.*, j.company_key, j.company_name, j.title, j.location,
                       j.ats, j.url, j.status AS job_status, j.score
                FROM apply_queue q
                LEFT JOIN jobs j ON q.job_id = j.job_id
                WHERE q.state = 'queued'
                ORDER BY q.position ASC, q.created_at ASC
                LIMIT 1
                """
            ).fetchone()
        return self._serialize_queue_row(row) if row else None

    def recover_stale_queue_items(self) -> int:
        now = _now()
        placeholders = ",".join("?" for _ in QUEUE_STALE_STATES)
        with closing(self._connect()) as conn:
            cur = conn.execute(
                f"""
                UPDATE apply_queue
                SET state = 'queued',
                    checkpoint_reason = 'Recovered after runner restart',
                    updated_at = ?
                WHERE state IN ({placeholders})
                """,
                (now, *QUEUE_STALE_STATES),
            )
            conn.commit()
            return int(cur.rowcount)

    def update_queue_item(
        self,
        queue_id: str,
        *,
        state: str | None = None,
        checkpoint_reason: str | None = None,
        detected_ats: str | None = None,
        target_url: str | None = None,
        fill_report: dict[str, Any] | None = None,
        audit_screenshot_path: str | None = None,
        error_message: str | None = None,
        completed_at: str | None = None,
    ) -> dict[str, Any] | None:
        if state is not None and state not in QUEUE_STATES:
            raise ValueError(f"Invalid queue state: {state}")
        updates: list[str] = ["updated_at = ?"]
        params: list[Any] = [_now()]
        if state is not None:
            updates.append("state = ?")
            params.append(state)
        if checkpoint_reason is not None:
            updates.append("checkpoint_reason = ?")
            params.append(checkpoint_reason)
        if detected_ats is not None:
            updates.append("detected_ats = ?")
            params.append(detected_ats)
        if target_url is not None:
            updates.append("target_url = ?")
            params.append(target_url)
        if fill_report is not None:
            updates.append("fill_report_json = ?")
            params.append(json.dumps(fill_report, ensure_ascii=False))
        if audit_screenshot_path is not None:
            updates.append("audit_screenshot_path = ?")
            params.append(_bare_filename(audit_screenshot_path))
        if error_message is not None:
            updates.append("error_message = ?")
            params.append(error_message[:1000])
        if completed_at is not None:
            updates.append("completed_at = ?")
            params.append(completed_at)
        params.append(queue_id)
        with closing(self._connect()) as conn:
            cur = conn.execute(f"UPDATE apply_queue SET {', '.join(updates)} WHERE queue_id = ?", params)
            conn.commit()
            if cur.rowcount == 0:
                return None
        return self.get_queue_item(queue_id)

    def remove_queue_item(self, queue_id: str) -> bool:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT state FROM apply_queue WHERE queue_id = ?", (queue_id,)).fetchone()
            if not row:
                return False
            if row["state"] in ("running", "filling"):
                raise ValueError(f"Cannot remove queue item in active state '{row['state']}'")
            conn.execute("DELETE FROM apply_queue WHERE queue_id = ?", (queue_id,))
            conn.commit()
            return True

    def clear_queue(self, *, only_done: bool = True) -> int:
        with closing(self._connect()) as conn:
            if only_done:
                placeholders = ",".join("?" for _ in QUEUE_TERMINAL_STATES)
                cur = conn.execute(
                    f"DELETE FROM apply_queue WHERE state IN ({placeholders})",
                    QUEUE_TERMINAL_STATES,
                )
            else:
                cur = conn.execute("DELETE FROM apply_queue WHERE state NOT IN ('running', 'filling')")
            conn.commit()
            return int(cur.rowcount)

    def mark_queue_job_applied(
        self,
        queue_id: str,
        *,
        screenshot_path: str = "",
        notes: str | None = None,
    ) -> dict[str, Any] | None:
        now = _now()
        bare_shot = _bare_filename(screenshot_path)
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT job_id FROM apply_queue WHERE queue_id = ?", (queue_id,)).fetchone()
            if not row:
                return None
            job_id = row["job_id"]
            conn.execute(
                """
                UPDATE apply_queue
                SET state = 'applied',
                    completed_at = ?,
                    audit_screenshot_path = ?,
                    updated_at = ?
                WHERE queue_id = ?
                """,
                (now, bare_shot, now, queue_id),
            )
            if notes is not None:
                conn.execute(
                    "UPDATE jobs SET status = 'applied', notes = ?, updated_at = ? WHERE job_id = ?",
                    (notes[:4000], now, job_id),
                )
            else:
                conn.execute(
                    "UPDATE jobs SET status = 'applied', updated_at = ? WHERE job_id = ?",
                    (now, job_id),
                )
            audit_id = f"au-{uuid.uuid4().hex[:12]}"
            detail = {"notes": notes} if notes is not None else {}
            conn.execute(
                """
                INSERT INTO apply_audit_log (audit_id, queue_id, job_id, action, detail_json, screenshot_path, created_at)
                VALUES (?, ?, ?, 'marked_applied', ?, ?, ?)
                """,
                (audit_id, queue_id, job_id, json.dumps(detail, ensure_ascii=False), bare_shot, now),
            )
            conn.commit()
        return self.get_queue_item(queue_id)

    # ---- Answer Vault ----
    def upsert_answer_vault(
        self,
        question: str,
        answer: str,
        *,
        field_type: str = "text",
        source: str = "user",
        last_company: str = "",
        aliases: list[str] | None = None,
    ) -> dict[str, Any]:
        q_raw = question.strip()
        q_norm = normalize_question(q_raw)
        ans_clean = answer.strip()
        if not q_norm or not ans_clean:
            raise ValueError("Question and answer must be non-empty.")

        now = _now()
        with closing(self._connect()) as conn:
            existing = conn.execute(
                "SELECT * FROM answer_vault WHERE question_norm = ?",
                (q_norm,),
            ).fetchone()
            if existing:
                try:
                    merged_aliases = list(json.loads(existing["aliases_json"] or "[]"))
                except Exception:
                    merged_aliases = []
                for al in aliases or []:
                    al_clean = str(al).strip()
                    if al_clean and al_clean not in merged_aliases:
                        merged_aliases.append(al_clean)
                company_val = last_company.strip() or existing["last_company"]
                conn.execute(
                    """
                    UPDATE answer_vault
                    SET question_raw = ?,
                        aliases_json = ?,
                        answer_value = ?,
                        field_type = ?,
                        source = ?,
                        last_company = ?,
                        updated_at = ?
                    WHERE vault_id = ?
                    """,
                    (
                        q_raw,
                        json.dumps(merged_aliases, ensure_ascii=False),
                        ans_clean,
                        field_type or existing["field_type"],
                        source or existing["source"],
                        company_val,
                        now,
                        existing["vault_id"],
                    ),
                )
                vault_id = existing["vault_id"]
            else:
                vault_id = f"av-{uuid.uuid4().hex[:12]}"
                clean_aliases = []
                for al in aliases or []:
                    al_clean = str(al).strip()
                    if al_clean and al_clean not in clean_aliases:
                        clean_aliases.append(al_clean)
                conn.execute(
                    """
                    INSERT INTO answer_vault (
                        vault_id, question_raw, question_norm, aliases_json,
                        answer_value, field_type, source, last_company,
                        use_count, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                    """,
                    (
                        vault_id,
                        q_raw,
                        q_norm,
                        json.dumps(clean_aliases, ensure_ascii=False),
                        ans_clean,
                        field_type or "text",
                        source or "user",
                        last_company.strip(),
                        now,
                        now,
                    ),
                )
            conn.commit()
            row = conn.execute("SELECT * FROM answer_vault WHERE vault_id = ?", (vault_id,)).fetchone()
        assert row is not None
        return self._serialize_vault_row(row)

    def list_answer_vault(self, search: str = "") -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            if search.strip():
                like = f"%{search.strip()}%"
                rows = conn.execute(
                    """
                    SELECT * FROM answer_vault
                    WHERE question_raw LIKE ? OR question_norm LIKE ? OR answer_value LIKE ? OR last_company LIKE ?
                    ORDER BY use_count DESC, updated_at DESC
                    """,
                    (like, like, like, like),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM answer_vault ORDER BY use_count DESC, updated_at DESC"
                ).fetchall()
        return [self._serialize_vault_row(r) for r in rows]

    def lookup_answer_vault(self, question_label: str) -> dict[str, Any] | None:
        entries = self.list_answer_vault()
        return lookup_vault_match(question_label, entries)

    def increment_vault_use(self, vault_id: str) -> None:
        now = _now()
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE answer_vault SET use_count = use_count + 1, updated_at = ? WHERE vault_id = ?",
                (now, vault_id),
            )
            conn.commit()

    def delete_answer_vault(self, vault_id: str) -> bool:
        with closing(self._connect()) as conn:
            cur = conn.execute("DELETE FROM answer_vault WHERE vault_id = ?", (vault_id,))
            conn.commit()
            return int(cur.rowcount) > 0

    # ---- Audit Log ----
    def record_audit_event(
        self,
        queue_id: str,
        job_id: str,
        action: str,
        *,
        detail: dict[str, Any] | None = None,
        screenshot_path: str = "",
    ) -> dict[str, Any]:
        now = _now()
        audit_id = f"au-{uuid.uuid4().hex[:12]}"
        bare_shot = _bare_filename(screenshot_path)
        detail_str = json.dumps(detail or {}, ensure_ascii=False)
        with closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT INTO apply_audit_log (audit_id, queue_id, job_id, action, detail_json, screenshot_path, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (audit_id, queue_id, job_id, action, detail_str, bare_shot, now),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM apply_audit_log WHERE audit_id = ?", (audit_id,)).fetchone()
        assert row is not None
        return self._serialize_audit_row(row)

    def list_audit_events(self, job_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        safe_limit = max(1, min(500, int(limit)))
        with closing(self._connect()) as conn:
            if job_id:
                rows = conn.execute(
                    "SELECT * FROM apply_audit_log WHERE job_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (job_id, safe_limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM apply_audit_log ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (safe_limit,),
                ).fetchall()
        return [self._serialize_audit_row(r) for r in rows]
