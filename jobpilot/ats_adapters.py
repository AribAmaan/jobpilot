"""Playwright ATS detection, gate checking, safe field extraction, resume upload, and DOM read-back verification."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Frame, Locator, Page

from jobpilot.fact_guard import classify_and_resolve_field, normalize_question
from jobpilot.store import JobStore

LOCATOR_TIMEOUT_MS = 5_000

_ENTRY_BUTTON_ALLOW_RE = re.compile(
    r"\b(apply for this job|apply now|apply for role|apply for this position|i'?m interested|start application|application form)\b",
    re.I,
)
_ENTRY_BUTTON_TAB_RE = re.compile(r"^application$", re.I)
_ENTRY_BUTTON_DENY_RE = re.compile(
    r"\b(submit|send|confirm|agree|consent|captcha|finish|complete)\b",
    re.I,
)
_SUBMIT_TEXT_RE = re.compile(
    r"^\s*(submit application|send application|submit|apply\s*&\s*submit)\s*$",
    re.I,
)
_CAPTCHA_TEXT_RE = re.compile(
    r"(verify you are human|complete the security check|i am not a robot|protected by recaptcha|hcaptcha|turnstile)",
    re.I,
)
_OTP_LOGIN_HINT_RE = re.compile(
    r"\b(password|passcode|otp|one[\s_-]*time|verification code|2fa|mfa)\b",
    re.I,
)
_SELECT_PLACEHOLDER_RE = re.compile(
    r"^\s*(select\.{0,3}|choose\.{0,3}|please select|--+\s*select.*--*|--+)\s*$",
    re.I,
)


@dataclass(frozen=True)
class GateStatus:
    captcha_detected: bool = False
    captcha_detail: str = ""
    login_detected: bool = False
    login_detail: str = ""
    submit_buttons_found: int = 0


def detect_ats(url: str, page_html_or_dom: str = "") -> str:
    """Detect ATS identifier from URL and/or page HTML/DOM markers."""
    u = (url or "").strip()
    u_low = u.lower()
    html_low = (page_html_or_dom or "").lower()
    parsed = urlparse(u)
    host = (parsed.hostname or "").lower()
    query = parse_qs(parsed.query)

    if "ashbyhq.com" in host or "ashby-application" in html_low or "_systemfield_" in html_low:
        return "ashby"

    if (
        "greenhouse.io" in host
        or "gh_jid" in query
        or "gh_jid=" in u_low
        or "greenhouse.io" in html_low
        or "grnhse_iframe" in html_low
        or 'id="application_form"' in html_low
        or "job_application[" in html_low
    ):
        return "greenhouse"

    if (
        "lever.co" in host
        or ("application-form" in html_low and ("cards[" in html_low or "urls[" in html_low or "lever" in html_low))
    ):
        return "lever"

    if (
        "smartrecruiters.com" in host
        or "oc-apply" in html_low
        or "spl-input" in html_low
        or 'data-test="apply' in html_low
    ):
        return "smartrecruiters"

    if "myworkdayjobs.com" in host or "workday" in host or "data-automation-id=" in html_low:
        return "workday"

    return "generic"


async def resolve_application_scope(page: Page) -> Page | Frame:
    """Return embedded Greenhouse Frame if present and loaded, otherwise page.main_frame."""
    for frame in page.frames:
        if frame == page.main_frame:
            continue
        furl = (frame.url or "").lower()
        fname = (frame.name or "").lower()
        is_gh_frame = "greenhouse.io" in furl or "gh_jid=" in furl or "grnhse" in fname or "greenhouse" in fname
        if not is_gh_frame:
            try:
                el = await frame.frame_element()
                attrs = await el.evaluate(
                    """node => ({
                        id: (node.id || '').toLowerCase(),
                        title: (node.getAttribute('title') || '').toLowerCase(),
                        src: (node.getAttribute('src') || '').toLowerCase(),
                        gh: (node.getAttribute('data-gh-url') || '').toLowerCase()
                    })"""
                )
                is_gh_frame = (
                    "greenhouse.io" in attrs["src"]
                    or "gh_jid=" in attrs["src"]
                    or "greenhouse.io" in attrs["gh"]
                    or "grnhse" in attrs["id"]
                    or "greenhouse" in attrs["title"]
                )
            except PlaywrightError:
                is_gh_frame = False

        if is_gh_frame:
            try:
                await frame.wait_for_load_state("domcontentloaded", timeout=LOCATOR_TIMEOUT_MS)
            except PlaywrightError:
                pass
            return frame

    return page.main_frame


async def detect_gates(scope: Page | Frame) -> GateStatus:
    """Detect CAPTCHA, Login/OTP walls, and audit-count submit buttons WITHOUT clicking anything."""
    try:
        info = await scope.evaluate(
            """() => {
                const isVisible = (el) => {
                    if (!el) return false;
                    const style = window.getComputedStyle(el);
                    if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') === 0) {
                        return false;
                    }
                    const rect = el.getBoundingClientRect();
                    return rect.width > 0 || rect.height > 0;
                };

                // 1. CAPTCHA detection
                const captchaSelectors = [
                    '.g-recaptcha',
                    '.h-captcha',
                    '.cf-turnstile',
                    '[data-sitekey]',
                    'iframe[title*="reCAPTCHA" i]',
                    'iframe[title*="hCaptcha" i]',
                    'iframe[src*="recaptcha" i]',
                    'iframe[src*="hcaptcha" i]',
                    'iframe[src*="turnstile" i]',
                    '[id*="captcha" i]:not(script):not(style)'
                ];
                let captchaDetail = '';
                for (const sel of captchaSelectors) {
                    const els = Array.from(document.querySelectorAll(sel));
                    for (const el of els) {
                        if (el.tagName === 'IFRAME' || isVisible(el) || sel === '.g-recaptcha' || sel === '.h-captcha' || sel === '.cf-turnstile') {
                            captchaDetail = sel;
                            break;
                        }
                    }
                    if (captchaDetail) break;
                }
                if (!captchaDetail) {
                    const bodyText = (document.body ? document.body.innerText : '') || '';
                    const m = bodyText.match(/(verify you are human|complete the security check|i am not a robot)/i);
                    if (m) captchaDetail = m[0];
                }

                // 2. Login / Password / OTP detection
                let loginDetail = '';
                const pwInputs = Array.from(document.querySelectorAll('input[type="password"]')).filter(isVisible);
                if (pwInputs.length > 0) {
                    loginDetail = 'password input';
                } else {
                    const inputs = Array.from(document.querySelectorAll('input')).filter(isVisible);
                    for (const inp of inputs) {
                        const id = inp.id || '';
                        const lbl = id ? document.querySelector(`label[for="${CSS.escape(id)}"]`) : null;
                        const text = [
                            inp.name || '',
                            id,
                            inp.placeholder || '',
                            inp.getAttribute('aria-label') || '',
                            lbl ? lbl.innerText : ''
                        ].join(' ');
                        if (/\\b(otp|one[\\s_-]*time|verification code|passcode|2fa|mfa)\\b/i.test(text)) {
                            loginDetail = 'OTP / verification input';
                            break;
                        }
                    }
                }

                // 3. Submit buttons audit count (never clicked)
                const submitCandidates = new Set();
                for (const el of document.querySelectorAll('button[type="submit"], input[type="submit"]')) {
                    submitCandidates.add(el);
                }
                for (const el of document.querySelectorAll('button, [role="button"]')) {
                    const txt = (el.innerText || el.textContent || el.value || '').trim();
                    if (/\\b(submit application|send application|submit)\\b/i.test(txt)) {
                        submitCandidates.add(el);
                    }
                }

                return {
                    captcha_detected: Boolean(captchaDetail),
                    captcha_detail: captchaDetail,
                    login_detected: Boolean(loginDetail),
                    login_detail: loginDetail,
                    submit_buttons_found: submitCandidates.size,
                };
            }"""
        )
    except PlaywrightError:
        return GateStatus()

    return GateStatus(
        captcha_detected=bool(info.get("captcha_detected")),
        captcha_detail=str(info.get("captcha_detail") or ""),
        login_detected=bool(info.get("login_detected")),
        login_detail=str(info.get("login_detail") or ""),
        submit_buttons_found=int(info.get("submit_buttons_found") or 0),
    )


async def _count_visible_editable_inputs(scope: Page | Frame) -> int:
    try:
        count = await scope.evaluate(
            """() => {
                const isVisible = (el) => {
                    if (!el) return false;
                    const style = window.getComputedStyle(el);
                    if (style.display === 'none' || style.visibility === 'hidden') return false;
                    const rect = el.getBoundingClientRect();
                    return rect.width > 0 && rect.height > 0;
                };
                const els = document.querySelectorAll(
                    'input:not([type="hidden"]):not([type="submit"]):not([type="button"]):not([type="reset"]):not([type="image"]), ' +
                    'textarea, select, [role="combobox"], [aria-haspopup="listbox"]'
                );
                let n = 0;
                for (const el of els) {
                    if (el.disabled || el.readOnly) continue;
                    if (isVisible(el)) n += 1;
                }
                return n;
            }"""
        )
        return int(count or 0)
    except PlaywrightError:
        return 0


async def try_safe_entry_navigation(page: Page, scope: Page | Frame) -> tuple[Page, Page | Frame, bool]:
    """Allow at most 1 bounded click on a safe non-submit entry trigger when 0 inputs are visible."""
    triggers = scope.locator('a, button, [role="button"], [role="tab"]')
    try:
        total = await triggers.count()
    except PlaywrightError:
        return page, scope, False

    for idx in range(min(total, 60)):
        cand = triggers.nth(idx)
        try:
            if not await cand.is_visible():
                continue
            meta = await cand.evaluate(
                """el => ({
                    tag: el.tagName.toLowerCase(),
                    domType: (el.type || '').toLowerCase(),
                    attrType: (el.getAttribute('type') || '').toLowerCase(),
                    role: (el.getAttribute('role') || '').toLowerCase(),
                    inForm: Boolean(el.closest('form'))
                })"""
            )
            if (
                meta.get("domType") == "submit"
                or meta.get("attrType") == "submit"
                or (meta.get("tag") == "button" and meta.get("inForm") and meta.get("attrType") != "button")
            ):
                continue
            text = " ".join(((await cand.inner_text(timeout=1_000)) or "").split())
            if not text:
                text = " ".join(((await cand.get_attribute("aria-label") or "")).split())
            if not text:
                continue
            if _ENTRY_BUTTON_DENY_RE.search(text) or _SUBMIT_TEXT_RE.match(text):
                continue
            is_allowed_tab = meta.get("role") == "tab" and bool(_ENTRY_BUTTON_TAB_RE.match(text))
            if not (_ENTRY_BUTTON_ALLOW_RE.search(text) or is_allowed_tab):
                continue

            pages_before = [p for p in page.context.pages if not p.is_closed()]
            await cand.click(timeout=LOCATOR_TIMEOUT_MS)
            try:
                await page.wait_for_timeout(200)
            except PlaywrightError:
                pass
            pages_after = [p for p in page.context.pages if not p.is_closed()]
            active_page = page
            if len(pages_after) > len(pages_before):
                active_page = pages_after[-1]
            try:
                await active_page.wait_for_load_state("domcontentloaded", timeout=LOCATOR_TIMEOUT_MS)
            except PlaywrightError:
                pass
            new_scope = await resolve_application_scope(active_page)
            return active_page, new_scope, True
        except PlaywrightError:
            continue

    return page, scope, False


async def extract_fields(scope: Page | Frame) -> list[dict[str, Any]]:
    """Extract editable inputs, textareas, selects, ARIA comboboxes, and file inputs with multi-source labels."""
    raw_fields = await scope.evaluate(
        """() => {
            const isVisible = (el) => {
                if (!el) return false;
                let cur = el;
                while (cur && cur.nodeType === 1) {
                    const style = window.getComputedStyle(cur);
                    if (style.display === 'none' || style.visibility === 'hidden') return false;
                    cur = cur.parentElement;
                }
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };

            const cssPath = (el) => {
                if (el.id) {
                    const escaped = CSS.escape(el.id);
                    if (document.querySelectorAll('#' + escaped).length === 1) {
                        return '#' + escaped;
                    }
                }
                const parts = [];
                let cur = el;
                while (cur && cur.nodeType === 1 && cur !== document.documentElement) {
                    const tag = cur.tagName.toLowerCase();
                    let idx = 1;
                    let sib = cur.previousElementSibling;
                    while (sib) {
                        if (sib.tagName === cur.tagName) idx += 1;
                        sib = sib.previousElementSibling;
                    }
                    parts.unshift(`${tag}:nth-of-type(${idx})`);
                    cur = cur.parentElement;
                }
                return parts.join(' > ');
            };

            const cleanText = (s) => (s || '').replace(/\\s+/g, ' ').trim();

            const atsFriendlyAlias = (rawName, dataAutoId) => {
                const key = (rawName || dataAutoId || '').trim();
                const map = {
                    '_systemfield_name': 'Full Name',
                    '_systemfield_email': 'Email',
                    '_systemfield_phone': 'Phone',
                    'web.github': 'GitHub',
                    'web.linkedin': 'LinkedIn',
                    'web.website': 'Website',
                    'urls[GitHub]': 'GitHub URL',
                    'urls[LinkedIn]': 'LinkedIn URL',
                    'urls[Portfolio]': 'Portfolio URL',
                    'legalNameSection_firstName': 'First Name',
                    'legalNameSection_lastName': 'Last Name',
                    'phone-number': 'Phone Number',
                    'addressSection_city': 'City',
                };
                return map[key] || '';
            };

            const extractLabel = (el) => {
                // 1. <label for="...">
                if (el.id) {
                    const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
                    if (lbl) {
                        const t = cleanText(lbl.innerText || lbl.textContent);
                        if (t) return t;
                    }
                }
                // 2. Enclosing <label>
                const parentLabel = el.closest('label');
                if (parentLabel) {
                    const clone = parentLabel.cloneNode(true);
                    clone.querySelectorAll('input, textarea, select').forEach(n => n.remove());
                    const t = cleanText(clone.innerText || clone.textContent);
                    if (t) return t;
                }
                // 3. aria-labelledby
                const labelledBy = el.getAttribute('aria-labelledby');
                if (labelledBy) {
                    const parts = labelledBy.split(/\\s+/)
                        .map(id => document.getElementById(id))
                        .filter(Boolean)
                        .map(n => cleanText(n.innerText || n.textContent))
                        .filter(Boolean);
                    if (parts.length) return parts.join(' ');
                }
                // 4. aria-label
                const ariaLabel = cleanText(el.getAttribute('aria-label'));
                if (ariaLabel) return ariaLabel;

                // 5. Closest question container heading / label
                const container = el.closest(
                    '.ashby-application-form-question-container, .application-question, .field, .spl-input-group, [data-automation-id]'
                );
                if (container) {
                    const heading = container.querySelector('label, legend, h1, h2, h3, h4, .label, [class*="label"]');
                    if (heading && !heading.contains(el)) {
                        const t = cleanText(heading.innerText || heading.textContent);
                        if (t) return t;
                    }
                }
                // 6. placeholder
                const ph = cleanText(el.getAttribute('placeholder'));
                if (ph) return ph;

                // 7. ATS-specific alias before raw data-automation-id / name / id
                const alias = atsFriendlyAlias(el.getAttribute('name') || '', el.getAttribute('data-automation-id') || '');
                if (alias) return alias;

                return cleanText(el.getAttribute('data-automation-id') || el.getAttribute('name') || el.id || '');
            };

            const selector = 'input, textarea, select, [role="combobox"], [aria-haspopup="listbox"]';
            const nodes = Array.from(document.querySelectorAll(selector));
            const seen = new Set();
            const out = [];

            for (const el of nodes) {
                if (seen.has(el)) continue;
                seen.add(el);

                const tag = el.tagName.toLowerCase();
                const rawType = (el.getAttribute('type') || '').toLowerCase();
                const role = (el.getAttribute('role') || '').toLowerCase();
                const hasPopup = (el.getAttribute('aria-haspopup') || '').toLowerCase();

                if (tag === 'input' && ['hidden', 'submit', 'button', 'reset', 'image'].includes(rawType)) {
                    continue;
                }
                if (el.disabled || el.readOnly) {
                    continue;
                }
                const isFile = tag === 'input' && rawType === 'file';
                if (!isFile && !isVisible(el)) {
                    continue;
                }

                const isCombobox = role === 'combobox' || hasPopup === 'listbox';
                const inputType = isCombobox
                    ? 'combobox'
                    : (tag === 'select' ? 'select' : (tag === 'textarea' ? 'textarea' : (rawType || 'text')));

                const name = el.getAttribute('name') || '';
                const dataAutoId = el.getAttribute('data-automation-id') || '';
                let labelText = extractLabel(el);
                if (!labelText) {
                    labelText = atsFriendlyAlias(name, dataAutoId);
                }

                const options = [];
                if (tag === 'select') {
                    for (const opt of Array.from(el.options || [])) {
                        options.push({
                            value: opt.value || '',
                            text: cleanText(opt.text || opt.label || ''),
                        });
                    }
                }

                let currentValue = '';
                if (tag === 'select') {
                    const selOpt = el.options && el.selectedIndex >= 0 ? el.options[el.selectedIndex] : null;
                    currentValue = el.value || (selOpt ? cleanText(selOpt.text) : '');
                } else if (tag === 'input' && (rawType === 'checkbox' || rawType === 'radio')) {
                    currentValue = el.checked ? (el.value || 'true') : '';
                } else if (tag === 'input' || tag === 'textarea') {
                    currentValue = el.value || '';
                } else {
                    currentValue = cleanText(el.innerText || el.textContent);
                }

                out.push({
                    selector: cssPath(el),
                    field_id: el.id || name || dataAutoId || `field_${out.length}`,
                    element_id: el.id || '',
                    name: name,
                    data_automation_id: dataAutoId,
                    placeholder: el.getAttribute('placeholder') || '',
                    tag: tag,
                    input_type: inputType,
                    field_type: inputType,
                    required: Boolean(el.required || el.getAttribute('aria-required') === 'true'),
                    label_text: labelText,
                    label: labelText,
                    options: options,
                    current_value: currentValue,
                    checked: Boolean(el.checked),
                });
            }
            return out;
        }"""
    )
    fields: list[dict[str, Any]] = []
    for item in raw_fields or []:
        item["question_norm"] = normalize_question(str(item.get("label_text") or item.get("name") or ""))
        fields.append(item)
    return fields


def match_select_option(options: list[dict[str, str]], expected: str) -> dict[str, str] | None:
    """Strict <select> matcher: (1) exact normalized value/text, (2) unambiguous single whole-word match."""
    exp_raw = str(expected or "").strip()
    if not exp_raw:
        return None
    exp_norm = normalize_question(exp_raw)
    exp_lower = exp_raw.lower()

    valid_opts: list[dict[str, str]] = []
    for opt in options or []:
        val = str(opt.get("value") or "")
        txt = str(opt.get("text") or "")
        if not val.strip() and (_SELECT_PLACEHOLDER_RE.match(txt) or not txt.strip()):
            continue
        if _SELECT_PLACEHOLDER_RE.match(txt):
            continue
        valid_opts.append({"value": val, "text": txt})

    if not valid_opts:
        return None

    # Pass 1: exact normalized value or text match
    exact_hits: list[dict[str, str]] = []
    for opt in valid_opts:
        val_norm = normalize_question(opt["value"])
        txt_norm = normalize_question(opt["text"])
        if (
            opt["value"].strip().lower() == exp_lower
            or opt["text"].strip().lower() == exp_lower
            or (exp_norm and (val_norm == exp_norm or txt_norm == exp_norm))
        ):
            exact_hits.append(opt)
    if len(exact_hits) == 1:
        return exact_hits[0]
    if len(exact_hits) > 1:
        return None

    # Pass 2: unambiguous single whole-word/exact-token match (never loose substring)
    if not exp_norm:
        return None
    pattern = re.compile(rf"(?<!\w){re.escape(exp_norm)}(?!\w)", re.I)
    word_hits: list[dict[str, str]] = []
    for opt in valid_opts:
        txt_norm = normalize_question(opt["text"])
        val_norm = normalize_question(opt["value"])
        if pattern.search(txt_norm) or pattern.search(val_norm):
            word_hits.append(opt)
    if len(word_hits) == 1:
        return word_hits[0]
    return None


async def upload_resume(
    scope: Page | Frame,
    resume_path: str | Path,
    fields: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Locate <input type="file">, upload PDF if valid, and verify via DOM read-back."""
    file_locator = scope.locator('input[type="file"]')
    try:
        total = await file_locator.count()
    except PlaywrightError as exc:
        return {
            "file_input_found": False,
            "attempted": False,
            "verified": False,
            "filename": "",
            "error": str(exc),
        }

    if total == 0:
        return {
            "file_input_found": False,
            "attempted": False,
            "verified": False,
            "filename": "",
            "error": "",
        }

    raw_path = str(resume_path or "").strip()
    pdf_path = Path(raw_path) if raw_path else None
    if pdf_path is None or not pdf_path.exists() or not pdf_path.is_file() or pdf_path.suffix.lower() != ".pdf":
        return {
            "file_input_found": True,
            "attempted": False,
            "verified": False,
            "filename": "",
            "error": "Resume PDF missing or invalid",
        }

    # Prefer resume/cv input if multiple <input type="file"> exist; avoid overwriting cover letter input
    chosen_locator: Locator | None = None
    if fields:
        def _norm_file_hint(f: dict[str, Any]) -> str:
            hay = " ".join(
                str(f.get(k) or "")
                for k in ("label_text", "name", "element_id", "field_id", "data_automation_id")
            )
            return re.sub(r"[_-]+", " ", hay)

        file_fields = [f for f in fields if f.get("input_type") == "file"]
        resume_candidates = [
            f
            for f in file_fields
            if re.search(r"\b(resume|cv)\b", _norm_file_hint(f), re.I)
            and not re.search(r"\b(cover|cover letter)\b", _norm_file_hint(f), re.I)
        ]
        if resume_candidates:
            chosen_locator = scope.locator(resume_candidates[0]["selector"]).first
        elif len(file_fields) == 1:
            chosen_locator = scope.locator(file_fields[0]["selector"]).first
        else:
            non_cover = [
                f
                for f in file_fields
                if not re.search(r"\b(cover|cover letter)\b", _norm_file_hint(f), re.I)
            ]
            if non_cover:
                chosen_locator = scope.locator(non_cover[0]["selector"]).first

    if chosen_locator is None:
        chosen_locator = file_locator.first

    try:
        await chosen_locator.set_input_files(str(pdf_path), timeout=LOCATOR_TIMEOUT_MS)
        actual_name = await chosen_locator.evaluate(
            "el => el.files && el.files.length > 0 ? el.files[0].name : ''"
        )
    except PlaywrightError as exc:
        return {
            "file_input_found": True,
            "attempted": True,
            "verified": False,
            "filename": "",
            "error": str(exc),
        }

    verified = actual_name == pdf_path.name
    return {
        "file_input_found": True,
        "attempted": True,
        "verified": verified,
        "filename": str(actual_name or ""),
        "error": "" if verified else f"Read-back filename mismatch: expected '{pdf_path.name}', got '{actual_name}'",
    }


def _unknown_entry(field: dict[str, Any], *, reason: str = "") -> dict[str, Any]:
    return {
        "field_id": str(field.get("field_id") or ""),
        "label": str(field.get("label_text") or field.get("name") or field.get("field_id") or ""),
        "question_norm": str(field.get("question_norm") or ""),
        "field_type": str(field.get("field_type") or field.get("input_type") or "text"),
        "required": bool(field.get("required")),
        "options": list(field.get("options") or []),
        "reason": reason,
    }


async def fill_application_page(
    page: Page,
    *,
    profile: dict[str, Any],
    kit: dict[str, Any] | None,
    store: JobStore,
    resume_path: str | Path,
) -> tuple[Page, dict[str, Any]]:
    """Run gate checks, safe entry click, resume upload, verified field filling, and return FillReport."""
    active_page = page
    scope = await resolve_application_scope(active_page)
    gate = await detect_gates(scope)

    # Bounded safe entry click ONLY if 0 visible editable inputs and no CAPTCHA/login gate
    if not gate.captcha_detected and not gate.login_detected:
        visible_inputs = await _count_visible_editable_inputs(scope)
        if visible_inputs == 0:
            active_page, scope, clicked = await try_safe_entry_navigation(active_page, scope)
            if clicked:
                gate = await detect_gates(scope)

    try:
        page_html = await scope.content()
    except PlaywrightError:
        page_html = ""
    detected_ats = detect_ats(active_page.url, page_html)
    if detected_ats == "generic" and scope != active_page.main_frame:
        try:
            main_html = await active_page.content()
            detected_ats = detect_ats(active_page.url, main_html)
        except PlaywrightError:
            pass

    target_url = active_page.url

    if gate.captcha_detected or gate.login_detected:
        detail = gate.captcha_detail if gate.captcha_detected else gate.login_detail
        report = {
            "ats": detected_ats,
            "target_url": target_url,
            "gate": {
                "captcha": gate.captcha_detected,
                "login": gate.login_detected,
                "detail": detail,
            },
            "submit_button_detected": gate.submit_buttons_found > 0,
            "submit_clicked": False,
            "resume_upload": {
                "file_input_found": False,
                "attempted": False,
                "verified": False,
                "filename": "",
                "error": "",
            },
            "filled_fields": [],
            "mismatch_fields": [],
            "unknown_fields": [],
            "legal_blocked_fields": [],
            "counts": {"verified": 0, "mismatch": 0, "unknown": 0, "legal_blocked": 0},
        }
        return active_page, report

    fields = await extract_fields(scope)
    resume_res = await upload_resume(scope, resume_path, fields=fields)
    vault_entries = store.list_answer_vault()

    filled_fields: list[dict[str, Any]] = []
    mismatch_fields: list[dict[str, Any]] = []
    unknown_fields: list[dict[str, Any]] = []
    legal_blocked_fields: list[dict[str, Any]] = []

    for field in fields:
        itype = str(field.get("input_type") or "").lower()
        tag = str(field.get("tag") or "").lower()
        label = str(field.get("label_text") or field.get("name") or field.get("field_id") or "")

        if itype == "file":
            continue

        if itype == "combobox" or field.get("field_type") == "combobox":
            unknown_fields.append(_unknown_entry(field, reason="Custom ARIA combobox requires manual selection"))
            continue

        resolution = classify_and_resolve_field(field, profile, kit=kit, vault_entries=vault_entries)

        if resolution.action == "block_captcha":
            gate = GateStatus(
                captcha_detected=True,
                captcha_detail=resolution.reason,
                login_detected=gate.login_detected,
                login_detail=gate.login_detail,
                submit_buttons_found=gate.submit_buttons_found,
            )
            continue

        if resolution.action == "block_login":
            gate = GateStatus(
                captcha_detected=gate.captcha_detected,
                captcha_detail=gate.captcha_detail,
                login_detected=True,
                login_detail=resolution.reason,
                submit_buttons_found=gate.submit_buttons_found,
            )
            continue

        if resolution.action == "block_legal":
            legal_blocked_fields.append(
                {
                    "field_id": str(field.get("field_id") or ""),
                    "label": label,
                    "field_type": itype,
                    "toggled": False,
                }
            )
            continue

        if resolution.action == "skip_blank_optional":
            continue

        if resolution.action == "flag_unknown" or resolution.action != "fill" or resolution.value is None:
            unknown_fields.append(_unknown_entry(field, reason=resolution.reason))
            continue

        expected = str(resolution.value)
        locator = scope.locator(field["selector"]).first

        if tag == "select" or itype == "select":
            options = list(field.get("options") or [])
            current_val = str(field.get("current_value") or "").strip()
            current_is_placeholder = not current_val or bool(_SELECT_PLACEHOLDER_RE.match(current_val))

            matched_opt = match_select_option(options, expected)
            if not current_is_placeholder:
                cur_norm = normalize_question(current_val)
                exp_norm = normalize_question(expected)
                matched_norms = (
                    {normalize_question(matched_opt["value"]), normalize_question(matched_opt["text"])}
                    if matched_opt
                    else set()
                )
                if cur_norm == exp_norm or cur_norm in matched_norms:
                    filled_fields.append(
                        {
                            "label": label,
                            "source": resolution.source,
                            "expected": expected,
                            "actual": current_val,
                            "verified": True,
                            "status": "verified",
                        }
                    )
                else:
                    filled_fields.append(
                        {
                            "label": label,
                            "source": resolution.source,
                            "expected": expected,
                            "actual": current_val,
                            "verified": False,
                            "status": "skipped_non_empty",
                        }
                    )
                continue

            if matched_opt is None:
                unknown_fields.append(_unknown_entry(field, reason="no_unambiguous_select_option"))
                continue

            try:
                if matched_opt["value"] == "":
                    await locator.select_option(label=matched_opt["text"], timeout=LOCATOR_TIMEOUT_MS)
                else:
                    await locator.select_option(value=matched_opt["value"], timeout=LOCATOR_TIMEOUT_MS)
                readback = await locator.evaluate(
                    """el => ({
                        value: el.value || '',
                        text: (el.options && el.selectedIndex >= 0 ? (el.options[el.selectedIndex].text || '') : '').trim()
                    })"""
                )
                actual_val = str(readback.get("value") or "")
                actual_text = str(readback.get("text") or "").strip()
                if matched_opt["value"] == "":
                    ok = bool(actual_text) and (
                        normalize_question(actual_text) == normalize_question(matched_opt["text"])
                    )
                    actual_display = actual_text
                else:
                    ok = (
                        actual_val == matched_opt["value"]
                        or normalize_question(actual_text) == normalize_question(matched_opt["text"])
                    )
                    actual_display = actual_text or actual_val
                entry = {
                    "label": label,
                    "source": resolution.source,
                    "expected": matched_opt["text"] or expected,
                    "actual": actual_display,
                    "verified": ok,
                    "status": "verified" if ok else "mismatch",
                }
                if ok:
                    filled_fields.append(entry)
                    if resolution.source == "vault" and resolution.vault_id:
                        store.increment_vault_use(resolution.vault_id)
                else:
                    mismatch_fields.append(entry)
            except PlaywrightError as exc:
                mismatch_fields.append(
                    {
                        "label": label,
                        "source": resolution.source,
                        "expected": expected,
                        "actual": f"error: {exc}",
                        "verified": False,
                        "status": "mismatch",
                    }
                )
            continue

        # Standard input / textarea (skip unsafe direct checkbox/radio toggling)
        if itype in ("checkbox", "radio"):
            unknown_fields.append(_unknown_entry(field, reason="Checkbox/radio requires manual selection"))
            continue

        try:
            current_val = (await locator.input_value(timeout=LOCATOR_TIMEOUT_MS)).strip()
        except PlaywrightError:
            current_val = str(field.get("current_value") or "").strip()

        if current_val:
            if current_val == expected.strip():
                filled_fields.append(
                    {
                        "label": label,
                        "source": resolution.source,
                        "expected": expected,
                        "actual": current_val,
                        "verified": True,
                        "status": "verified",
                    }
                )
            else:
                filled_fields.append(
                    {
                        "label": label,
                        "source": resolution.source,
                        "expected": expected,
                        "actual": current_val,
                        "verified": False,
                        "status": "skipped_non_empty",
                    }
                )
            continue

        try:
            await locator.fill(expected, timeout=LOCATOR_TIMEOUT_MS)
            actual = await locator.input_value(timeout=LOCATOR_TIMEOUT_MS)
            ok = actual.strip() == expected.strip()
            entry = {
                "label": label,
                "source": resolution.source,
                "expected": expected,
                "actual": actual,
                "verified": ok,
                "status": "verified" if ok else "mismatch",
            }
            if ok:
                filled_fields.append(entry)
                if resolution.source == "vault" and resolution.vault_id:
                    store.increment_vault_use(resolution.vault_id)
            else:
                mismatch_fields.append(entry)
        except PlaywrightError as exc:
            mismatch_fields.append(
                {
                    "label": label,
                    "source": resolution.source,
                    "expected": expected,
                    "actual": f"error: {exc}",
                    "verified": False,
                    "status": "mismatch",
                }
            )

    verified_count = sum(1 for f in filled_fields if f.get("verified"))
    report = {
        "ats": detected_ats,
        "target_url": target_url,
        "gate": {
            "captcha": gate.captcha_detected,
            "login": gate.login_detected,
            "detail": gate.captcha_detail or gate.login_detail,
        },
        "submit_button_detected": gate.submit_buttons_found > 0,
        "submit_clicked": False,
        "resume_upload": resume_res,
        "filled_fields": filled_fields,
        "mismatch_fields": mismatch_fields,
        "unknown_fields": unknown_fields,
        "legal_blocked_fields": legal_blocked_fields,
        "counts": {
            "verified": verified_count,
            "mismatch": len(mismatch_fields),
            "unknown": len(unknown_fields),
            "legal_blocked": len(legal_blocked_fields),
        },
    }
    return active_page, report
