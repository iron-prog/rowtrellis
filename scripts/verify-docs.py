#!/usr/bin/env python3
"""Check documentation assets, Mermaid-independent diagrams, release gallery."""

import argparse
import hashlib
import re
import xml.etree.ElementTree as ET
from urllib.parse import unquote, urlsplit

from docs_assets import ASSETS, BEGIN, CAPTURES, END, PENDING, READY, ROOT, gallery, manifest_json

DOCS = ("README.md", "docs/architecture.md", "docs/data-model.md",
        "docs/workflow.md", "docs/production.md", "docs/developer-guide.md",
        "docs/screenshots.md", "docs/capture-screenshots.md")
DIAGRAMS = {"system", "workflow", "deployment", "er-ingestion",
            "er-history", "er-access-jobs"}


def verify(root=ROOT, release=False):
    # Validate local references in the new/updated documentation, ignoring
    # fenced shell/code blocks, URL fragments and external URLs.
    for relative in DOCS:
        path = root / relative
        content = re.sub(r"(?ms)^\s*```[^\n]*\n.*?^\s*```[^\n]*$", "", path.read_text())
        references = re.findall(r"\]\(([^\s)]+)\)", content)
        references += re.findall(r'(?:src|href)="([^"]+)"', content)
        for reference in references:
            parsed = urlsplit(reference)
            if parsed.scheme or parsed.netloc or not parsed.path:
                continue
            destination = (path.parent / unquote(parsed.path)).resolve()
            if not destination.is_relative_to(root.resolve()) or not destination.exists():
                raise ValueError(f"Broken local link in {relative}: {reference}")
    dots = root / "docs/diagrams"
    images = root / "docs/images/architecture"
    if {p.stem for p in dots.glob("*.dot")} != DIAGRAMS or {p.stem for p in images.glob("*.svg")} != DIAGRAMS:
        raise ValueError("Missing or unexpected diagram sources/renders")
    for path in images.glob("*.svg"):
        svg = ET.parse(path).getroot()
        if svg.tag != "{http://www.w3.org/2000/svg}svg" or not svg.get("viewBox"):
            raise ValueError(f"Invalid SVG {path.name}")
        # Verify the Graphviz render includes every node and directed edge.
        dot = dots / (path.stem + ".dot")
        digest = hashlib.sha256(dot.read_bytes()).hexdigest()
        if f"<!-- Source SHA-256: {digest} -->" not in path.read_text():
            raise ValueError(f"Stale diagram render: {path.name}")
        source = dot.read_text()
        expected_nodes = set(re.findall(r"(?m)^\s*(\w+)\s+\[(?:shape=|label=)", source)) - {"node", "edge", "graph"}
        rendered_nodes = {group.findtext("{*}title") for group in svg.findall(".//{*}g") if group.get("class") == "node"}
        if not expected_nodes <= rendered_nodes:
            raise ValueError(f"Missing rendered nodes in {path.name}")
        expected_edges = set(re.findall(r"\b(\w+)\s*->\s*(\w+)", source))
        rendered_edges = {group.findtext("{*}title") for group in svg.findall(".//{*}g") if group.get("class") == "edge"}
        if any(f"{a}->{b}" not in rendered_edges for a, b in expected_edges):
            raise ValueError(f"Missing rendered edges in {path.name}")
    readme = (root / "README.md").read_text()
    if readme.count(BEGIN) != 1 or readme.count(END) != 1:
        raise ValueError("Missing or duplicate README screenshot markers")
    body = readme.split(BEGIN, 1)[1].split(END, 1)[0].strip()
    target = root / ASSETS
    if body == PENDING:
        if target.exists() and any(target.iterdir()):
            raise ValueError("Unexpected screenshot artifacts in pending state")
        if release:
            raise ValueError("Release blocked: capture the real screenshots first")
        return "Documentation verified; screenshots pending (not release-ready)"
    if body != READY:
        raise ValueError("README screenshot block is not generated")
    if {p.name for p in target.iterdir()} != {"manifest.json", *(file for _, file, _, _ in CAPTURES)}:
        raise ValueError("Screenshot asset set mismatch")
    if (target / "manifest.json").read_text() != manifest_json(target):
        raise ValueError("Screenshot manifest mismatch")
    if (root / "docs/screenshots.md").read_text() != gallery():
        raise ValueError("Screenshot gallery differs from generated content")
    return "Documentation and real-capture asset integrity verified"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", action="store_true")
    args = parser.parse_args()
    try:
        print(verify(release=args.release))
    except (OSError, ValueError, ET.ParseError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
