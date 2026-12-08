# JobPilot v2 — Human-in-the-Loop AI Job-Apply Copilot

![Python](https://img.shields.io/badge/Python-3.11%2B-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688)
![Playwright](https://img.shields.io/badge/Playwright-Visible%20HITL-45ba4b)
![SQLite WAL](https://img.shields.io/badge/SQLite-WAL-003B57)
![Safety](https://img.shields.io/badge/HITL-No%20Auto--Submit-critical)

**Type any company name or paste a direct ATS link** → JobPilot automatically discovers live official roles, scores fit (`0–100`), generates tailored plain-text Apply Kits grounded strictly in verified projects, and runs a **visible, multi-company Playwright Batch Apply Queue** with DOM read-back verification, automatic PDF resume upload, and a reusable **Answer Vault** — while **always pausing before CAPTCHA, login/OTP, legal checkboxes, and final Submit**.

---

## Architecture

```mermaid
flowchart LR
    UI["Dark-Mode SPA Dashboard\n(jobpilot/static/index.html)"] --> API["FastAPI Local Server\n(127.0.0.1:8010)"]
    Ext["Chrome / Edge MV3 Extension\n(extension/)"] --> API
    API --> Disc["Official Public ATS Discovery\nGreenhouse · Lever · Ashby · SmartRecruiters"]
    API --> Score["Fit Scorer + Apply Kit Tailor\n(0-100 score · Optional NVIDIA NIM)"]
    API --> DB["SQLite WAL Store\ncompanies · jobs · apply_queue · answer_vault · apply_audit_log"]
    API --> Runner["Playwright Visible Browser Runner\nheadless=False · Persistent Profile"]
    Runner --> Adapters["ATS Adapters\nAshby · Greenhouse · Lever · SmartRecruiters · Generic"]
    Adapters --> Guard["Fact-Accuracy & Safety Guard\nRead-Back Verify · Block CAPTCHA/Login/Legal"]
    Guard --> User["Human Checkpoint\nReview -> Click Submit -> Next Job"]
```

---

## Key Features

1. **Zero-Scraping Official ATS Discovery (36 Live Boards + 35 Official Portals)**
   - Queries only documented, public, read-only ATS JSON endpoints (**Greenhouse**, **Lever**, **Ashby**, **SmartRecruiters**), including `job-boards.greenhouse.io`, `?gh_jid=`, and `jobs`/`careers.smartrecruiters.com`.
   - 5 curated 1-click scan cohorts: **India AI Startups**, **India Product Unicorns**, **Global MNCs in India**, **Frontier AI Labs**, and **Big Tech & IT Portals**, plus concurrent slug auto-discovery for any new company name.
2. **Deterministic Fit Scoring (`0–100`) & Plain-Text Apply Kits**
   - Ranks every open role against your verified `data/profile.json` (India/Remote boost, entry-level/new-grad detection, senior-title warnings, matched skills, top 2 relevant GitHub repos).
   - Generates instant zero-cost (`$0`) plain-text **Cover Notes**, *"Why this company?"* answers, **LinkedIn Referral DMs** (`<650` chars), **Recruiter Cold Emails**, and 1-click **ATS Form Q&As** (optional NVIDIA NIM LLM polishing via `.env`).
3. **Batch Apply Queue & Persistent Visible Browser Runner (v2)**
   - Select multiple roles via checkboxes in the dashboard → **`Queue & Run Selected`**.
   - Runs a real **visible** Chromium window (`headless=False` enforced as a hard invariant; raises `ValueError` if headless is requested) backed by a persistent local profile (`data/browser_profile/`) so portal logins stay saved across sessions.
   - Dedicated Playwright adapters for **Ashby**, **Greenhouse** (including embedded iframes), **Lever**, **SmartRecruiters**, and **Workday / Generic** label-matched portals with automatic `<input type="file">` PDF resume upload and ARIA `[role="combobox"]` surfacing.
4. **Fact-Accuracy Guard & Reusable Answer Vault (v2)**
   - Immediate **DOM read-back verification** (`verified` vs `mismatch`) after filling every field so silent React/ATS state resets are caught.
   - Unspecified optional fields remain blank (**never fabricated**). Unknown screening questions pause the queue, let you enter the exact answer once, and save it to `answer_vault` for future companies.
   - Hard blockers halt cleanly on CAPTCHAs (`paused_captcha`), logins/OTPs (`paused_login`), legal/EEO/signature checkboxes, unknown fields (`paused_unknown_fields`), and pre-submission review (`paused_review`).
   - Atomic `mark_queue_job_applied()` + optional local screenshot audit trail (`data/audit_screenshots/`, path-traversal-hardened endpoint).
5. **Chrome / Edge Manifest V3 Auto-Filler (`extension/`)**
   - Companion 1-click extension that fills standard fields and job-matched cover notes directly inside your everyday browser and highlights resume `<input type="file">` inputs.
6. **Draft-Only Gmail Bridge & Already-Emailed Blocklist**
   - Creates reviewable Gmail drafts (with PDF resume attached) — **never auto-sends**.
   - Enforces a duplicate-email blocklist (HTTP `409` in API + guard in `gmail_sync.py`) for previously emailed companies.

---

## Quick Start

```powershell
# 1. Create & activate a dedicated virtual environment (Python 3.11+)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install JobPilot + dev tools & Chromium browser binary
pip install -e ".[dev]"
python -m playwright install chromium

# 3. Start the local dashboard (binds strictly to 127.0.0.1)
python -m jobpilot serve --host 127.0.0.1 --port 8010
# Open http://127.0.0.1:8010
```

### CLI Commands

```powershell
# Scan specific companies or direct ATS URLs
python -m jobpilot scan Sarvam Composio Razorpay Databricks --top 3

# Scan a full curated cohort
python -m jobpilot cohort india_ai
python -m jobpilot cohort global_mnc_india
```

### Optional: NVIDIA NIM AI Kit Polishing

Copy `.env.example` to `.env` and add your `NVIDIA_API_KEY` (leave unset for instant zero-cost deterministic kits).

### Optional: Load the Chrome / Edge Auto-Filler Extension

1. Open `chrome://extensions` (or `edge://extensions`).
2. Enable **Developer mode**.
3. Click **Load unpacked** → select `job-pilot/extension`.
4. Pin **JobPilot** and click it on any application form while the local server is running.

---

## Testing & Verification

All Playwright E2E tests run against **8 local static HTML mock ATS fixtures** under `tests/fixtures/` — no real external applications are ever submitted during testing.

```powershell
# Lint
python -m ruff check jobpilot tests

# Run full suite (30 tests: v1 core, queue/vault SQLite, Playwright adapters/safety, regressions)
python -m pytest -v
```

- `tests/test_jobpilot.py` — URL safety, ATS URL parsing, scorer, SQLite upsert preservation, API basics (`5` tests)
- `tests/test_v2_queue_vault.py` — Queue lifecycle, stale recovery, atomic mark-applied, Answer Vault, email blocklist (`14` tests)
- `tests/test_v2_adapters_and_safety.py` — Live Playwright E2E against mock Ashby, Greenhouse, Lever, SmartRecruiters, CAPTCHA, login, and legal consent fixtures (`6` tests)
- `tests/test_v2_regressions.py` — Adversarial regression & path-traversal security checks (`5` tests)

---

## Safety & Privacy Boundaries

- **Localhost-only binding (`127.0.0.1:8010`):** Keeps `data/profile.json`, notes, SQLite DB, and audit screenshots on your machine.
- **No headless stealth / no bot evasion:** Visible Chromium (`headless=False`) is strictly enforced.
- **No CAPTCHA or auth bypass:** Immediately pauses and hands control to the human operator.
- **No blind auto-submit:** Never clicks final binding Submit buttons or auto-toggles consent/EEO/signature checkboxes.
- **Gitignored private state:** `.venv/`, `.env`, `.env.*` (`!.env.example`), `data/*.db*`, `data/profile.json`, `data/browser_profile/`, and `data/audit_screenshots/`.
