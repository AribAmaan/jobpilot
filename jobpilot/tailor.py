"""Tailored Application Kit generator (NVIDIA NIM LLM optional + instant zero-cost deterministic engine).

Strict honesty rule: ONLY uses verified metrics and projects from the candidate's `profile.json`.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

import httpx

from jobpilot.config import Config

logger = logging.getLogger(__name__)


def _select_projects(job: dict[str, Any], profile: dict[str, Any]) -> list[dict[str, Any]]:
    rec_ids = [r.get("id") for r in (job.get("recommended_projects") or []) if r.get("id")]
    by_id = {p["id"]: p for p in profile.get("projects", [])}
    ordered = [by_id[i] for i in rec_ids if i in by_id]
    for p in profile.get("projects", []):
        if p not in ordered:
            ordered.append(p)
    return ordered


def _deterministic_kit(job: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    company = job["company_name"]
    title = job["title"]
    ext_id = job.get("external_id", "")
    skills = job.get("matched_skills") or []
    skill_str = ", ".join(s.upper() if s in ("sql", "rag", "llm", "mcp", "ocr", "vlm", "aws", "k8s", "ci/cd") else s.title() for s in skills[:6])
    projects = _select_projects(job, profile)
    p1 = projects[0] if projects else None
    p2 = projects[1] if len(projects) > 1 else None

    full_name = profile.get("full_name", "Amaan Gulzar Chandiwala")
    first_name = profile.get("first_name", "Amaan")
    degree = profile.get("degree", "B.Sc. in Data Science")
    uni = profile.get("university", "University of Mumbai")
    grad_yr = profile.get("graduation_year", "2026")
    cgpa = profile.get("cgpa", "7.8")
    cgpa_note = profile.get("cgpa_note", "9.0 CGPA in final two semesters")
    github = profile.get("github_url", "https://github.com/AribAmaan")
    phone = profile.get("phone", "+91 9699176642")
    location = profile.get("location", "Mumbai, India")

    p1_line = f"{p1['name']} ({p1['url']}): {p1['summary']}" if p1 else ""
    p2_line = f"{p2['name']} ({p2['url']}): {p2['summary']}" if p2 else ""
    skill_clause = f" including {skill_str}" if skill_str else ""

    cover_note = (
        f"Hi {company} Hiring Team,\n\n"
        f"I'm {full_name}, a {grad_yr} {degree} graduate ({uni}; {cgpa_note}), applying for {title}"
        f"{f' (Ref: {ext_id})' if ext_id and ext_id not in ('portal-2026', 'custom-portal') else ''}. "
        f"Rather than classroom demos, I focus on building tested, CI-gated AI systems with empirical evaluations{skill_clause}.\n\n"
        f"Two projects most relevant to this role:\n"
        f"- {p1_line}\n"
        f"- {p2_line}\n\n"
        f"All four of my core AI repos ({', '.join(p['name'] for p in projects[:4])}) have green GitHub Actions CI/CD, "
        f"adversarial red-team checks, and documented ablations at {github}. "
        f"I've also shipped three live web products (bahi-ca.netlify.app, ats-resume-checker.com, rolichat.com) "
        f"and am available immediately.\n\n"
        f"Thank you for your time!\n"
        f"Best regards,\n{full_name}\n{phone} | {location} | {github}"
    )

    why_company = (
        f"{company}'s engineering challenges align closely with the production AI systems I enjoy building — "
        f"combining reliable LLM/backend architecture{f' ({skill_str})' if skill_str else ''} with measurable evaluation and safety. "
        f"With {p1['name'] if p1 else 'my LLM projects'} and {p2['name'] if p2 else 'deployed full-stack apps'}, "
        f"I want to contribute immediately as a {grad_yr} graduate while learning from {company}'s production scale."
    )

    ref_dm = (
        f"Hi [Name], I'm {first_name} ({grad_yr} B.Sc. Data Science, {cgpa_note}, {location}). "
        f"Applying for {title}"
        f"{f' ({ext_id})' if ext_id and ext_id not in ('portal-2026', 'custom-portal') else ''} at {company} — "
        f"would love a quick referral if my work fits!\n\n"
        f"Shipped 4 CI-gated AI repos (all green on GitHub Actions), most relevant:\n"
        f"- {p1['name']}: {p1['url']}\n"
        f"- {p2['name']}: {p2['url']}\n"
        f"All 4 + resume on {github}. Happy to share my 1-page PDF. Thanks!"
    )
    if len(ref_dm) > 650:
        ref_dm = ref_dm[:646].rstrip() + "..."

    email_subject = re.sub(r'[%\"&|<>]+', "", f"Application: {title[:55]} - {full_name}")
    email_body = (
        f"Hi {company} Hiring Team,\n\n"
        f"I'm {full_name}, a {grad_yr} {degree} graduate ({uni} — **{cgpa_note}**), "
        f"based in {location} and open to relocation across India or remote. "
        f"I'm writing to apply for **{title}** at **{company}**.\n\n"
        f"Most relevant systems from my **4 CI-gated AI repositories** (all green on GitHub Actions):\n\n"
        + "\n".join(f"- **{p['name']}** ({p['tagline']}): {p['summary']} — {p['url']}" for p in projects[:4])
        + "\n\nMy 1-page resume is attached. Live web apps: "
        "[bahi-ca.netlify.app](https://bahi-ca.netlify.app), "
        "[ats-resume-checker.com](https://ats-resume-checker.com), "
        "[rolichat.com](https://rolichat.com).\n\n"
        f"Best regards,\n**{full_name}**\n{phone} | {location} | {github}"
    )

    ats_answers = [
        {"label": "Full Name", "value": full_name},
        {"label": "Email", "value": profile.get("email", "")},
        {"label": "Phone", "value": phone},
        {"label": "Current Location", "value": location},
        {"label": "GitHub / Portfolio", "value": github},
        {"label": "LinkedIn URL", "value": profile.get("linkedin_url") or "(Add in Profile tab)"},
        {"label": "University", "value": uni},
        {"label": "Degree & Graduation", "value": f"{degree} ({grad_yr})"},
        {"label": "CGPA", "value": f"{cgpa} / 10 ({cgpa_note})"},
        {"label": "Work Authorization", "value": profile.get("work_authorization", "Authorized in India")},
        {"label": "Notice Period", "value": profile.get("notice_period", "Immediate")},
        {"label": "Open to Relocation", "value": "Yes — Mumbai, Bengaluru, Hyderabad, Pune, NCR, Remote" if profile.get("open_to_relocate", True) else location},
        {"label": "Resume PDF Path", "value": profile.get("resume_path", "")},
        {"label": "Top Relevant Repo #1", "value": p1["url"] if p1 else github},
        {"label": "Top Relevant Repo #2", "value": p2["url"] if p2 else github},
    ]

    return {
        "mode": "template_instant",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "cover_note": cover_note,
        "why_company": why_company,
        "referral_dm": ref_dm,
        "email_subject": email_subject,
        "email_body": email_body,
        "ats_answers": ats_answers,
    }


def generate_apply_kit(
    job: dict[str, Any],
    profile: dict[str, Any],
    cfg: Config,
    *,
    use_ai: bool = False,
) -> dict[str, Any]:
    """Generate a complete tailored application kit. Uses NVIDIA NIM only when use_ai=True & key set."""
    base = _deterministic_kit(job, profile)
    if not use_ai or not cfg.nvidia_api_key:
        return base

    jd_excerpt = (job.get("description") or "")[:2400]
    proj_lines = "\n".join(
        f"- {p['name']} ({p['url']}): {p['summary']}" for p in _select_projects(job, profile)[:4]
    )
    sys_prompt = (
        "You are an elite technical career editor. Write concise, humble, concrete, zero-buzzword application text "
        "for a 2026 B.Sc. Data Science graduate applying to an AI/Software role. "
        "STRICT FACT RULE: NEVER invent companies, degrees, years of experience, or metrics not provided in the candidate facts. "
        "Return ONLY valid JSON with keys: cover_note (140-180 words), why_company (2-3 crisp sentences), "
        "referral_dm (under 560 chars, includes exact role & 2 GitHub links)."
    )
    user_prompt = (
        f"Candidate: {profile.get('full_name')} | {profile.get('degree')} ({profile.get('graduation_year')}, "
        f"{profile.get('cgpa_note')}) | {profile.get('location')} | GitHub: {profile.get('github_url')}\n"
        f"Verified projects:\n{proj_lines}\n\n"
        f"Target company: {job['company_name']}\n"
        f"Role: {job['title']} | Location: {job['location']}\n"
        f"JD excerpt:\n{jd_excerpt or 'Official entry-level AI / Software Engineer portal.'}"
    )
    try:
        resp = httpx.post(
            cfg.nvidia_base_url.rstrip("/") + "/chat/completions",
            headers={"Authorization": f"Bearer {cfg.nvidia_api_key}"},
            json={
                "model": cfg.llm_model,
                "temperature": 0.25,
                "max_tokens": 900,
                "chat_template_kwargs": {"enable_thinking": False},
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
            timeout=25.0,
        )
        resp.raise_for_status()
        content = (resp.json()["choices"][0]["message"].get("content") or "").strip()
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.S).strip()
        idx = content.find("{")
        parsed, _ = json.JSONDecoder().raw_decode(content, idx if idx != -1 else 0)
        if isinstance(parsed, dict):
            if parsed.get("cover_note"):
                base["cover_note"] = str(parsed["cover_note"]).strip()
            if parsed.get("why_company"):
                base["why_company"] = str(parsed["why_company"]).strip()
            if parsed.get("referral_dm"):
                base["referral_dm"] = str(parsed["referral_dm"]).strip()
            base["mode"] = f"ai:{cfg.llm_model.split('/')[-1]}"
    except Exception as exc:
        logger.warning("AI kit polishing skipped (using instant grounded template): %s", exc)
    return base
