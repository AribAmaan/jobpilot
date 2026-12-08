"""Configuration loader for JobPilot (zero external dotenv dependency required)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.exists():
        return values
    for raw in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k:
            values[k] = v
    return values


@dataclass(frozen=True)
class Config:
    host: str = "127.0.0.1"
    port: int = 8010
    db_path: Path = BASE_DIR / "data" / "jobpilot.db"
    profile_path: Path = BASE_DIR / "data" / "profile.json"
    resume_path: str = r"C:\Users\amaan\Downloads\Amaan_Chandiwala_Resume_AI_Engineer.pdf"
    nvidia_api_key: str = ""
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"
    llm_model: str = "nvidia/nemotron-3.5-lightning-30b-a3b"
    browser_profile_dir: Path = BASE_DIR / "data" / "browser_profile"
    audit_screenshots_dir: Path = BASE_DIR / "data" / "audit_screenshots"
    runner_headless: bool = False  # Hard invariant: must remain False


def get_config(base_dir: Path | None = None) -> Config:
    root = base_dir or BASE_DIR
    file_env = _load_dotenv(root / ".env")

    def read(key: str, default: str = "") -> str:
        return os.environ.get(key) or file_env.get(key) or default

    db_raw = read("JOBPILOT_DB_PATH", "data/jobpilot.db")
    db_path = Path(db_raw) if Path(db_raw).is_absolute() else root / db_raw
    browser_raw = read("JOBPILOT_BROWSER_PROFILE_DIR", "data/browser_profile")
    browser_profile_dir = Path(browser_raw) if Path(browser_raw).is_absolute() else root / browser_raw
    audit_raw = read("JOBPILOT_AUDIT_DIR", "data/audit_screenshots")
    audit_screenshots_dir = Path(audit_raw) if Path(audit_raw).is_absolute() else root / audit_raw
    return Config(
        host=read("JOBPILOT_HOST", "127.0.0.1"),
        port=int(read("JOBPILOT_PORT", "8010")),
        db_path=db_path,
        profile_path=root / "data" / "profile.json",
        resume_path=read(
            "JOBPILOT_RESUME_PATH",
            r"C:\Users\amaan\Downloads\Amaan_Chandiwala_Resume_AI_Engineer.pdf",
        ),
        nvidia_api_key=read("NVIDIA_API_KEY", ""),
        nvidia_base_url=read("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1"),
        llm_model=read("JOBPILOT_LLM_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b"),
        browser_profile_dir=browser_profile_dir,
        audit_screenshots_dir=audit_screenshots_dir,
        runner_headless=False,
    )


def default_profile() -> dict:
    """Default candidate profile populated from Amaan's verified 1-page AI Engineer resume."""
    return {
        "full_name": "Amaan Gulzar Chandiwala",
        "first_name": "Amaan",
        "last_name": "Chandiwala",
        "headline": "AI Engineer | LLMs, Multi-Agent Systems, RAG, MCP & Production ML Infrastructure",
        "email": "chandiwalaamaan@gmail.com",
        "phone": "+91 9699176642",
        "city": "Mumbai",
        "state": "Maharashtra",
        "country": "India",
        "location": "Mumbai, India",
        "open_to_relocate": True,
        "preferred_locations": ["Mumbai", "Bengaluru", "Hyderabad", "Pune", "Noida", "Gurugram", "Remote"],
        "work_authorization": "Authorized to work in India (no sponsorship required)",
        "notice_period": "Immediate",
        "years_experience": "0",
        "graduation_year": "2026",
        "degree": "B.Sc. in Data Science",
        "university": "University of Mumbai — Vidyalankar School of Information Technology",
        "cgpa": "7.8",
        "cgpa_note": "9.0 CGPA in final two semesters",
        "github_url": "https://github.com/AribAmaan",
        "linkedin_url": "",
        "portfolio_url": "https://github.com/AribAmaan",
        "resume_path": r"C:\Users\amaan\Downloads\Amaan_Chandiwala_Resume_AI_Engineer.pdf",
        "current_ctc": "",
        "expected_ctc": "",
        "graduation_month": "",
        "sponsorship_preference": "",
        "eeo_preference": "",
        "skills": [
            "python", "sql", "postgresql", "pgvector", "mysql", "tidb", "sqlite",
            "typescript", "javascript", "neo4j", "redis", "lua", "langgraph",
            "langchain", "multi-agent", "mcp", "model context protocol", "rag",
            "hybrid rag", "llm", "genai", "generative ai", "nvidia nim", "aws bedrock",
            "bedrock", "pytorch", "hugging face", "lora", "qlora", "lightgbm",
            "scikit-learn", "opencv", "ocr", "vlm", "vision", "onnx", "quantization",
            "calibration", "a/b testing", "fastapi", "react", "next.js", "node.js",
            "kafka", "pyspark", "spark", "parquet", "docker", "kubernetes", "helm",
            "kustomize", "terraform", "aws", "lambda", "ecs", "s3", "sqs",
            "github actions", "ci/cd", "langfuse", "prometheus", "k6", "power bi",
            "streamlit", "pandas", "numpy", "guardrails", "prompt injection", "ai safety",
            "semantic cache", "evals", "evaluation",
        ],
        "projects": [
            {
                "id": "sentinel",
                "name": "Sentinel",
                "tagline": "OpenAI-Compatible LLM Gateway & Guardrail Control Plane",
                "url": "https://github.com/AribAmaan/sentinel-llm-gateway",
                "tags": [
                    "gateway", "proxy", "guardrail", "safety", "security", "pii", "cache",
                    "redis", "kafka", "spark", "pyspark", "kubernetes", "helm", "k8s",
                    "infra", "platform", "latency", "k6", "a/b", "streaming", "fastapi",
                    "distributed", "bedrock", "vllm", "payments", "fintech", "cloud",
                ],
                "summary": (
                    "OpenAI-compatible LLM gateway blocking 204/204 synthetic red-team attacks "
                    "(0/122 benign FPR), Indian PII redaction (100% P/R, 0.073 ms), guarded semantic cache "
                    "(71.1% recall @ 0% FHR), Redis Lua limits, Kafka->PySpark analytics, and Helm/K8s (1.81 ms p50 overhead)."
                ),
            },
            {
                "id": "indicdoc",
                "name": "IndicDoc",
                "tagline": "Multilingual EN/HI/MR GST Invoice 4-Tier Cascade Extractor",
                "url": "https://github.com/AribAmaan/indicdoc",
                "tags": [
                    "ocr", "document", "invoice", "gst", "tax", "vision", "vlm", "multimodal",
                    "opencv", "hindi", "marathi", "indic", "multilingual", "voice", "language",
                    "lightgbm", "pytorch", "calibration", "quantization", "int8", "lora",
                    "qlora", "fintech", "finance", "accounting", "kyc", "neon", "postgres",
                ],
                "summary": (
                    "4-tier cascade for Hindi/Marathi/English GST invoices achieving 89.8% AI-only / "
                    "94.6% HITL field F1 in live NVIDIA NIM eval vs 63.6% zero-shot 120B VLM (-37.4% AI cost), "
                    "13 deterministic GST validators (300/300 recall), 68-feature LightGBM router + PyTorch INT8 verifier."
                ),
            },
            {
                "id": "cidoctor",
                "name": "CI Doctor",
                "tagline": "Multi-Agent CI/CD Failure Triage & Auto-Patch System",
                "url": "https://github.com/AribAmaan/ci-doctor",
                "tags": [
                    "agent", "agents", "agentic", "langgraph", "mcp", "tool calling", "devtools",
                    "developer", "ci/cd", "github", "docker", "sandbox", "hitl", "automation",
                    "workflow", "code", "coding", "copilot", "aws", "sam", "lambda", "react",
                ],
                "summary": (
                    "LangGraph + custom MCP server multi-agent system with multi-language sandbox "
                    "(pytest/node/go), persistent SQLite checkpoints & HITL Draft PRs — live NVIDIA NIM ablation "
                    "lifted fix success 15.4%->100% via MCP grounding and cut cost 50.9% via 30B/120B routing."
                ),
            },
            {
                "id": "mnemo",
                "name": "Mnemo",
                "tagline": "Multi-Tenant Long-Term Memory Engine for LLM Agents",
                "url": "https://github.com/AribAmaan/mnemo",
                "tags": [
                    "memory", "rag", "retrieval", "search", "vector", "pgvector", "graph",
                    "neo4j", "knowledge graph", "reranker", "pytorch", "embeddings", "mcp",
                    "bitemporal", "multi-tenant", "rls", "postgres", "eval", "chat", "assistant",
                ],
                "summary": (
                    "Bitemporal agent memory combining hybrid pgvector + FTS (RRF), Neo4j entity graph, "
                    "PyTorch cross-encoder reranker (synthetic val MRR 0.913->1.000), stateless MCP server, "
                    "and live Neon Postgres Row-Level Security (0 cross-tenant rows)."
                ),
            },
        ],
        "live_products": [
            {"name": "Bahi", "url": "https://bahi-ca.netlify.app", "desc": "Full-stack GST accounting PWA (React/Node/TiDB SQL, 26 APIs)"},
            {"name": "ATS Resume Checker", "url": "https://ats-resume-checker.com", "desc": "Live resume-JD keyword matcher SaaS"},
            {"name": "RoliChat", "url": "https://rolichat.com", "desc": "AI character-chat frontend (Next.js/TypeScript/Three.js)"},
        ],
    }
