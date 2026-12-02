#!/usr/bin/env python3
"""Explicit metadata-only Tracely exporter: no prompts, code, chats or secrets."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlparse

from gate import IDENT, event, RUNTIME
from events import load_events

ALLOWED_ENDPOINTS = frozenset(("127.0.0.1", "localhost", "::1"))


def sanitize_report(path: Path) -> list[dict]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or raw.get("schema") != 1:
        raise ValueError("Invalid report")
    entries = raw.get("results")
    if not isinstance(entries, list) or len(entries) > 2500:
        raise ValueError("Invalid trace count")
    result = []
    for item in entries:
        if not isinstance(item, dict) or type(item.get("passed")) is not bool:
            raise ValueError("Invalid trace")
        # A new allowlisted object is created. Never forward input, output,
        # source paths, stack traces, tool parameters, keys or extra properties.
        cleaned = event(item["case_id"], item["language"], item["check_id"],
                        item["passed"], item["failure_kind"])
        if cleaned["passed"] != (cleaned["failure_kind"] == "ok"):
            raise ValueError("Inconsistent trace status")
        result.append(cleaned)
    return result


def localhost_endpoint(raw: str) -> str:
    parsed = urlparse(raw)
    if (parsed.scheme != "http" or parsed.hostname not in ALLOWED_ENDPOINTS
            or parsed.username or parsed.password or parsed.path not in ("", "/")
            or parsed.query or parsed.fragment or parsed.port is None):
        raise ValueError("Only an explicit localhost HTTP Tracely endpoint is allowed")
    return f"http://127.0.0.1:{parsed.port}"


def submit(rows: list[dict], endpoint: str, api_key: str) -> None:
    if not api_key or len(api_key) < 8:
        raise ValueError("Set TRACELY_INGEST_KEY from your local workspace first")
    try:
        import tracely_sdk as tracely
    except ImportError as exc:
        raise RuntimeError("Install the pinned local Tracely SDK before exporting") from exc
    tracely.init(endpoint=localhost_endpoint(endpoint), api_key=api_key,
                 service_name="dyrak-rustcpp-qa", env="dev", instrument=False, redact=True)
    for row in rows:
        agent = row.get("agent", "dyrak-rustcpp-qa")
        if not IDENT.fullmatch(agent):
            raise ValueError("Invalid agent identity")
        with tracely.agent(agent, version="regression-v1") as span:
            tracely.set_metadata(span, case_id=row["case_id"], language=row["language"],
                                 check_id=row["check_id"], failure_kind=row["failure_kind"],
                                 failure_signature=row["signature"],
                                 status="pass" if row["passed"] else "fail")
            if not row["passed"]:
                tracely.error(span, "synthetic regression check failed")
    tracely.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=RUNTIME / "gate-report.json")
    parser.add_argument("--agent-events", type=Path, default=None,
                        help="Also publish sanitized local agent execution metadata")
    parser.add_argument("--endpoint", default=os.environ.get(
        "TRACELY_ENDPOINT", "http://127.0.0.1:8000"))
    args = parser.parse_args(argv)
    try:
        rows = sanitize_report(args.report) if args.report.exists() else []
        if args.agent_events is not None:
            rows.extend(load_events(args.agent_events))
        if not rows:
            raise ValueError("No sanitized regression or agent traces to emit")
        submit(rows, args.endpoint, os.environ.get("TRACELY_INGEST_KEY", ""))
        print(f"Submitted {len(rows)} metadata-only spans to localhost exporter; verify ingestion in Tracely UI")
        return 0
    except (ValueError, KeyError, OSError, RuntimeError,
            json.JSONDecodeError, ImportError):
        print("Tracely metadata export refused or failed (details suppressed)", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
