"""Official public ATS job discovery & fetcher (Greenhouse, Lever, Ashby, SmartRecruiters).

Zero anti-bot bypass or scraping — queries only documented public read-only JSON endpoints.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import html
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

from jobpilot.registry import CompanyEntry, find_known_company

HTML_TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"[ \t]+")
NL_RE = re.compile(r"\n{3,}")


def is_safe_http_url(url: str) -> bool:
    try:
        parsed = urlparse(url.strip())
        return parsed.scheme in ("https", "http") and bool(parsed.netloc)
    except Exception:
        return False


def strip_html(raw: str) -> str:
    if not raw:
        return ""
    text = html.unescape(raw)
    text = re.sub(r"</?(?:p|div|br|li|h[1-6]|tr)[^>]*>", "\n", text, flags=re.I)
    text = HTML_TAG_RE.sub("", text)
    text = WS_RE.sub(" ", text)
    lines = [ln.strip() for ln in text.splitlines()]
    cleaned = "\n".join(lines)
    return NL_RE.sub("\n\n", cleaned).strip()


def _make_job_id(company_key: str, ats: str, ext_id: str) -> str:
    digest = hashlib.sha256(f"{company_key}:{ats}:{ext_id}".encode()).hexdigest()[:14]
    return f"jp-{digest}"


def _slug_candidates(name: str) -> list[str]:
    clean = re.sub(r"[^a-z0-9]+", " ", name.lower().strip()).strip()
    compact = clean.replace(" ", "")
    dashed = clean.replace(" ", "-")
    cands = [compact, dashed]
    for suffix in ("ai", "hq", "inc", "tech", "io", "labs", "work"):
        if compact and not compact.endswith(suffix):
            cands.append(f"{compact}{suffix}")
    if compact.endswith("ai") and len(compact) > 3:
        cands.append(compact[:-2])
    out: list[str] = []
    for c in cands:
        if c and c not in out:
            out.append(c)
    return out[:6]


def fetch_greenhouse(slug: str, company_key: str, company_name: str, *, include_content: bool = True) -> list[dict[str, Any]]:
    url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"
    params = {"content": "true"} if include_content else {}
    resp = httpx.get(url, params=params, timeout=18.0, follow_redirects=True)
    resp.raise_for_status()
    items = resp.json().get("jobs", [])
    out: list[dict[str, Any]] = []
    for it in items:
        j_url = str(it.get("absolute_url") or "")
        if not is_safe_http_url(j_url):
            continue
        ext_id = str(it.get("id", ""))
        loc = str((it.get("location") or {}).get("name") or "Unspecified")
        depts = [d.get("name", "") for d in (it.get("departments") or []) if d.get("name")]
        desc = strip_html(str(it.get("content") or ""))[:12_000]
        out.append(
            {
                "job_id": _make_job_id(company_key, "greenhouse", ext_id),
                "company_key": company_key,
                "company_name": company_name,
                "ats": "greenhouse",
                "external_id": ext_id,
                "title": str(it.get("title") or "Untitled Role").strip(),
                "location": loc,
                "department": ", ".join(depts),
                "url": j_url,
                "description": desc,
                "posted_at": str(it.get("updated_at") or it.get("first_published") or ""),
            }
        )
    return out


def fetch_lever(slug: str, company_key: str, company_name: str) -> list[dict[str, Any]]:
    url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
    resp = httpx.get(url, timeout=18.0, follow_redirects=True)
    resp.raise_for_status()
    items = resp.json()
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for it in items:
        j_url = str(it.get("hostedUrl") or it.get("applyUrl") or "")
        if not is_safe_http_url(j_url):
            continue
        ext_id = str(it.get("id", ""))
        cats = it.get("categories") or {}
        loc = str(cats.get("location") or cats.get("allLocations") or "Unspecified")
        if isinstance(cats.get("allLocations"), list) and cats["allLocations"] and loc == "Unspecified":
            loc = ", ".join(str(x) for x in cats["allLocations"])
        dept = str(cats.get("team") or cats.get("department") or "")
        desc_parts = [str(it.get("descriptionPlain") or strip_html(str(it.get("description") or "")))]
        for lst in it.get("lists") or []:
            desc_parts.append(str(lst.get("text") or "") + "\n" + strip_html(str(lst.get("content") or "")))
        out.append(
            {
                "job_id": _make_job_id(company_key, "lever", ext_id),
                "company_key": company_key,
                "company_name": company_name,
                "ats": "lever",
                "external_id": ext_id,
                "title": str(it.get("text") or "Untitled Role").strip(),
                "location": loc,
                "department": dept,
                "url": j_url,
                "description": "\n\n".join(p for p in desc_parts if p)[:12_000],
                "posted_at": str(it.get("createdAt") or ""),
            }
        )
    return out


def fetch_ashby(slug: str, company_key: str, company_name: str) -> list[dict[str, Any]]:
    url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
    resp = httpx.get(url, timeout=18.0, follow_redirects=True)
    resp.raise_for_status()
    items = resp.json().get("jobs", [])
    out: list[dict[str, Any]] = []
    for it in items:
        j_url = str(it.get("jobUrl") or it.get("applyUrl") or "")
        if not is_safe_http_url(j_url):
            continue
        ext_id = str(it.get("id") or j_url.rsplit("/", 1)[-1])
        loc = str(it.get("location") or "Unspecified")
        if it.get("isRemote") and "remote" not in loc.lower():
            loc = f"{loc} (Remote)"
        dept = str(it.get("department") or it.get("team") or "")
        desc = str(it.get("descriptionPlain") or strip_html(str(it.get("descriptionHtml") or "")))[:12_000]
        out.append(
            {
                "job_id": _make_job_id(company_key, "ashby", ext_id),
                "company_key": company_key,
                "company_name": company_name,
                "ats": "ashby",
                "external_id": ext_id,
                "title": str(it.get("title") or "Untitled Role").strip(),
                "location": loc,
                "department": dept,
                "url": j_url,
                "description": desc,
                "posted_at": str(it.get("publishedAt") or ""),
            }
        )
    return out


def fetch_smartrecruiters(slug: str, company_key: str, company_name: str, *, limit: int = 100) -> list[dict[str, Any]]:
    url = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings"
    # Filter to India first so huge global boards like Bosch (5,000+ roles) return relevant India tech roles fast
    resp = httpx.get(url, params={"country": "in", "limit": limit}, timeout=18.0, follow_redirects=True)
    resp.raise_for_status()
    items = resp.json().get("content", [])
    if not items:
        resp = httpx.get(url, params={"limit": min(limit, 50)}, timeout=18.0, follow_redirects=True)
        resp.raise_for_status()
        items = resp.json().get("content", [])
    out: list[dict[str, Any]] = []
    for it in items:
        ext_id = str(it.get("id") or "")
        j_url = f"https://jobs.smartrecruiters.com/{slug}/{ext_id}"
        loc_obj = it.get("location") or {}
        parts = [loc_obj.get("city"), loc_obj.get("region"), loc_obj.get("country")]
        loc = ", ".join(str(p) for p in parts if p) or "India"
        if loc_obj.get("remote"):
            loc += " (Remote)"
        dept = str((it.get("department") or {}).get("label") or "")
        exp = str((it.get("experienceLevel") or {}).get("label") or "")
        out.append(
            {
                "job_id": _make_job_id(company_key, "smartrecruiters", ext_id),
                "company_key": company_key,
                "company_name": company_name,
                "ats": "smartrecruiters",
                "external_id": ext_id,
                "title": str(it.get("name") or "Untitled Role").strip(),
                "location": loc,
                "department": dept,
                "url": j_url,
                "description": f"Experience level: {exp}. Department: {dept}. Location: {loc}.".strip(),
                "posted_at": str(it.get("releasedDate") or ""),
            }
        )
    return out


@dataclass
class DiscoveryResult:
    company_key: str
    company_name: str
    ats: str
    slug: str
    careers_url: str
    public_email: str
    note: str
    jobs: list[dict[str, Any]]


def _probe_single(ats: str, slug: str) -> tuple[str, str, str] | None:
    try:
        if ats == "greenhouse":
            u = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"
            r = httpx.get(u, timeout=6.0, follow_redirects=True)
            if r.status_code == 200 and r.json().get("jobs"):
                return ("greenhouse", slug, f"https://boards.greenhouse.io/{slug}")
        elif ats == "ashby":
            u = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
            r = httpx.get(u, timeout=6.0, follow_redirects=True)
            if r.status_code == 200 and r.json().get("jobs"):
                return ("ashby", slug, f"https://jobs.ashbyhq.com/{slug}")
        elif ats == "lever":
            u = f"https://api.lever.co/v0/postings/{slug}?mode=json"
            r = httpx.get(u, timeout=6.0, follow_redirects=True)
            if r.status_code == 200 and isinstance(r.json(), list) and len(r.json()) > 0:
                return ("lever", slug, f"https://jobs.lever.co/{slug}")
        elif ats == "smartrecruiters":
            u = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=1"
            r = httpx.get(u, timeout=6.0, follow_redirects=True)
            if r.status_code == 200 and int(r.json().get("totalFound", 0)) > 0:
                return ("smartrecruiters", slug, f"https://careers.smartrecruiters.com/{slug}")
    except Exception:
        return None
    return None


def _parse_direct_ats_url(raw: str) -> tuple[str, str, str] | None:
    s = raw.strip()
    m_gh = re.search(r"(?:job-boards|boards(?:-api)?)\.greenhouse\.io/(?:v1/boards/)?([A-Za-z0-9_-]+)", s, re.I)
    if m_gh:
        slug = m_gh.group(1)
        if slug.lower() == "embed":
            qs = parse_qs(urlparse(s).query)
            for_vals = qs.get("for") or []
            if for_vals and re.match(r"^[A-Za-z0-9_-]+$", for_vals[0]):
                slug = for_vals[0]
            else:
                slug = ""
        if slug:
            return ("greenhouse", slug, f"https://boards.greenhouse.io/{slug}")
    m_ab = re.search(r"jobs\.ashbyhq\.com/([A-Za-z0-9_.-]+)", s, re.I)
    if m_ab:
        slug = m_ab.group(1)
        return ("ashby", slug, f"https://jobs.ashbyhq.com/{slug}")
    m_lv = re.search(r"jobs\.lever\.co/([A-Za-z0-9_.-]+)", s, re.I)
    if m_lv:
        slug = m_lv.group(1)
        return ("lever", slug, f"https://jobs.lever.co/{slug}")
    m_sr = re.search(r"(?:jobs|careers)\.smartrecruiters\.com/([A-Za-z0-9_.-]+)", s, re.I)
    if m_sr:
        slug = m_sr.group(1)
        return ("smartrecruiters", slug, f"https://careers.smartrecruiters.com/{slug}")
    return None


def _fetch_for_ats(ats: str, slug: str, key: str, name: str) -> list[dict[str, Any]]:
    if ats == "greenhouse":
        return fetch_greenhouse(slug, key, name, include_content=True)
    if ats == "lever":
        return fetch_lever(slug, key, name)
    if ats == "ashby":
        return fetch_ashby(slug, key, name)
    if ats == "smartrecruiters":
        return fetch_smartrecruiters(slug, key, name)
    return []


def discover_and_fetch_company(query: str) -> DiscoveryResult:
    """Given ANY company name or ATS URL, auto-discover its official job board and fetch open roles."""
    raw = query.strip()
    if not raw:
        raise ValueError("Company name cannot be empty.")

    # 1. Direct ATS URL pasted by user (Greenhouse / Lever / Ashby)
    direct = _parse_direct_ats_url(raw)
    if direct:
        ats, slug, c_url = direct
        key = re.sub(r"[^a-z0-9]+", "", slug.lower()) or "company"
        name = slug.replace("-", " ").replace("_", " ").title()
        jobs = _fetch_for_ats(ats, slug, key, name)
        return DiscoveryResult(key, name, ats, slug, c_url, "", f"Discovered via direct {ats} URL", jobs)

    # 2. Known curated registry entry (36 live JSON boards + 35 official Big Tech / India MNC portals)
    known: CompanyEntry | None = find_known_company(raw)
    if known:
        if known.ats == "portal":
            # Create a high-priority portal tracking card so Amaan immediately gets a tailored Apply Kit + link!
            portal_job = {
                "job_id": _make_job_id(known.key, "portal", "entry-ai-swe-2026"),
                "company_key": known.key,
                "company_name": known.name,
                "ats": "portal",
                "external_id": "portal-2026",
                "title": f"Entry-Level AI Engineer / Software Engineer (2026 Grad Portal) — {known.name}",
                "location": "India (Official Career Portal)",
                "department": "AI / Engineering",
                "url": known.careers_url,
                "description": (
                    f"{known.name} hosts roles on its official custom/Workday portal (no open public JSON feed). "
                    f"Notes: {known.note or 'Filter for India -> Entry-Level / New Grad / AI / SWE.'} "
                    f"Use the tailored Apply Kit, Referral DM, and Chrome Auto-Filler extension to apply in ~20 seconds."
                ),
                "posted_at": "",
            }
            return DiscoveryResult(
                known.key, known.name, "portal", known.slug, known.careers_url, known.public_email, known.note, [portal_job]
            )
        jobs = _fetch_for_ats(known.ats, known.slug, known.key, known.name)
        return DiscoveryResult(
            known.key, known.name, known.ats, known.slug, known.careers_url, known.public_email, known.note, jobs
        )

    # 3. Auto-discover unknown company across Greenhouse, Ashby, Lever, SmartRecruiters concurrently!
    key = re.sub(r"[^a-z0-9]+", "", raw.lower()) or "company"
    pretty_name = raw if any(c.isupper() for c in raw) else raw.title()
    cands = _slug_candidates(raw)
    tasks: list[tuple[str, str]] = []
    for s in cands:
        for ats in ("greenhouse", "ashby", "lever"):
            tasks.append((ats, s))
    tasks.append(("smartrecruiters", pretty_name.replace(" ", "")))

    found: tuple[str, str, str] | None = None
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        futs = [pool.submit(_probe_single, ats, slug) for ats, slug in tasks]
        for fut in concurrent.futures.as_completed(futs):
            res = fut.result()
            if res is not None:
                found = res
                break

    if found:
        ats, slug, c_url = found
        jobs = _fetch_for_ats(ats, slug, key, pretty_name)
        return DiscoveryResult(key, pretty_name, ats, slug, c_url, "", f"Auto-discovered on {ats.title()}", jobs)

    # 4. Graceful fallback: Google-filtered official careers link + ready-to-use Apply Kit card
    search_url = f"https://www.google.com/search?q={raw.replace(' ', '+')}+careers+India+AI+Software+Engineer+2026"
    fallback_job = {
        "job_id": _make_job_id(key, "portal", "careers-search"),
        "company_key": key,
        "company_name": pretty_name,
        "ats": "portal",
        "external_id": "custom-portal",
        "title": f"AI / Software Engineer (2026 Grad — Search Official Portal) — {pretty_name}",
        "location": "India / Remote",
        "department": "Engineering / AI",
        "url": search_url,
        "description": (
            f"No public Greenhouse/Lever/Ashby/SmartRecruiters JSON board matched '{pretty_name}'. "
            "Open the official careers page (or paste a Greenhouse/Lever/Ashby board URL directly into JobPilot!) "
            "and use the tailored Cover Note, Referral DM, and Chrome Auto-Filler."
        ),
        "posted_at": "",
    }
    return DiscoveryResult(
        key,
        pretty_name,
        "portal",
        key,
        search_url,
        "",
        "Uses custom ATS (no public JSON feed). Tip: paste a direct Greenhouse/Lever/Ashby link anytime.",
        [fallback_job],
    )
