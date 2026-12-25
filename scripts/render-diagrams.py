#!/usr/bin/env python3
"""Render the checked-in Graphviz sources to GitHub-friendly SVGs."""
import hashlib
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parents[1]
for path in sorted((root / "docs/diagrams").glob("*.dot")):
    target = root / "docs/images/architecture" / (path.stem + ".svg")
    subprocess.run(["dot", "-Tsvg", str(path), "-o", str(target)], check=True)
    content = target.read_text()
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    target.write_text(content.replace("\n", f"\n<!-- Source SHA-256: {digest} -->\n", 1))
    print(target.relative_to(root))
