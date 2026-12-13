"""Per-run KPI table from a PlantGuard trace file (M7.C4). Offline; reads one local JSON-lines file.

Usage (from the project root):
    python scripts/trace_kpis.py runtime/logs/traces.jsonl              # prints the Markdown table
    python scripts/trace_kpis.py TRACE --out DIR                        # also writes DIR/kpis.json and DIR/kpis.md
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from capstone.observability.kpis import read_spans, render_markdown, run_kpis  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("trace", type=Path, help="the JSON-lines trace file")
    parser.add_argument("--out", type=Path, default=None, help="folder for kpis.json and kpis.md")
    args = parser.parse_args(argv)
    if not args.trace.is_file():
        print(f"no trace file at {args.trace.name}", file=sys.stderr)
        return 2
    rows = run_kpis(read_spans(args.trace))
    markdown = render_markdown(rows, source=args.trace.name)
    if args.out is not None:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "kpis.json").write_text(json.dumps({"source": args.trace.name, "runs": rows}, indent=2) + "\n",
                                            encoding="utf-8", newline="\n")
        (args.out / "kpis.md").write_text(markdown, encoding="utf-8", newline="\n")
    print(markdown, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
