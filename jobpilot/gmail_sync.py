"""Safe Gmail CLI bridge (draft creation + read-only reply/bounce scan — NEVER auto-sends!)."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from jobpilot.fact_guard import is_emailed_company_blocked


def gmail_cli_available() -> bool:
    return shutil.which("gmail") is not None


def _sanitize_win_arg(text: str) -> str:
    # Avoid cmd.exe shim metacharacters (%, ", &, |, <, >) per gmail CLI Windows rules
    cleaned = text.replace('"', "'").replace("%", " pct").replace("&", " and ")
    cleaned = re.sub(r"[|<>]+", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def create_gmail_draft(
    *,
    to_email: str,
    subject: str,
    markdown_body: str,
    resume_path: str = "",
    company_key: str = "",
    company_name: str = "",
) -> dict[str, Any]:
    """Create a reviewable draft inside the user's connected Gmail (HITL — user clicks Send manually)."""
    to_clean = to_email.strip()
    blocked, reason = is_emailed_company_blocked(
        company_key=company_key,
        company_name=company_name,
        to_email=to_clean,
    )
    if blocked:
        return {"ok": False, "blocked": True, "error": reason}
    if not gmail_cli_available():
        return {
            "ok": False,
            "error": "Gmail CLI is not on PATH in this shell. Copy the email or use the Antigravity Gmail plugin.",
        }
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", to_clean):
        return {"ok": False, "error": f"Invalid email address: {to_email}"}

    safe_subj = _sanitize_win_arg(subject)[:140] or "AI Engineer Application"
    with tempfile.TemporaryDirectory(prefix="jp_draft_") as td:
        body_file = Path(td) / "body.md"
        body_file.write_text(markdown_body, encoding="utf-8")
        cmd = [
            "gmail",
            "mutate",
            "create-draft",
            "--to",
            to_clean,
            "--subject",
            safe_subj,
            "--md",
            "--body-file",
            str(body_file),
        ]
        if resume_path and Path(resume_path).exists():
            cmd.extend(["--file", str(Path(resume_path))])
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=35)
        output = (proc.stdout + "\n" + proc.stderr).strip()
        if proc.returncode != 0:
            return {"ok": False, "error": output[:400]}
        return {"ok": True, "message": output[:200], "to": to_clean, "subject": safe_subj}


def scan_recent_application_emails(max_results: int = 12) -> dict[str, Any]:
    """Read-only inbox check for bounces, recruiter replies, assessments, or interviews."""
    if not gmail_cli_available():
        return {"ok": False, "error": "Gmail CLI not available in this shell.", "items": []}
    query = "newer_than:14d (interview OR assessment OR application OR mailer-daemon OR hiring OR recruiter)"
    proc = subprocess.run(
        ["gmail", "readonly", "search", query, "--max", str(max(1, min(25, max_results)))],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=25,
    )
    if proc.returncode != 0:
        return {"ok": False, "error": (proc.stderr or proc.stdout).strip()[:400], "items": []}
    return {"ok": True, "raw": proc.stdout.strip()}
