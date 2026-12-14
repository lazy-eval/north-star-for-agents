#!/usr/bin/env python3
"""Review a warehouse change against the north star.

Reads north_star.yaml and the dbt-style schema.yml files under models/, looks at what changed,
and gives one verdict:

  APPROVE  every rule passes and the change is small: the check can clear it on its own
  HUMAN    nothing is broken, but a person must sign off (finance, the north star itself, size, stop rule)
  BLOCK    an invariant or a non-goal is violated: fix the change, don't ask for an exception

Usage:
  python review/check.py --base origin/main        # compare the working tree with a git ref
  python review/check.py --files models/core/fct_orders.sql --lines 12   # no git needed

Exit code: 0 for APPROVE or HUMAN, 2 for BLOCK. The verdict is printed, and written to
$GITHUB_OUTPUT and $GITHUB_STEP_SUMMARY when those are set.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ORDER = {"APPROVE": 0, "HUMAN": 1, "BLOCK": 2}


@dataclass
class Finding:
    level: str  # HUMAN or BLOCK
    rule: str
    message: str


@dataclass
class Result:
    verdict: str = "APPROVE"
    findings: list[Finding] = field(default_factory=list)
    changed_files: list[str] = field(default_factory=list)
    changed_models: list[str] = field(default_factory=list)
    changed_lines: int = 0

    def add(self, level: str, rule: str, message: str) -> None:
        self.findings.append(Finding(level, rule, message))
        if ORDER[level] > ORDER[self.verdict]:
            self.verdict = level


# ---------------------------------------------------------------- loading

def load_models(root: Path) -> dict[str, dict]:
    """Every model defined in models/**/schema.yml, by name, with the file it lives in."""
    models = {}
    for path in sorted((root / "models").rglob("schema.yml")):
        for m in (yaml.safe_load(path.read_text()) or {}).get("models", []) or []:
            models[m["name"]] = {**m, "_file": path.relative_to(root).as_posix()}
    return models


def models_in_text(text: str | None) -> dict[str, dict]:
    if not text:
        return {}
    return {m["name"]: m for m in (yaml.safe_load(text) or {}).get("models", []) or []}


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout


def git_changes(root: Path, base: str) -> tuple[dict[str, int], dict[str, str | None]]:
    """Changed paths with added+removed line counts, and each changed schema.yml as it was at base."""
    lines: dict[str, int] = {}
    for row in git(root, "diff", "--numstat", base).splitlines():
        added, removed, path = row.split("\t", 2)
        lines[path] = (int(added) if added.isdigit() else 0) + (int(removed) if removed.isdigit() else 0)
    for path in git(root, "ls-files", "--others", "--exclude-standard").splitlines():
        lines[path] = sum(1 for _ in (root / path).open(errors="ignore"))
    old = {}
    for path in lines:
        if path.endswith("schema.yml"):
            try:
                old[path] = git(root, "show", f"{base}:{path}")
            except subprocess.CalledProcessError:
                old[path] = None  # new file
    return lines, old


# ---------------------------------------------------------------- rules

def matches(path: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(path, p) for p in patterns)


def has_pii(column: dict) -> bool:
    return "pii" in (column.get("tags") or []) or bool((column.get("meta") or {}).get("pii"))


def changed_model_names(root: Path, changes: dict[str, int], old_schemas: dict[str, str | None] | None,
                        models: dict[str, dict]) -> list[str]:
    names = set()
    for path in changes:
        if path.startswith("models/") and path.endswith(".sql"):
            names.add(Path(path).stem)
        elif path.startswith("models/") and path.endswith("schema.yml"):
            now = {n: m for n, m in models.items() if m["_file"] == path}
            if old_schemas is None or path not in old_schemas:  # no git history: count every model in the file
                names.update(now)
                continue
            before = models_in_text(old_schemas[path])
            for n, m in now.items():
                m = {k: v for k, v in m.items() if k != "_file"}
                if before.get(n) != m:
                    names.add(n)
    return sorted(names)


def evaluate(root: Path, changes: dict[str, int], old_schemas: dict[str, str | None] | None = None) -> Result:
    star = yaml.safe_load((root / "north_star.yaml").read_text())
    models = load_models(root)
    r = Result(changed_files=sorted(changes), changed_lines=sum(changes.values()))
    r.changed_models = changed_model_names(root, changes, old_schemas, models)

    # Non-goals: out of scope this quarter.
    for ng in star.get("non_goals", []):
        for path in changes:
            if matches(path, ng.get("paths", [])):
                r.add("BLOCK", "non_goal", f"`{path}`: {ng['reason']}")
            elif ng.get("keywords") and (root / path).is_file() and path.endswith((".sql", ".yml")):
                text = (root / path).read_text(errors="ignore").lower()
                hit = [k for k in ng["keywords"] if k.lower() in text]
                if hit:
                    r.add("BLOCK", "non_goal", f"`{path}` mentions {', '.join(hit)}: {ng['reason']}")

    # Trustworthy and invariants, for every model this change touches.
    trust = star.get("trustworthy", {})
    pii_ok = set((star.get("invariants", {}).get("pii") or {}).get("allowed_schemas", []))
    for name in r.changed_models:
        m = models.get(name)
        if m is None:
            if any((root / "models").rglob(f"{name}.sql")):
                r.add("BLOCK", "trustworthy", f"`{name}` has no entry in any schema.yml, so it has no owner, contract or tests.")
            continue
        config = m.get("config") or {}
        cols = m.get("columns") or []
        if trust.get("require_owner") and not (m.get("meta") or {}).get("owner"):
            r.add("BLOCK", "trustworthy", f"`{name}` names no owner (meta.owner).")
        if trust.get("require_contract") and not (config.get("contract") or {}).get("enforced"):
            r.add("BLOCK", "trustworthy", f"`{name}` does not enforce its contract (config.contract.enforced).")
        need = trust.get("key_tests") or []
        if need:
            have = set((cols[0].get("data_tests") or cols[0].get("tests") or []) if cols else [])
            missing = [t for t in need if t not in have]
            if missing:
                key = cols[0]["name"] if cols else "(no columns)"
                r.add("BLOCK", "trustworthy", f"`{name}` key column `{key}` is missing tests: {', '.join(missing)}.")
        if pii_ok:
            schema = config.get("schema")
            for c in cols:
                if has_pii(c) and schema not in pii_ok:
                    r.add("BLOCK", "invariant_pii",
                          f"`{name}.{c['name']}` is personal data in schema `{schema}`; it may only live in {', '.join(sorted(pii_ok))}.")

    # Review rules: what needs a person.
    review = star.get("review", {})
    for rule in review.get("needs_human", []):
        hit = [p for p in changes if matches(p, rule.get("paths", []))]
        if hit:
            r.add("HUMAN", "needs_human", f"{', '.join(f'`{p}`' for p in hit)}: {rule['reason']}")
    auto = review.get("auto_approve", {})
    if len(changes) > auto.get("max_changed_files", 10**9):
        r.add("HUMAN", "size", f"{len(changes)} files changed; the check clears at most {auto['max_changed_files']} on its own.")
    if r.changed_lines > auto.get("max_changed_lines", 10**9):
        r.add("HUMAN", "size", f"{r.changed_lines} lines changed; the check clears at most {auto['max_changed_lines']} on its own.")

    # Stop rule: a fix that spreads too wide is a redesign.
    stop = star.get("stop", {})
    if len(r.changed_models) > stop.get("max_models_per_change", 10**9):
        r.add("HUMAN", "stop", f"{len(r.changed_models)} models changed. {stop['reason']}")
    return r


# ---------------------------------------------------------------- output

def report(r: Result) -> str:
    head = {"APPROVE": "APPROVE: the check can clear this change on its own.",
            "HUMAN": "HUMAN: nothing is broken, but a person must sign this off.",
            "BLOCK": "BLOCK: this change breaks the north star. Fix it; don't ask for an exception."}[r.verdict]
    out = [f"## North star review: {r.verdict}", "", head, "",
           f"{len(r.changed_files)} files, {r.changed_lines} lines, models: {', '.join(r.changed_models) or 'none'}"]
    if r.findings:
        out += [""] + [f"- **{f.level}** ({f.rule}): {f.message}" for f in r.findings]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=".", help="repository root (default: current folder)")
    ap.add_argument("--base", help="git ref to compare the working tree with, e.g. origin/main")
    ap.add_argument("--files", nargs="*", help="changed files, when not using git")
    ap.add_argument("--lines", type=int, default=0, help="changed lines in total, with --files")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve()

    if a.files:
        per = a.lines // max(len(a.files), 1)
        changes, old = {f: per for f in a.files}, None
        if a.lines:
            changes[a.files[0]] += a.lines - per * len(a.files)
    elif a.base:
        changes, old = git_changes(root, a.base)
    else:
        ap.error("give --base REF or --files ...")

    r = evaluate(root, changes, old)
    text = report(r)
    if a.json:
        print(json.dumps({"verdict": r.verdict, "changed_models": r.changed_models,
                          "findings": [f.__dict__ for f in r.findings]}, indent=2))
    else:
        print(text, end="")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as fh:
            fh.write(text)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
            fh.write(f"verdict={r.verdict}\n")
    return 2 if r.verdict == "BLOCK" else 0


if __name__ == "__main__":
    sys.exit(main())
