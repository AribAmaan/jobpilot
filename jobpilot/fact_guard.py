"""Fact-accuracy guard, question normalization, Answer Vault matching, and safety blockers."""

from __future__ import annotations

import html
import json
import re
import unicodedata
from dataclasses import dataclass
from email.utils import parseaddr
from typing import Any

ALREADY_EMAILED_COMPANY_KEYS = frozenset(
    {"fractal", "cleartax", "c5i", "mathco", "latentview", "tigeranalytics"}
)
ALREADY_EMAILED_DOMAINS = frozenset(
    {
        "fractal.ai",
        "cleartax.in",
        "clear.in",
        "c5i.ai",
        "course5i.com",
        "mathco.com",
        "themathcompany.com",
        "latentview.com",
        "tigeranalytics.com",
    }
)
ALREADY_EMAILED_NAME_TOKENS = (
    "fractal",
    "cleartax",
    "course5i",
    "c5i",
    "mathco",
    "latentview",
    "tiger analytics",
)

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "at",
        "be",
        "by",
        "did",
        "do",
        "does",
        "enter",
        "for",
        "has",
        "have",
        "how",
        "if",
        "in",
        "is",
        "of",
        "on",
        "or",
        "please",
        "provide",
        "the",
        "to",
        "was",
        "were",
        "what",
        "which",
        "with",
        "you",
        "your",
    }
)

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_REQ_OPT_PAREN_RE = re.compile(r"\(\s*(?:required|optional)\s*\)", re.I)
_REQ_OPT_BRACK_RE = re.compile(r"\[\s*(?:required|optional)\s*\]", re.I)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9+#\s]+")
_WS_RE = re.compile(r"\s+")

_CAPTCHA_RE = re.compile(r"\b(captcha|recaptcha|hcaptcha|turnstile|verify you are human)\b", re.I)
_AUTH_OTP_RE = re.compile(
    r"\b(password|passcode|otp|one[\s_-]*time|verification code|2fa|mfa)\b",
    re.I,
)
_LEGAL_CHECK_RADIO_RE = re.compile(
    r"\b(terms|privacy|policy|consent|agree\w*|acknowledg\w*|certif\w*|declaration\w*|"
    r"background check|code of conduct|eeo|equal opportunity|equal employment|gender|race|ethnicity|"
    r"veteran\w*|disabilit\w*|transgender|pronoun\w*|signature\w*)\b",
    re.I,
)
_LEGAL_AUTHORIZE_RE = re.compile(r"\bauthorize\b", re.I)
_WORK_AUTH_RE = re.compile(
    r"\b(work authorization|authori[sz]ed to work|legally authori[sz]ed)\b",
    re.I,
)
_LEGAL_SELECT_RE = re.compile(
    r"\b(terms|privacy|consent|agree\w*|acknowledg\w*|certif\w*|declaration\w*|"
    r"background check|code of conduct|signature\w*)\b",
    re.I,
)
_ESIGNATURE_RE = re.compile(
    r"\b(e[\s_-]*signature\w*|electronic signature\w*|digital signature\w*|"
    r"candidate signature\w*|applicant signature\w*|signature\w*|"
    r"full name to sign|type your name to sign|sign here)\b",
    re.I,
)

_NON_INDIA_JURISDICTION_RE = re.compile(
    r"\b(uae|united arab emirates|dubai|saudi|qatar|us|u[\s.]*s|united states|usa|"
    r"uk|united kingdom|canada|eu|european union|singapore|australia|germany|france|"
    r"netherlands|ireland|japan|malaysia|hong kong|which country are you authori[sz]ed|"
    r"countr(?:y|ies) (?:are you|you are) authori[sz]ed)\b",
    re.I,
)

_NON_CANDIDATE_EMAIL_RE = re.compile(
    r"\b(emergency|reference|referee|manager|supervisor|recruiter|hr|referrer|"
    r"secondary|alternate|backup|parent|guardian|company|employer)\b",
    re.I,
)
_NON_CANDIDATE_PHONE_RE = re.compile(
    r"\b(emergency|reference|referee|manager|supervisor|recruiter|hr|referrer|parent|guardian)\b",
    re.I,
)
_NON_CANDIDATE_NAME_RE = re.compile(
    r"\b(company|employer|school|university|college|manager|supervisor|reference|referee|"
    r"emergency|recruiter|hr|referrer|parent|guardian)\b",
    re.I,
)
_NON_CURRENT_CITY_RE = re.compile(
    r"\b(preferred|relocate|relocation|desired|willing|target|office)\b",
    re.I,
)
_NON_RESIDENCE_COUNTRY_RE = re.compile(
    r"\b(citizenship|nationality|birth|passport|authorized|authorised|eligible|eligibility|"
    r"visa|sponsorship|work in|tax|residence)\b",
    re.I,
)


@dataclass(frozen=True)
class FieldResolution:
    action: str  # "fill" | "skip_blank_optional" | "flag_unknown" | "block_legal" | "block_captcha" | "block_login"
    source: str  # "profile" | "kit" | "vault" | "none"
    profile_key: str  # e.g., "email", "first_name", or ""
    value: str | None  # exact string to fill, or None
    vault_id: str | None  # matched vault_id if source == "vault"
    reason: str


def normalize_question(text: str) -> str:
    """Normalize a form question label deterministically for Answer Vault matching."""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text))
    s = html.unescape(s)
    s = _HTML_TAG_RE.sub(" ", s)
    s = _REQ_OPT_PAREN_RE.sub(" ", s)
    s = _REQ_OPT_BRACK_RE.sub(" ", s)
    s = s.replace("*", " ")
    s = s.lower()
    s = _NON_ALNUM_RE.sub(" ", s)
    s = _WS_RE.sub(" ", s).strip()
    return s


def _camel_split(text: str) -> str:
    return re.sub(r"([a-z])([A-Z])", r"\1 \2", text)


def _extract_primary_label(descriptor: dict[str, Any]) -> str:
    for key in ("label_text", "label", "placeholder", "data_automation_id", "name", "element_id", "field_id", "id"):
        val = str(descriptor.get(key) or "").strip()
        if val:
            return val
    return ""


def _build_match_text(descriptor: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in ("label_text", "label", "placeholder", "data_automation_id", "name", "element_id", "field_id", "id"):
        raw = str(descriptor.get(key) or "").strip()
        if raw:
            parts.append(normalize_question(_camel_split(raw)))
            parts.append(normalize_question(raw))
    return " ".join(p for p in parts if p)


def _meaningful_tokens(norm_text: str) -> set[str]:
    return {tok for tok in norm_text.split() if tok not in _STOPWORDS}


def lookup_vault_match(
    descriptor: dict[str, Any] | str,
    vault_entries: list[dict[str, Any]] | None,
) -> dict[str, Any] | None:
    """Strict Answer Vault lookup: exact norm -> alias norm -> >=3 meaningful tokens & Jaccard >= 0.85."""
    if not vault_entries:
        return None
    if isinstance(descriptor, str):
        q_norm = normalize_question(descriptor)
    else:
        q_norm = str(descriptor.get("question_norm") or "").strip() or normalize_question(
            _extract_primary_label(descriptor)
        )
    if not q_norm:
        return None

    # 1. Exact question_norm match
    for entry in vault_entries:
        entry_norm = str(entry.get("question_norm") or "").strip() or normalize_question(
            str(entry.get("question_raw") or "")
        )
        if entry_norm == q_norm:
            return entry

    # 2. Alias question_norm match
    for entry in vault_entries:
        aliases = entry.get("aliases")
        if aliases is None and entry.get("aliases_json"):
            try:
                aliases = json.loads(str(entry["aliases_json"]))
            except Exception:
                aliases = []
        for alias in aliases or []:
            if normalize_question(str(alias)) == q_norm:
                return entry

    # 3. Strict token-set match (>= 3 meaningful tokens and Jaccard >= 0.85)
    q_tokens = _meaningful_tokens(q_norm)
    if len(q_tokens) < 3:
        return None

    q_is_salary = bool({"salary", "ctc", "compensation", "pay"} & q_tokens)
    q_is_exp = bool({"experience", "years", "year"} & q_tokens)

    best_entry: dict[str, Any] | None = None
    best_score = 0.0
    for entry in vault_entries:
        entry_norm = str(entry.get("question_norm") or "").strip() or normalize_question(
            str(entry.get("question_raw") or "")
        )
        e_tokens = _meaningful_tokens(entry_norm)
        if len(e_tokens) < 3:
            continue
        e_is_salary = bool({"salary", "ctc", "compensation", "pay"} & e_tokens)
        e_is_exp = bool({"experience", "years", "year"} & e_tokens)
        if q_is_salary != e_is_salary or (q_is_salary and e_is_exp) or (e_is_salary and q_is_exp):
            continue
        union = q_tokens | e_tokens
        if not union:
            continue
        jaccard = len(q_tokens & e_tokens) / len(union)
        if jaccard >= 0.85 and jaccard > best_score:
            best_score = jaccard
            best_entry = entry

    return best_entry


def _resolve_from_vault(
    descriptor: dict[str, Any],
    vault_entries: list[dict[str, Any]] | None,
    *,
    reason_prefix: str = "Matched Answer Vault",
) -> FieldResolution | None:
    hit = lookup_vault_match(descriptor, vault_entries)
    if hit is not None and str(hit.get("answer_value") or "").strip():
        return FieldResolution(
            action="fill",
            source="vault",
            profile_key="",
            value=str(hit["answer_value"]),
            vault_id=str(hit.get("vault_id") or "") or None,
            reason=f"{reason_prefix}: {hit.get('question_raw', '')}",
        )
    return None


def _match_select_work_auth_option(options: list[Any]) -> str | None:
    """For <select> work_authorization, return an option iff it unambiguously matches India or Authorized."""
    candidates: list[str] = []
    for opt in options:
        if isinstance(opt, dict):
            text = str(opt.get("text") or opt.get("label") or opt.get("value") or "").strip()
        else:
            text = str(opt or "").strip()
        if not text:
            continue
        low = text.lower()
        if any(neg in low for neg in ("not authorized", "unauthorized", "require sponsorship", "need sponsorship")):
            continue
        if _NON_INDIA_JURISDICTION_RE.search(low):
            continue
        if re.search(r"\b(india|authorized)\b", low):
            candidates.append(text)
    if len(candidates) == 1:
        return candidates[0]
    return None


def classify_and_resolve_field(
    descriptor: dict[str, Any],
    profile: dict[str, Any],
    kit: dict[str, Any] | None = None,
    vault_entries: list[dict[str, Any]] | None = None,
) -> FieldResolution:
    """Deterministically classify a form field and resolve a verified value or safety pause action."""
    tag = str(descriptor.get("tag") or "").lower().strip()
    itype = str(descriptor.get("input_type") or descriptor.get("field_type") or "").lower().strip()
    primary_label = _extract_primary_label(descriptor)
    q_norm = str(descriptor.get("question_norm") or "").strip() or normalize_question(primary_label)
    match_text = _build_match_text(descriptor)
    raw_combined = " ".join(
        str(descriptor.get(k) or "")
        for k in ("label_text", "label", "placeholder", "data_automation_id", "name", "element_id", "id")
    )

    # 1. Hard Gate Exclusions (NEVER auto-fill/toggle)
    if _CAPTCHA_RE.search(match_text) or _CAPTCHA_RE.search(raw_combined):
        return FieldResolution(
            action="block_captcha",
            source="none",
            profile_key="",
            value=None,
            vault_id=None,
            reason="CAPTCHA / bot verification field detected",
        )

    if itype == "password" or _AUTH_OTP_RE.search(match_text) or _AUTH_OTP_RE.search(raw_combined):
        return FieldResolution(
            action="block_login",
            source="none",
            profile_key="",
            value=None,
            vault_id=None,
            reason="Authentication / password / OTP field detected",
        )

    if itype in ("checkbox", "radio"):
        if _LEGAL_CHECK_RADIO_RE.search(match_text) or (
            _LEGAL_AUTHORIZE_RE.search(match_text) and not _WORK_AUTH_RE.search(match_text)
        ):
            return FieldResolution(
                action="block_legal",
                source="none",
                profile_key="",
                value=None,
                vault_id=None,
                reason="Legal / consent / EEO checkbox or radio must be reviewed manually",
            )

    if tag == "select" or itype == "select":
        if _LEGAL_SELECT_RE.search(match_text):
            return FieldResolution(
                action="block_legal",
                source="none",
                profile_key="",
                value=None,
                vault_id=None,
                reason="Binding legal / consent dropdown must be selected manually",
            )

    if itype not in ("checkbox", "radio", "select", "file"):
        if _ESIGNATURE_RE.search(match_text) or _ESIGNATURE_RE.search(raw_combined):
            return FieldResolution(
                action="block_legal",
                source="none",
                profile_key="",
                value=None,
                vault_id=None,
                reason="Electronic signature field must be completed manually",
            )

    def _profile_fill(key: str, label: str) -> FieldResolution | None:
        val = str(profile.get(key) or "").strip()
        if val:
            return FieldResolution(
                action="fill",
                source="profile",
                profile_key=key,
                value=val,
                vault_id=None,
                reason=f"Verified profile field: {label}",
            )
        return None

    # 2. Optional Blank Profile Defaults & EEO Fields (check before generic patterns where needed)
    if re.search(r"\blinkedin\b", match_text):
        hit = _profile_fill("linkedin_url", "linkedin_url")
        if hit:
            return hit
        vhit = _resolve_from_vault(descriptor, vault_entries)
        if vhit:
            return vhit
        return FieldResolution(
            action="flag_unknown",
            source="none",
            profile_key="linkedin_url",
            value=None,
            vault_id=None,
            reason="Optional profile field linkedin_url is blank",
        )

    if re.search(r"\b(current ctc|current salary|current compensation)\b", match_text):
        vhit = _resolve_from_vault(descriptor, vault_entries)
        if vhit:
            return vhit
        return FieldResolution(
            action="flag_unknown",
            source="none",
            profile_key="current_ctc",
            value=None,
            vault_id=None,
            reason="Optional field current_ctc requires Answer Vault or user input",
        )

    if re.search(r"\b(expected ctc|expected salary|desired salary|compensation expectation)\b", match_text):
        vhit = _resolve_from_vault(descriptor, vault_entries)
        if vhit:
            return vhit
        return FieldResolution(
            action="flag_unknown",
            source="none",
            profile_key="expected_ctc",
            value=None,
            vault_id=None,
            reason="Optional field expected_ctc requires Answer Vault or user input",
        )

    if re.search(r"\b(graduation month|month of graduation)\b", match_text):
        vhit = _resolve_from_vault(descriptor, vault_entries)
        if vhit:
            return vhit
        return FieldResolution(
            action="flag_unknown",
            source="none",
            profile_key="graduation_month",
            value=None,
            vault_id=None,
            reason="Optional field graduation_month requires Answer Vault or user input",
        )

    if re.search(r"\b(visa sponsorship|require sponsorship|need sponsorship)\b", match_text):
        vhit = _resolve_from_vault(descriptor, vault_entries)
        if vhit:
            return vhit
        return FieldResolution(
            action="flag_unknown",
            source="none",
            profile_key="sponsorship_preference",
            value=None,
            vault_id=None,
            reason="Optional field sponsorship_preference requires Answer Vault or user input",
        )

    if re.search(r"\b(eeo|equal employment|race|ethnicity|gender|veteran\w*|disabilit\w*)\b", match_text):
        vhit = _resolve_from_vault(descriptor, vault_entries)
        if vhit:
            return vhit
        return FieldResolution(
            action="flag_unknown",
            source="none",
            profile_key="eeo_preference",
            value=None,
            vault_id=None,
            reason="Optional EEO field requires Answer Vault or user input",
        )

    # 3. Verified Profile Field Match
    if re.search(r"\b(first[\s_-]*name|given[\s_-]*name|fname)\b", match_text) and not _NON_CANDIDATE_NAME_RE.search(
        match_text
    ):
        hit = _profile_fill("first_name", "first_name")
        if hit:
            return hit

    if re.search(r"\b(last[\s_-]*name|family[\s_-]*name|surname|lname)\b", match_text) and not _NON_CANDIDATE_NAME_RE.search(
        match_text
    ):
        hit = _profile_fill("last_name", "last_name")
        if hit:
            return hit

    if (re.search(r"\b(full[\s_-]*name|legal[\s_-]*name|your name)\b", match_text) or q_norm == "name") and not _NON_CANDIDATE_NAME_RE.search(
        match_text
    ):
        hit = _profile_fill("full_name", "full_name")
        if hit:
            return hit

    if re.search(r"\b(e[\s_-]*mail)\b", match_text) and not _NON_CANDIDATE_EMAIL_RE.search(match_text):
        hit = _profile_fill("email", "email")
        if hit:
            return hit

    if re.search(r"\b(phone|mobile|telephone|contact number|whatsapp)\b", match_text) and not _NON_CANDIDATE_PHONE_RE.search(
        match_text
    ):
        hit = _profile_fill("phone", "phone")
        if hit:
            return hit

    if re.search(r"\b(current city|city)\b", match_text) and not _NON_CURRENT_CITY_RE.search(match_text):
        hit = _profile_fill("city", "city")
        if hit:
            return hit

    if re.search(r"\b(state|province|region)\b", match_text) and not _NON_CURRENT_CITY_RE.search(match_text):
        hit = _profile_fill("state", "state")
        if hit:
            return hit

    if re.search(r"\b(country)\b", match_text) and not _NON_RESIDENCE_COUNTRY_RE.search(match_text):
        hit = _profile_fill("country", "country")
        if hit:
            return hit

    if re.search(r"\b(current location|location|address)\b", match_text) and not re.search(
        r"\b(relocate|relocation|preferred|desired|willing|target|office|website|url|github|portfolio|linkedin)\b",
        match_text,
    ):
        hit = _profile_fill("location", "location")
        if hit:
            return hit

    if re.search(r"\b(university|school|college|institution)\b", match_text):
        hit = _profile_fill("university", "university")
        if hit:
            return hit

    if re.search(r"\b(degree|qualification|major|field of study)\b", match_text):
        hit = _profile_fill("degree", "degree")
        if hit:
            return hit

    if re.search(r"\b(grad(?:uation)?[\s_-]*year|passing year|year of graduation)\b", match_text):
        hit = _profile_fill("graduation_year", "graduation_year")
        if hit:
            return hit

    if re.search(r"\b(cgpa|gpa|grade point)\b", match_text):
        hit = _profile_fill("cgpa", "cgpa")
        if hit:
            return hit

    if re.search(r"\b(github|git repo)\b", match_text):
        hit = _profile_fill("github_url", "github_url")
        if hit:
            return hit

    if re.search(r"\b(portfolio|personal site|website|personal url)\b", match_text):
        hit = _profile_fill("portfolio_url", "portfolio_url")
        if hit:
            return hit

    if _WORK_AUTH_RE.search(match_text):
        if _NON_INDIA_JURISDICTION_RE.search(match_text) or _NON_INDIA_JURISDICTION_RE.search(raw_combined):
            vhit = _resolve_from_vault(descriptor, vault_entries)
            if vhit:
                return vhit
            return FieldResolution(
                action="flag_unknown",
                source="none",
                profile_key="",
                value=None,
                vault_id=None,
                reason="Non-India work authorization question cannot use India profile default",
            )
        auth_val = str(profile.get("work_authorization") or "").strip()
        if auth_val:
            if tag == "select" or itype == "select":
                matched_opt = _match_select_work_auth_option(list(descriptor.get("options") or []))
                if matched_opt:
                    return FieldResolution(
                        action="fill",
                        source="profile",
                        profile_key="work_authorization",
                        value=matched_opt,
                        vault_id=None,
                        reason="Verified profile field: work_authorization (unambiguous select option)",
                    )
                vhit = _resolve_from_vault(descriptor, vault_entries)
                if vhit:
                    return vhit
                return FieldResolution(
                    action="flag_unknown",
                    source="none",
                    profile_key="work_authorization",
                    value=None,
                    vault_id=None,
                    reason="No unambiguous India/Authorized select option for work_authorization",
                )
            return FieldResolution(
                action="fill",
                source="profile",
                profile_key="work_authorization",
                value=auth_val,
                vault_id=None,
                reason="Verified profile field: work_authorization",
            )

    if re.search(r"\b(notice[\s_-]*period|availability|earliest start|when can you start)\b", match_text):
        hit = _profile_fill("notice_period", "notice_period")
        if hit:
            return hit

    if re.search(r"\b(years? of experience|total experience|work experience)\b", match_text):
        hit = _profile_fill("years_experience", "years_experience")
        if hit:
            return hit

    # 4. Tailored Kit Textareas
    if tag == "textarea" or itype == "textarea":
        if kit:
            cover_note = str(kit.get("cover_note") or "").strip()
            if cover_note and re.search(
                r"\b(cover letter|additional information|note to hiring|introduce yourself)\b",
                match_text,
            ):
                return FieldResolution(
                    action="fill",
                    source="kit",
                    profile_key="",
                    value=cover_note,
                    vault_id=None,
                    reason="Tailored Apply Kit cover_note",
                )
            why_company = str(kit.get("why_company") or "").strip()
            if why_company and re.search(
                r"\b(why\b.*\b(company|join|role|interested|work here)|motivation)\b",
                match_text,
            ):
                return FieldResolution(
                    action="fill",
                    source="kit",
                    profile_key="",
                    value=why_company,
                    vault_id=None,
                    reason="Tailored Apply Kit why_company",
                )

    # 5. Answer Vault Lookup
    vhit = _resolve_from_vault(descriptor, vault_entries)
    if vhit:
        return vhit

    # 6. Fallback
    return FieldResolution(
        action="flag_unknown",
        source="none",
        profile_key="",
        value=None,
        vault_id=None,
        reason="Unknown or custom field requires human review",
    )


def is_emailed_company_blocked(
    company_key: str = "",
    company_name: str = "",
    to_email: str = "",
) -> tuple[bool, str]:
    """Block resend drafts/emails to the 6 already-emailed companies per JobPilot safety policy."""
    key_clean = re.sub(r"[^a-z0-9]+", "", (company_key or "").lower())
    if key_clean in ALREADY_EMAILED_COMPANY_KEYS or key_clean in {"course5i", "themathcompany", "clearcleartax"}:
        label = company_name or company_key or key_clean
        return (
            True,
            f"Safety policy block: {label} was already emailed — duplicate Gmail drafts/resends are disabled.",
        )

    name_lower = (company_name or "").lower()
    name_compact = re.sub(r"[^a-z0-9]+", "", name_lower)
    for token in ALREADY_EMAILED_NAME_TOKENS:
        tok_compact = token.replace(" ", "")
        if token in name_lower or (tok_compact and tok_compact in name_compact):
            return (
                True,
                f"Safety policy block: {company_name} matches already-emailed company '{token}' — duplicate Gmail drafts/resends are disabled.",
            )

    parsed_addr = parseaddr(to_email or "")[1].strip().lower()
    email_clean = parsed_addr or (to_email or "").strip().strip("<>").lower()
    if "@" in email_clean:
        domain = email_clean.rsplit("@", 1)[-1]
        if domain in ALREADY_EMAILED_DOMAINS or any(domain.endswith("." + d) for d in ALREADY_EMAILED_DOMAINS):
            return (
                True,
                f"Safety policy block: recipient domain '{domain}' belongs to an already-emailed company — duplicate Gmail drafts/resends are disabled.",
            )

    return (False, "")
