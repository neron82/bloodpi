#!/usr/bin/env python3
"""Validate the behavioral parity inventory JSON and Markdown summary.

Checks:
- JSON parses; capabilities have required keys, unique ids, valid domains/statuses.
- Dependencies refer to existing capability ids (or empty).
- metadata.counts match the actual capability rows.
- BEHAVIORAL_PARITY_MATRIX.md summary counts and total match the JSON.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "docs"
REQUIRED = [
    "id",
    "domain",
    "omp_source",
    "omp_behavior",
    "blood_expected",
    "invocation",
    "blood_implementation",
    "implementation_status",
    "integration_status",
    "discoverability_status",
    "behavioral_status",
    "verification_method",
    "evidence",
    "intentional_deviation",
    "remaining_work",
    "dependencies",
]


def parse_md_summary(md: str) -> tuple[dict[str, int], dict[str, int], int | None]:
    behavioral: dict[str, int] = {}
    implementation: dict[str, int] = {}
    total: int | None = None
    m = re.search(r"\*\*Total rows:\s*(\d+)\*\*", md)
    if m:
        total = int(m.group(1))
    for title, target in (
        ("By behavioral status", behavioral),
        ("By implementation status", implementation),
    ):
        block = re.search(rf"### {re.escape(title)}\n(.*?)(?:\n### |\n---|\Z)", md, re.S)
        if not block:
            continue
        for row in re.finditer(r"^\|\s*([^|]+?)\s*\|\s*(\d+)\s*\|$", block.group(1), re.M):
            status, count = row.group(1).strip(), int(row.group(2))
            if status not in ("Status", "---") and not status.startswith("-"):
                target[status] = count
    return behavioral, implementation, total


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT
    json_path = root / "BEHAVIORAL_PARITY_MATRIX.json"
    md_path = root / "BEHAVIORAL_PARITY_MATRIX.md"
    data = json.loads(json_path.read_text(encoding="utf-8"))
    md = md_path.read_text(encoding="utf-8")
    errors: list[str] = []
    meta = data.get("metadata", {})
    vocab = set(meta.get("status_vocabulary", []))
    domain_map = set(meta.get("domain_map", {}).keys())
    caps = data.get("capabilities", [])
    if not isinstance(caps, list) or not caps:
        print("FAIL: capabilities must be a non-empty list")
        return 1
    ids = [c.get("id") for c in caps]
    if len(ids) != len(set(ids)):
        errors.append("duplicate capability ids found")
    id_set = set(ids)
    for c in caps:
        cid = c.get("id", "<missing-id>")
        for key in REQUIRED:
            if key not in c:
                errors.append(f"{cid}: missing field {key}")
        if c.get("domain") not in domain_map:
            errors.append(f"{cid}: invalid domain {c.get('domain')!r}")
        for field in ("implementation_status", "integration_status", "discoverability_status", "behavioral_status"):
            status = c.get(field)
            if status not in vocab:
                errors.append(f"{cid}: {field} uses unknown status {status!r}")
        if not isinstance(c.get("intentional_deviation"), bool):
            errors.append(f"{cid}: intentional_deviation must be a boolean")
        dep = str(c.get("dependencies", "")).strip()
        if dep:
            # dependencies can be comma/space separated; allow prose references
            for token in re.split(r"[\s,]+", dep):
                if token and token in id_set:
                    continue
                if token and "." in token and token not in id_set:
                    errors.append(f"{cid}: dependency token {token!r} is not a capability id")
    actual_behavioral = Counter(c["behavioral_status"] for c in caps)
    actual_impl = Counter(c["implementation_status"] for c in caps)
    counts = meta.get("counts", {})
    if counts.get("total_rows") != len(caps):
        errors.append(f"metadata total_rows={counts.get('total_rows')} != {len(caps)}")
    declared_behavioral = {k: v for k, v in counts.get("by_behavioral_status", {}).items() if v}
    declared_impl = {k: v for k, v in counts.get("by_implementation_status", {}).items() if v}
    if declared_behavioral != dict(actual_behavioral):
        errors.append(f"metadata by_behavioral_status mismatch: declared={declared_behavioral} actual={dict(actual_behavioral)}")
    if declared_impl != dict(actual_impl):
        errors.append(f"metadata by_implementation_status mismatch: declared={declared_impl} actual={dict(actual_impl)}")
    md_behavioral, md_impl, md_total = parse_md_summary(md)
    if md_total is not None and md_total != len(caps):
        errors.append(f"markdown total rows={md_total} != {len(caps)}")
    if md_behavioral != dict(actual_behavioral):
        errors.append(f"markdown by behavioral status mismatch: markdown={md_behavioral} actual={dict(actual_behavioral)}")
    if md_impl != dict(actual_impl):
        errors.append(f"markdown by implementation status mismatch: markdown={md_impl} actual={dict(actual_impl)}")
    # Every capability ID should appear in the markdown inventory table.
    for cid in ids:
        if f"| {cid} |" not in md:
            errors.append(f"{cid}: missing from markdown inventory table")
    if errors:
        for err in errors:
            print(f"FAIL: {err}")
        print(f"parity integrity: {len(errors)} problem(s)")
        return 1
    print(f"ok: {len(caps)} capability rows; behavioral={dict(sorted(actual_behavioral.items()))}; implementation={dict(sorted(actual_impl.items()))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
