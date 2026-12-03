#!/usr/bin/env python3
"""Offline, deterministic, privacy-minimal Rust/C++ AI-code regression gate.

No LLM keys, Telegram access, raw prompts, source snippets or compiler logs in
reports. An explicit local opt-in can forward *metadata-only* to Tracely.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "fixtures"
BASELINE = FIXTURES / "cases.json"
PROMOTED = FIXTURES / "promoted.json"
RUNTIME = ROOT / ".runtime"
IDENT = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")
SYNTHETIC = re.compile(r"^[A-Za-z0-9 _+\-.,:;\r\n]*$")
MAX_CASES = 100
MAX_CHECKS = 20


def validate_case(case: dict) -> dict:
    if not isinstance(case, dict) or not IDENT.fullmatch(str(case.get("id", ""))):
        raise ValueError("Invalid fixture case id")
    language = case.get("language")
    if language not in ("rust", "cpp"):
        raise ValueError("Only Rust and C++ fixtures supported")
    name = case.get("source")
    if not isinstance(name, str) or Path(name).is_absolute() or "\\" in name:
        raise ValueError("Unsafe fixture source path")
    path = (FIXTURES / name).resolve()
    if not path.is_relative_to(FIXTURES.resolve()) or path.is_symlink() or not path.is_file():
        raise ValueError("Fixture source must exist under fixtures")
    if path.suffix != (".rs" if language == "rust" else ".cpp"):
        raise ValueError("Fixture source extension does not match language")
    checks = case.get("checks")
    if not isinstance(checks, list) or not (1 <= len(checks) <= MAX_CHECKS):
        raise ValueError("Each fixture needs 1..20 bounded checks")
    seen = set()
    for check in checks:
        if not isinstance(check, dict) or not IDENT.fullmatch(str(check.get("id", ""))):
            raise ValueError("Invalid regression check id")
        if check["id"] in seen:
            raise ValueError("Duplicate regression check id")
        seen.add(check["id"])
        for field in ("stdin", "stdout"):
            text = check.get(field)
            # Known synthetic fixtures only. Do not feed real user prompts,
            # stack traces, message bodies, authentication values or private code.
            if not isinstance(text, str) or len(text) > 256 or not SYNTHETIC.fullmatch(text):
                raise ValueError("Only short synthetic test values are allowed")
        if type(check.get("exit")) is not int or not (0 <= check["exit"] <= 127):
            raise ValueError("Invalid regression exit code")
    return case


def load_manifest(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or data.get("schema") != 1
            or not isinstance(data.get("cases"), list)):
        raise ValueError("Invalid regression manifest version")
    if len(data["cases"]) > MAX_CASES:
        raise ValueError("Too many regression cases")
    return [validate_case(case) for case in data["cases"]]


def load_suite() -> list[dict]:
    base = load_manifest(BASELINE)
    frozen = load_manifest(PROMOTED)
    by_id = {}
    for case in base + frozen:
        if case["id"] in by_id and case != by_id[case["id"]]:
            raise ValueError("Conflicting regression case IDs")
        by_id[case["id"]] = case
    return list(by_id.values())


def signature(language: str, kind: str) -> str:
    return hashlib.sha256(f"{language}:{kind}".encode("ascii")).hexdigest()[:16]


def event(case_id: str, language: str, check_id: str, passed: bool, kind: str) -> dict:
    if not IDENT.fullmatch(case_id) or not IDENT.fullmatch(check_id):
        raise ValueError("Refusing unsanitized trace identity")
    if language not in ("rust", "cpp") or kind not in (
        "ok", "compiler_unavailable", "compile_error", "compile_timeout",
        "run_timeout", "exit_mismatch", "stdout_mismatch",
    ):
        raise ValueError("Refusing non-allowlisted trace label")
    return {"case_id": case_id, "language": language, "check_id": check_id,
            "passed": passed, "failure_kind": kind,
            "signature": signature(language, kind)}


def subprocess_env() -> dict:
    # Never forward OPENAI_API_KEY, TELEGRAM_*, SESSION_SECRET or similar.
    keep = ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "WINDIR",
            "RUSTUP_HOME", "CARGO_HOME", "TMPDIR", "TEMP", "TMP")
    return {k: os.environ[k] for k in keep if k in os.environ}


def execute_case(case: dict) -> list[dict]:
    validate_case(case)
    lang = case["language"]
    compiler = "rustc" if lang == "rust" else "g++"
    if not shutil.which(compiler):
        return [event(case["id"], lang, "compile", False, "compiler_unavailable")]
    source = (FIXTURES / case["source"]).resolve()
    with tempfile.TemporaryDirectory(prefix="dyrak-regression-") as directory:
        output = Path(directory) / ("program.exe" if os.name == "nt" else "program")
        if lang == "rust":
            command = [compiler, "--edition=2021", "-D", "warnings", str(source),
                       "-o", str(output)]
        else:
            command = [compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror",
                       "-pedantic", "-O0", str(source), "-o", str(output)]
        try:
            compile_result = subprocess.run(command, cwd=directory, env=subprocess_env(),
                                            capture_output=True, timeout=30, check=False)
        except subprocess.TimeoutExpired:
            return [event(case["id"], lang, "compile", False, "compile_timeout")]
        if compile_result.returncode:
            # Raw stderr may contain code paths, secrets or generated prompts.
            return [event(case["id"], lang, "compile", False, "compile_error")]
        results = []
        for check in case["checks"]:
            try:
                run = subprocess.run([str(output)], cwd=directory, env=subprocess_env(),
                                     input=check["stdin"], text=True,
                                     capture_output=True, timeout=4, check=False)
            except subprocess.TimeoutExpired:
                results.append(event(case["id"], lang, check["id"], False, "run_timeout"))
                continue
            if run.returncode != check["exit"]:
                kind = "exit_mismatch"
            elif run.stdout != check["stdout"]:
                kind = "stdout_mismatch"
            else:
                kind = "ok"
            results.append(event(case["id"], lang, check["id"], kind == "ok", kind))
        return results


def cluster_failures(results: list[dict]) -> list[dict]:
    groups = defaultdict(list)
    for result in results:
        if not result["passed"]:
            key = (result["language"], result["failure_kind"], result["signature"])
            groups[key].append(result["case_id"] + "/" + result["check_id"])
    return [
        {"language": language, "failure_kind": kind, "signature": digest,
         "occurrences": len(occurrences), "checks": sorted(occurrences)}
        for (language, kind, digest), occurrences in sorted(groups.items())
    ]


def write_report(results: list[dict], path: Path) -> dict:
    report = {
        "schema": 1, "privacy": "metadata-only; no user input or source content",
        "checks": len(results), "passed": sum(x["passed"] for x in results),
        "failed": sum(not x["passed"] for x in results),
        "clusters": cluster_failures(results), "results": results,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


def candidates_from_failures(cases: list[dict], results: list[dict]) -> list[dict]:
    """Generate ready-to-review test candidates from synthetic, curated fixtures only."""
    indexed = {case["id"]: case for case in cases}
    candidates = []
    for failure in results:
        if failure["passed"] or failure["check_id"] == "compile":
            continue
        case = indexed[failure["case_id"]]
        check = next(c for c in case["checks"] if c["id"] == failure["check_id"])
        candidate = {"id": case["id"] + "-" + check["id"], "language": case["language"],
                     "source": case["source"], "checks": [check]}
        candidates.append(validate_case(candidate))
    return candidates


def gate(report_file: Path, candidate_file: Path) -> int:
    cases = load_suite()
    results = [r for case in cases for r in execute_case(case)]
    report = write_report(results, report_file)
    generated = candidates_from_failures(cases, results)
    candidate_file.parent.mkdir(parents=True, exist_ok=True)
    candidate_file.write_text(json.dumps({"schema": 1, "cases": generated},
                                         indent=2) + "\n", encoding="utf-8")
    print(f"Dyrak Rust/C++ regression: {report['passed']}/{report['checks']} passed")
    print(f"Failure clusters: {len(report['clusters'])}. Report: {report_file}")
    if generated:
        print(f"Reviewable regression candidates: {candidate_file}")
    return 0 if report["failed"] == 0 else 1


def promote(candidate_file: Path, selected_id: str) -> int:
    """Human-reviewed promotion; no silent ingestion of raw production traces."""
    if not IDENT.fullmatch(selected_id):
        raise ValueError("Invalid candidate id")
    candidates = load_manifest(candidate_file)
    target = next((x for x in candidates if x["id"] == selected_id), None)
    if target is None:
        raise ValueError("Selected candidate not found")
    frozen = load_manifest(PROMOTED)
    if any(x["id"] == selected_id for x in frozen):
        raise ValueError("Candidate already promoted")
    if len(frozen) >= MAX_CASES:
        raise ValueError("Too many frozen regressions")
    frozen.append(target)
    PROMOTED.write_text(json.dumps({"schema": 1, "cases": frozen}, indent=2) + "\n",
                        encoding="utf-8")
    print(f"Promoted curated regression {selected_id}; review the fixture diff before commit")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("gate", help="Run offline Rust/C++ regression suite")
    run.add_argument("--report", type=Path, default=RUNTIME / "gate-report.json")
    run.add_argument("--candidates", type=Path, default=RUNTIME / "regression-candidates.json")
    freeze = sub.add_parser("promote", help="Human-reviewed fixture promotion")
    freeze.add_argument("--candidates", type=Path, default=RUNTIME / "regression-candidates.json")
    freeze.add_argument("--id", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "gate":
            return gate(args.report, args.candidates)
        return promote(args.candidates, args.id)
    except (ValueError, KeyError, OSError, json.JSONDecodeError) as exc:
        # Do not echo untrusted input or compiler stderr.
        print(f"Regression setup invalid: {type(exc).__name__}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
