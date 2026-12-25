#!/usr/bin/env python3
"""Generate reviewable ER DOT sources and the exact ORM FK inventory, offline."""

import argparse
from collections import defaultdict
from pathlib import Path

from dataguard.models import Base

ROOT = Path(__file__).resolve().parents[1]
GROUPS = {
    "er-ingestion": ("Ingestion and validation", (
        "workspaces", "suppliers", "datasets", "contract_versions", "submissions",
        "ingestion_batches", "normalized_records", "validation_runs",
        "validation_summaries", "issues", "snapshots",
    )),
    "er-history": ("Review, provenance and accepted history", (
        "datasets", "submissions", "normalized_records", "validation_runs",
        "comparison_runs", "comparison_records", "comparison_changes",
        "approvals", "snapshots", "snapshot_records", "dataset_heads",
    )),
    "er-access-jobs": ("Access, audit and durable processing", (
        "accounts", "auth_sessions", "workspaces", "workspace_members",
        "workspace_invitations", "audit_events", "suppliers", "datasets",
        "contract_versions", "submissions", "job_schedules", "processing_jobs",
        "processing_nodes",
    )),
}


def links(table):
    result = []
    for fk in table.foreign_key_constraints:
        result.append((tuple(e.parent.name for e in fk.elements),
                       fk.referred_table.name,
                       tuple(e.column.name for e in fk.elements)))
    return sorted(result)


def generate():
    tables = Base.metadata.tables
    covered = {name for _, names in GROUPS.values() for name in names}
    assert covered == set(tables), "Update diagram groups for schema changes"
    outputs = {}
    doc = [
        "# Database model", "",
        f"Generated from the SQLAlchemy ORM: **{len(tables)} tables**. Alembic migrations",
        "remain the authoritative deployed schema history.", "",
        "Arrows run from referencing (child) tables to referenced (parent) tables.",
        "Each box lists its primary key; multiple foreign keys to the same table are",
        "combined and counted per edge. Cross-group references are listed in the",
        "complete inventory below; the diagrams are not an exhaustive column listing.",
        "Composite foreign keys are shown as ordered column tuples in the inventory.",
        "Nullability, CHECK constraints, unique indexes, and migration-only triggers",
        "must be reviewed in the source and migrations, not inferred from these views.",
        "",
    ]
    for slug, (title, names) in GROUPS.items():
        lines = [
            "digraph ER {",
            '  graph [rankdir=TB, bgcolor="#ffffff", pad=0.28, nodesep=0.35, ranksep=0.55, fontname="Arial", fontsize=20, fontcolor="#12323b", labelloc=t, label="RowTrellis  |  ' + title + '"];',
            '  node [shape=record, style="rounded,filled", color="#99bdb8", fillcolor="#eaf6f3", fontname="Arial", fontsize=12, fontcolor="#12323b", margin="0.14,0.10"];',
            '  edge [color="#507e83", arrowsize=0.7, fontname="Arial", fontsize=10];',
        ]
        for name in names:
            pk = ", ".join(c.name for c in tables[name].primary_key.columns)
            lines.append(f'  {name} [label="{{{name}|PK: {pk}}}"];')
        for name in names:
            parents = defaultdict(int)
            for _, target, _ in links(tables[name]):
                if target in names:
                    parents[target] += 1
            for target, count in sorted(parents.items()):
                label = f' [label="{count} FKs"]' if count > 1 else ""
                lines.append(f"  {name} -> {target}{label};")
        lines.append("}")
        outputs[f"docs/diagrams/{slug}.dot"] = "\n".join(lines) + "\n"
        doc.extend([f"## {title}", "", f"![{title} ER diagram](images/architecture/{slug}.svg)", ""])
    doc.extend(["## Complete foreign key inventory", "",
                "| Table (primary key) | Foreign key → referenced columns |",
                "| --- | --- |"])
    for name, table in sorted(tables.items()):
        pk = ", ".join(c.name for c in table.primary_key.columns)
        refs = [f"`({', '.join(src)})` → `{target}({', '.join(cols)})`"
                for src, target, cols in links(table)]
        doc.append(f"| `{name} ({pk})` | " + ("; ".join(refs) or "—") + " |")
    doc.extend(["", "## Regenerate", "", "From the repository root:", "", "```sh",
                "(cd backend && uv run --locked python ../scripts/generate-data-model.py)",
                "python3 scripts/render-diagrams.py",
                "```", "", "Use `--check` on the generator in CI to detect schema drift.", ""])
    outputs["docs/data-model.md"] = "\n".join(doc)
    return outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    for relative, content in generate().items():
        path = ROOT / relative
        if args.check:
            if not path.exists() or path.read_text() != content:
                raise SystemExit(f"Stale generated file: {relative}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
    print("ORM data model verified" if args.check else "ORM data model generated")


if __name__ == "__main__":
    main()
