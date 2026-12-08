"""Instant, transparent 0-100 job fit scorer tuned for 2026 grad AI Engineer / ML / SWE roles."""

from __future__ import annotations

import re
from typing import Any

INDIA_RE = re.compile(
    r"\b(india|mumbai|bengaluru|bangalore|hyderabad|pune|noida|gurugram|gurgaon|"
    r"chennai|delhi|ncr|kolkata|ahmedabad|navi mumbai|indore|jaipur|kochi|apac)\b",
    re.I,
)
REMOTE_RE = re.compile(r"\b(remote|anywhere|distributed|work from home|wfh|hybrid)\b", re.I)

ROLE_HIGH_RE = re.compile(
    r"\b(ai engineer|genai|generative ai|llm|agentic|ml engineer|machine learning|"
    r"applied ai|applied scientist|nlp|computer vision|ocr|document ai|rag|mlops|ai platform|"
    r"ai/ml|deep learning|data scientist)\b",
    re.I,
)
ROLE_MED_RE = re.compile(
    r"\b(software engineer|software developer|sde|backend engineer|full[\s-]?stack|"
    r"python engineer|platform engineer|data engineer|analytics engineer|developer experience|"
    r"forward deployed|solutions engineer|associate engineer|product engineer|data analyst)\b",
    re.I,
)
ROLE_NON_TECH_RE = re.compile(
    r"\b(account executive|sales|recruiter|talent partner|people partner|hr |human resources|"
    r"legal counsel|attorney|lawyer|payroll|tax manager|copywriter|brand designer|"
    r"marketing|office manager|receptionist|executive assistant|nurse|driver|warehouse|"
    r"customer support specialist|payroll|facilities|chef|procurement|accountant)\b",
    re.I,
)
ENTRY_RE = re.compile(
    r"\b(new grad|university grad|campus|fresher|entry[\s-]?level|early career|junior|"
    r"intern|internship|apprentice|trainee|graduate|associate|sde[\s-]?1|sde[\s-]?i\b|"
    r"l3\b|ic1\b|0[\s\-–]+2\s*(?:yrs?|years?)|0[\s\-–]+1\s*(?:yrs?|years?)|2026)\b",
    re.I,
)
SENIOR_TITLE_RE = re.compile(
    r"\b(staff|principal|distinguished|fellow|director|vp|vice president|head of|"
    r"chief|manager|lead|architect|sr\.?|senior|iii|iv|l6|l7|l8|ic5|ic6)\b",
    re.I,
)
YEARS_EXP_RE = re.compile(r"(\d+)\s*\+?\s*(?:years?|yrs?)\s+(?:of\s+)?(?:experience|exp|industry|professional)", re.I)


def score_job(
    *,
    title: str,
    location: str,
    description: str,
    profile: dict[str, Any],
    department: str = "",
) -> dict[str, Any]:
    """Compute a 0-100 match score, flags, seniority warnings, and top matching GitHub repos."""
    t_low = title.lower()
    loc_low = location.lower()
    full_text = f"{title} {department} {description[:5000]}".lower()

    is_india = bool(INDIA_RE.search(location)) or (
        "india" in loc_low or ("remote" in loc_low and "india" in description[:800].lower())
    )
    is_remote = bool(REMOTE_RE.search(location))
    is_entry = bool(ENTRY_RE.search(title) or ENTRY_RE.search(description[:1200]))

    score = 0
    reasons: list[str] = []
    seniority_warning = ""

    # 1. Role relevance (0..40)
    if ROLE_NON_TECH_RE.search(title) and not (ROLE_HIGH_RE.search(title) or ROLE_MED_RE.search(title)):
        score += 2
        reasons.append("Non-engineering role")
    elif ROLE_HIGH_RE.search(title):
        score += 38
        reasons.append("Direct AI/ML/LLM role match")
    elif ROLE_MED_RE.search(title):
        score += 28
        reasons.append("Core SWE / Data / Platform match")
        if ROLE_HIGH_RE.search(full_text):
            score += 6
            reasons.append("AI/LLM stack in JD")
    elif ROLE_HIGH_RE.search(full_text):
        score += 18
        reasons.append("AI keywords in description")

    # 2. Skill overlap (0..26)
    matched_skills: list[str] = []
    for sk in profile.get("skills", []):
        sk_l = sk.lower().strip()
        if len(sk_l) <= 2:
            continue
        if re.search(rf"(?<![a-z0-9]){re.escape(sk_l)}(?![a-z0-9])", full_text):
            if sk_l not in matched_skills:
                matched_skills.append(sk_l)
    skill_pts = min(26, len(matched_skills) * 4)
    score += skill_pts
    if matched_skills:
        reasons.append(f"{len(matched_skills)} skills matched")

    # 3. Location fit (0..20)
    if is_india:
        score += 20
        reasons.append("India location")
        if "mumbai" in loc_low:
            score += 4
            reasons.append("Mumbai local hub")
    elif is_remote:
        score += 13
        reasons.append("Remote/distributed")
    else:
        reasons.append("Outside India (relocation/visa check)")

    # 4. Experience / Seniority fit (-22..+14)
    if is_entry and not SENIOR_TITLE_RE.search(t_low):
        score += 14
        reasons.append("2026 grad / entry-level friendly")
    elif SENIOR_TITLE_RE.search(t_low):
        m_sen = SENIOR_TITLE_RE.search(t_low)
        tag = m_sen.group(0) if m_sen else "senior"
        seniority_warning = f"Title looks senior ({tag})"
        score -= 18
    else:
        # Check minimum years in JD text
        yrs = [int(m.group(1)) for m in YEARS_EXP_RE.finditer(description[:3500]) if int(m.group(1)) <= 20]
        min_yr = min(yrs) if yrs else None
        if min_yr is not None:
            if min_yr <= 2:
                score += 10
                is_entry = True
                reasons.append(f"Asks {min_yr}+ yrs (early career)")
            elif min_yr >= 5:
                seniority_warning = f"JD asks {min_yr}+ years exp"
                score -= 15
            else:
                seniority_warning = f"JD asks {min_yr}+ years exp (stretch)"
                score -= 5

    # 5. Rank Amaan's 4 live GitHub projects for this exact JD
    proj_scores: list[tuple[int, dict[str, Any]]] = []
    for proj in profile.get("projects", []):
        hits = sum(1 for tag in proj.get("tags", []) if tag.lower() in full_text)
        proj_scores.append((hits, proj))
    proj_scores.sort(key=lambda x: x[0], reverse=True)
    recommended = [
        {"id": p["id"], "name": p["name"], "url": p["url"], "hits": h, "tagline": p["tagline"]}
        for h, p in proj_scores[:2]
    ]

    return {
        "score": max(0, min(100, score)),
        "is_india": is_india,
        "is_remote": is_remote,
        "is_entry_level": is_entry,
        "seniority_warning": seniority_warning,
        "matched_skills": matched_skills[:12],
        "recommended_projects": recommended,
        "reasons": reasons[:5],
    }
