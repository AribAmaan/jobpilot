"""Command-line interface for JobPilot (`python -m jobpilot scan Sarvam Razorpay`)."""

from __future__ import annotations

import argparse

import uvicorn

from jobpilot.api import _scan_one_company
from jobpilot.config import get_config
from jobpilot.registry import COHORT_LABELS, KNOWN_COMPANIES
from jobpilot.store import JobStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jobpilot", description="HITL AI Job-Apply Copilot")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_serve = sub.add_parser("serve", help="Start the JobPilot web dashboard & extension API")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8010)

    p_scan = sub.add_parser("scan", help="Discover & score live roles for one or more companies")
    p_scan.add_argument("companies", nargs="+", help="Company names or Greenhouse/Lever/Ashby URLs")
    p_scan.add_argument("--top", type=int, default=3, help="Auto-prepare Apply Kits for top N roles")
    p_scan.add_argument("--ai", action="store_true", help="Polish kits with NVIDIA NIM LLM")

    p_coh = sub.add_parser("cohort", help="Scan a curated cohort of companies")
    p_coh.add_argument("name", choices=list(COHORT_LABELS.keys()))

    args = parser.parse_args(argv)
    cfg = get_config()

    if args.cmd == "serve":
        uvicorn.run("jobpilot.api:app", host=args.host, port=args.port, reload=False)
        return 0

    store = JobStore(cfg.db_path, cfg.profile_path)
    targets = args.companies if args.cmd == "scan" else [c.name for c in KNOWN_COMPANIES if c.cohort == args.name]
    for name in targets:
        try:
            res = _scan_one_company(
                name,
                store,
                cfg,
                auto_prepare_top=getattr(args, "top", 2),
                use_ai_kit=getattr(args, "ai", False),
            )
            c = res["company"]
            print(
                f"[OK] {c['name']:22s} ({c['ats']:10s}) | live={res['total_fetched']:4d} "
                f"| kept={res['stored']:3d} | india/remote_fit={res['india_remote_good_fit']:2d} "
                f"| kits={res['kits_prepared']}"
            )
        except Exception as exc:
            print(f"[ERR] {name}: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
