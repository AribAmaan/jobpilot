"""Curated registry of live-verified public ATS job boards + official Big Tech / India MNC career portals."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CompanyEntry:
    key: str
    name: str
    ats: str  # greenhouse | lever | ashby | smartrecruiters | portal
    slug: str
    cohort: str  # india_ai | india_unicorn | global_mnc_india | frontier_ai | big_tech_portal
    careers_url: str
    public_email: str = ""
    aliases: tuple[str, ...] = ()
    note: str = ""


# All greenhouse / lever / ashby / smartrecruiters entries below were live-verified on 2026-12-07
KNOWN_COMPANIES: tuple[CompanyEntry, ...] = (
    # ---- India AI Startups (Live Official ATS JSON) ----
    CompanyEntry("sarvam", "Sarvam AI", "ashby", "sarvam", "india_ai", "https://www.sarvam.ai/careers", aliases=("sarvam ai", "sarvamai"), note="Indic LLMs & sovereign AI — Bengaluru/Mumbai/Delhi"),
    CompanyEntry("composio", "Composio", "ashby", "composio", "india_ai", "https://jobs.ashbyhq.com/composio", aliases=("composio.dev",), note="AI agent tooling & MCP integrations — direct match with CI Doctor & Mnemo"),
    CompanyEntry("bolna", "Bolna AI", "ashby", "bolna", "india_ai", "https://jobs.ashbyhq.com/bolna", aliases=("bolna ai", "bolna.dev"), note="Voice AI agents for India"),
    CompanyEntry("smallest", "Smallest.ai", "ashby", "smallest", "india_ai", "https://jobs.ashbyhq.com/smallest", aliases=("smallest ai", "smallest.ai"), note="Low-latency voice/multimodal AI models"),
    CompanyEntry("devrev", "DevRev", "greenhouse", "devrev", "india_ai", "https://boards.greenhouse.io/devrev", aliases=("devrev.ai",), note="AI-native CRM & agent platform — Bengaluru/Mumbai/Remote"),
    # ---- India Product Unicorns (Live Official ATS JSON) ----
    CompanyEntry("razorpay", "Razorpay", "greenhouse", "razorpaysoftwareprivatelimited", "india_unicorn", "https://razorpay.com/jobs/", aliases=("razorpay software",), note="FinTech & AI — Bengaluru/Mumbai"),
    CompanyEntry("groww", "Groww", "greenhouse", "groww", "india_unicorn", "https://boards.greenhouse.io/groww", note="FinTech — Bengaluru"),
    CompanyEntry("cred", "CRED", "lever", "cred", "india_unicorn", "https://jobs.lever.co/cred", note="FinTech — Bengaluru"),
    CompanyEntry("meesho", "Meesho", "lever", "meesho", "india_unicorn", "https://jobs.lever.co/meesho", note="E-commerce & Applied AI — Bengaluru"),
    CompanyEntry("paytm", "Paytm", "lever", "paytm", "india_unicorn", "https://jobs.lever.co/paytm", note="FinTech & AI — Noida/Bengaluru/Mumbai"),
    # ---- Global MNCs with Major India Engineering Hubs (Live Official ATS JSON) ----
    CompanyEntry("stripe", "Stripe", "greenhouse", "stripe", "global_mnc_india", "https://stripe.com/jobs", note="Bengaluru engineering hub"),
    CompanyEntry("databricks", "Databricks", "greenhouse", "databricks", "global_mnc_india", "https://www.databricks.com/company/careers", note="Bengaluru — Spark, AI, Lakehouse"),
    CompanyEntry("mongodb", "MongoDB", "greenhouse", "mongodb", "global_mnc_india", "https://www.mongodb.com/careers", note="Gurugram/Bengaluru hubs"),
    CompanyEntry("cloudflare", "Cloudflare", "greenhouse", "cloudflare", "global_mnc_india", "https://www.cloudflare.com/careers/", note="Bengaluru/Hyderabad/Remote"),
    CompanyEntry("zscaler", "Zscaler", "greenhouse", "zscaler", "global_mnc_india", "https://www.zscaler.com/careers", note="Bengaluru/Hyderabad/Pune/Mohali"),
    CompanyEntry("elastic", "Elastic", "greenhouse", "elastic", "global_mnc_india", "https://www.elastic.co/about/careers", note="Distributed search & vector RAG — India Remote"),
    CompanyEntry("rubrik", "Rubrik", "greenhouse", "rubrik", "global_mnc_india", "https://www.rubrik.com/company/careers", note="Bengaluru engineering hub"),
    CompanyEntry("coinbase", "Coinbase", "greenhouse", "coinbase", "global_mnc_india", "https://www.coinbase.com/careers", note="Hyderabad/Bengaluru/Remote India"),
    CompanyEntry("airbnb", "Airbnb", "greenhouse", "airbnb", "global_mnc_india", "https://careers.airbnb.com/", note="Bengaluru hub"),
    CompanyEntry("figma", "Figma", "greenhouse", "figma", "global_mnc_india", "https://www.figma.com/careers/", note="Global & India roles"),
    CompanyEntry("glean", "Glean", "greenhouse", "gleanwork", "global_mnc_india", "https://www.glean.com/careers", aliases=("gleanwork", "glean ai"), note="Enterprise Work AI & RAG — Bengaluru hub!"),
    CompanyEntry("scaleai", "Scale AI", "greenhouse", "scaleai", "global_mnc_india", "https://scale.com/careers", aliases=("scale", "scale ai"), note="AI data, evals & agent platform"),
    CompanyEntry("togetherai", "Together AI", "greenhouse", "togetherai", "global_mnc_india", "https://www.together.ai/careers", aliases=("together", "together ai"), note="Open-source LLM inference & cloud"),
    CompanyEntry("spotify", "Spotify", "lever", "spotify", "global_mnc_india", "https://www.lifeatspotify.com/", note="Global & Mumbai roles"),
    CompanyEntry("bosch", "Bosch Group", "smartrecruiters", "BoschGroup", "global_mnc_india", "https://careers.smartrecruiters.com/BoschGroup", aliases=("bosch group", "bosch india"), note="Large India AI/SW presence — Bengaluru/Pune/Coimbatore"),
    # ---- Frontier AI Labs & Agent Infra (Live Official ATS JSON) ----
    CompanyEntry("openai", "OpenAI", "ashby", "openai", "frontier_ai", "https://openai.com/careers/"),
    CompanyEntry("anthropic", "Anthropic", "greenhouse", "anthropic", "frontier_ai", "https://www.anthropic.com/careers"),
    CompanyEntry("perplexity", "Perplexity", "ashby", "perplexity", "frontier_ai", "https://www.perplexity.ai/hub/careers", aliases=("perplexity ai",)),
    CompanyEntry("cohere", "Cohere", "ashby", "cohere", "frontier_ai", "https://cohere.com/careers"),
    CompanyEntry("langchain", "LangChain", "ashby", "langchain", "frontier_ai", "https://www.langchain.com/careers", note="Direct match with LangGraph projects!"),
    CompanyEntry("llamaindex", "LlamaIndex", "ashby", "llamaindex", "frontier_ai", "https://www.llamaindex.ai/careers"),
    CompanyEntry("pinecone", "Pinecone", "ashby", "pinecone", "frontier_ai", "https://www.pinecone.io/careers/"),
    CompanyEntry("elevenlabs", "ElevenLabs", "ashby", "elevenlabs", "frontier_ai", "https://elevenlabs.io/careers"),
    CompanyEntry("replit", "Replit", "ashby", "replit", "frontier_ai", "https://replit.com/site/careers"),
    CompanyEntry("notion", "Notion", "ashby", "notion", "frontier_ai", "https://www.notion.so/careers"),
    CompanyEntry("linear", "Linear", "ashby", "linear", "frontier_ai", "https://linear.app/careers"),
    # ---- Big Tech & India MNC Custom / Workday Portals (Smart Filtered Links + Instant AI Kit) ----
    CompanyEntry("google", "Google India", "portal", "google", "big_tech_portal", "https://careers.google.com/jobs/results/?location=India&target_level=EARLY", aliases=("google india", "alphabet"), note="Custom portal (requires Google login + referral recommended)"),
    CompanyEntry("microsoft", "Microsoft India", "portal", "microsoft", "big_tech_portal", "https://careers.microsoft.com/v2/global/en/home.html?loc=India", aliases=("microsoft india", "msft"), note="Filter: Engineering -> Entry-Level / Aspire"),
    CompanyEntry("amazon", "Amazon / AWS India", "portal", "amazon", "big_tech_portal", "https://www.amazon.jobs/en/teams/university-tech", aliases=("aws", "amazon india"), note="SDE I — University Talent Acquisition (2025/2026 batch)"),
    CompanyEntry("nvidia", "NVIDIA India", "portal", "nvidia", "big_tech_portal", "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite", aliases=("nvidia india",), note="Workday portal — filter India -> New College Grad"),
    CompanyEntry("cognizant", "Cognizant", "portal", "cognizant", "big_tech_portal", "https://careers.cognizant.com/india-en/", aliases=("cts",), note="GenC / GenC Next / GenC Pro (also check Superset)"),
    CompanyEntry("tcs", "TCS", "portal", "tcs", "big_tech_portal", "https://www.tcs.com/careers/india", aliases=("tata consultancy",), note="TCS NQT / Digital / Prime / Ignite (B.Sc. track)"),
    CompanyEntry("infosys", "Infosys", "portal", "infosys", "big_tech_portal", "https://www.infosys.com/careers/", note="Specialist Programmer / Systems Engineer"),
    CompanyEntry("wipro", "Wipro", "portal", "wipro", "big_tech_portal", "https://careers.wipro.com/", note="WILP (B.Sc./BCA) & Elite NQT"),
    CompanyEntry("accenture", "Accenture India", "portal", "accenture", "big_tech_portal", "https://www.accenture.com/in-en/careers", note="Associate Software Engineer (ASE)"),
    CompanyEntry("capgemini", "Capgemini India", "portal", "capgemini", "big_tech_portal", "https://www.capgemini.com/in-en/careers/", note="Exceller Analyst fresher track"),
    CompanyEntry("deloitte", "Deloitte India / USI", "portal", "deloitte", "big_tech_portal", "https://www2.deloitte.com/in/en/pages/careers/careers.html", note="Analyst — AI & Data"),
    CompanyEntry("ibm", "IBM India (ISDL)", "portal", "ibm", "big_tech_portal", "https://www.ibm.com/in-en/careers", note="Associate System Engineer / Entry AI SWE"),
    CompanyEntry("oracle", "Oracle India (OCI)", "portal", "oracle", "big_tech_portal", "https://www.oracle.com/in/corporate/careers/", note="Member of Technical Staff / Entry SWE"),
    CompanyEntry("adobe", "Adobe India", "portal", "adobe", "big_tech_portal", "https://www.adobe.com/careers.html", note="MTS-1 / University Grad"),
    CompanyEntry("cisco", "Cisco India", "portal", "cisco", "big_tech_portal", "https://jobs.cisco.com/", note="Software Engineer (0-1 yr)"),
    CompanyEntry("salesforce", "Salesforce India", "portal", "salesforce", "big_tech_portal", "https://careers.salesforce.com/", note="Associate Member of Technical Staff"),
    CompanyEntry("hcltech", "HCLTech", "portal", "hcltech", "big_tech_portal", "https://www.hcltech.com/careers/campus-hiring", aliases=("hcl",), note="Graduate Engineer Trainee (GET)"),
    CompanyEntry("techmahindra", "Tech Mahindra", "portal", "techmahindra", "big_tech_portal", "https://careers.techmahindra.com/", aliases=("tech mahindra", "techm"), note="Entry AI/Cloud tracks"),
    CompanyEntry("jpmorgan", "JPMorgan Chase (Mumbai)", "portal", "jpmorgan", "big_tech_portal", "https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001", aliases=("jpmc", "jp morgan"), note="Major Mumbai tech & AI hub"),
    CompanyEntry("morganstanley", "Morgan Stanley (Mumbai)", "portal", "morganstanley", "big_tech_portal", "https://www.morganstanley.com/careers", aliases=("morgan stanley",), note="Major Mumbai engineering hub"),
    CompanyEntry("fractal", "Fractal Analytics", "portal", "fractal", "big_tech_portal", "https://fractal.ai/careers/", public_email="hiring@fractal.ai", note="Mumbai HQ AI unicorn (Workday + email sent)"),
    CompanyEntry("cleartax", "Clear (ClearTax)", "portal", "cleartax", "big_tech_portal", "https://www.clear.in/careers", public_email="careers@cleartax.in", aliases=("clear", "clear tax"), note="GST automation — direct match for IndicDoc & Bahi"),
    CompanyEntry("c5i", "C5i (Course5i)", "portal", "c5i", "big_tech_portal", "https://www.c5i.ai/careers/", public_email="careers@c5i.ai", aliases=("course5i",), note="Mumbai HQ Applied AI"),
    CompanyEntry("mathco", "MathCo", "portal", "mathco", "big_tech_portal", "https://mathco.com/careers/", public_email="campus.hiring@mathco.com", aliases=("themathcompany",), note="Bengaluru GenAI & analytics"),
    CompanyEntry("latentview", "LatentView Analytics", "portal", "latentview", "big_tech_portal", "https://www.latentview.com/careers/", public_email="tag@latentview.com", note="AI & data engineering"),
    CompanyEntry("tigeranalytics", "Tiger Analytics", "portal", "tigeranalytics", "big_tech_portal", "https://www.tigeranalytics.com/careers/", public_email="careers@tigeranalytics.com", aliases=("tiger analytics",), note="Enterprise AI/ML"),
    CompanyEntry("nanonets", "Nanonets", "portal", "nanonets", "india_ai", "https://nanonets.com/careers", note="Mumbai/SF Document AI & OCR — #1 match for IndicDoc"),
    CompanyEntry("portkey", "Portkey.ai", "portal", "portkey", "india_ai", "https://portkey.ai/", aliases=("portkey ai", "portkey.ai"), note="LLM Gateway & Guardrails — #1 match for Sentinel"),
    CompanyEntry("truefoundry", "TrueFoundry", "portal", "truefoundry", "india_ai", "https://www.truefoundry.com/careers", note="K8s AI platform — Mumbai/Bengaluru/SF"),
    CompanyEntry("qureai", "Qure.ai", "portal", "qureai", "india_ai", "https://career.qure.ai/", aliases=("qure", "qure.ai"), note="Mumbai HQ medical vision AI"),
    CompanyEntry("haptik", "Jio Haptik", "portal", "haptik", "india_ai", "https://www.haptik.ai/careers", aliases=("jio haptik",), note="Mumbai HQ conversational GenAI"),
    CompanyEntry("neysa", "Neysa", "portal", "neysa", "india_ai", "https://neysa.ai/careers/", aliases=("neysa.ai",), note="Mumbai HQ AI cloud infra"),
    CompanyEntry("browserstack", "BrowserStack", "portal", "browserstack", "india_unicorn", "https://www.browserstack.com/careers", note="Mumbai HQ devtools unicorn"),
    CompanyEntry("postman", "Postman", "portal", "postman", "india_unicorn", "https://www.postman.com/company/careers/", note="Bengaluru API platform unicorn"),
    CompanyEntry("koreai", "Kore.ai", "portal", "koreai", "india_ai", "https://kore.ai/careers", aliases=("kore", "kore.ai"), note="Hyderabad enterprise agentic AI"),
)

COHORT_LABELS: dict[str, str] = {
    "india_ai": "🇮🇳 India AI Startups (Sarvam, Composio, Bolna, Smallest, DevRev)",
    "india_unicorn": "🚀 India Product Unicorns (Razorpay, Groww, CRED, Meesho, Paytm)",
    "global_mnc_india": "🌍 Global MNCs in India (Stripe, Databricks, MongoDB, Glean, Cloudflare, Zscaler, Elastic...)",
    "frontier_ai": "⚡ Frontier AI & Agent Infra (OpenAI, Anthropic, LangChain, Perplexity, Cohere...)",
    "big_tech_portal": "🏢 Big Tech & IT MNC Portals (Google, Microsoft, Amazon, NVIDIA, Cognizant, TCS...)",
}


def find_known_company(query: str) -> CompanyEntry | None:
    norm = "".join(ch for ch in query.lower().strip() if ch.isalnum() or ch == " ").strip()
    compact = norm.replace(" ", "")
    for entry in KNOWN_COMPANIES:
        candidates = {entry.key, entry.name.lower(), entry.slug.lower(), *(a.lower() for a in entry.aliases)}
        for c in candidates:
            cn = "".join(ch for ch in c if ch.isalnum() or ch == " ").strip()
            if norm == cn or compact == cn.replace(" ", ""):
                return entry
    # Substring fallback for unique unambiguous match
    matches = [e for e in KNOWN_COMPANIES if len(compact) >= 3 and (compact in e.key or compact in e.name.lower().replace(" ", ""))]
    return matches[0] if len(matches) == 1 else None
