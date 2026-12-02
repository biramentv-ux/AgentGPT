#!/usr/bin/env python3
"""Local-only sanitized coding-agent outcomes and repeated-failure clustering.

This intentionally records *no prompts*, model responses, source, paths,
Telegram content, credentials, exception text or stack traces.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from gate import IDENT, RUNTIME, cluster_failures, event

EVENT_FILE = RUNTIME / "agent-events.jsonl"
MAX_EVENTS = 20000
ALLOWED_REASONS = (
    "ok", "compiler_unavailable", "compile_error", "compile_timeout",
    "run_timeout", "exit_mismatch", "stdout_mismatch",
)


def make_event(agent: str, task: str, language: str, reason: str) -> dict:
    if not IDENT.fullmatch(agent) or not IDENT.fullmatch(task):
        raise ValueError("Opaque agent/task identifiers only (no prompts, email, paths or keys)")
    result = event(task, language, "agent-run", reason == "ok", reason)
    result["agent"] = agent
    result["recorded_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return result


def append_event(item: dict, file: Path = EVENT_FILE) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    # Store only sanitized records and bound local growth.
    if file.exists():
        with file.open(encoding="utf-8") as existing:
            if sum(1 for _ in existing) >= MAX_EVENTS:
                raise ValueError("Event limit reached. Archive or delete local metadata before recording.")
    with file.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(item, separators=(",", ":"), ensure_ascii=True) + "\n")


def load_events(file: Path = EVENT_FILE) -> list[dict]:
    if not file.exists():
        return []
    lines = file.read_text(encoding="utf-8").splitlines()
    if len(lines) > MAX_EVENTS:
        raise ValueError("Event file too large")
    result = []
    for line in lines:
        raw = json.loads(line)
        if not isinstance(raw, dict):
            raise ValueError("Invalid local event")
        clean = make_event(raw["agent"], raw["case_id"], raw["language"],
                           raw["failure_kind"])
        clean["recorded_at"] = raw["recorded_at"] if isinstance(
            raw.get("recorded_at"), str) and len(raw["recorded_at"]) < 40 else ""
        result.append(clean)
    return result


def cluster_events(items: list[dict]) -> dict:
    clusters = cluster_failures(items)
    return {"schema": 1, "privacy": "metadata-only",
            "recorded": len(items), "failed": sum(not x["passed"] for x in items),
            "repeated_clusters": [x for x in clusters if x["occurrences"] > 1],
            "clusters": clusters}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    record = sub.add_parser("record")
    record.add_argument("--agent", required=True)
    record.add_argument("--task", required=True)
    record.add_argument("--language", choices=["rust", "cpp"], required=True)
    record.add_argument("--reason", choices=ALLOWED_REASONS, required=True)
    group = sub.add_parser("clusters")
    group.add_argument("--output", type=Path, default=RUNTIME / "agent-clusters.json")
    args = parser.parse_args(argv)
    try:
        if args.command == "record":
            item = make_event(args.agent, args.task, args.language, args.reason)
            append_event(item)
            print("Recorded metadata-only AI agent outcome locally")
        else:
            report = cluster_events(load_events())
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            print(f"Agent runs: {report['recorded']}, repeated failure clusters: "
                  f"{len(report['repeated_clusters'])}")
        return 0
    except (ValueError, KeyError, OSError, json.JSONDecodeError):
        print("Invalid or unsafe agent event data; nothing transmitted", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
