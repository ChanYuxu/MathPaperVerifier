"""Disposable, process-group-contained entrypoint for incremental Lean checks."""
from pathlib import Path
import argparse
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from mathpaperverifier.components.incremental import extract
from mathpaperverifier.components.catalogue_transport import pack

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("project", type=Path)
    parser.add_argument("modules", nargs="+")
    parser.add_argument("--receipt-dir", type=Path, required=True)
    parser.add_argument("--module-cache", type=Path, required=True)
    parser.add_argument("--catalogue-dir", type=Path)
    parser.add_argument("--timeout", type=int, required=True)
    parser.add_argument("--inspect", action="append", default=[])
    parser.add_argument("--compare", action="append", nargs=2, default=[])
    parser.add_argument("--compare-not", action="append", nargs=2, default=[])
    parser.add_argument("--expect-distinct", action="append", nargs=2, default=[])
    args = parser.parse_args()
    result = extract(args.project, args.modules, args.receipt_dir, args.timeout, args.inspect,
                     args.compare, args.compare_not, args.module_cache, distinct=args.expect_distinct)
    if args.catalogue_dir:
        sys.stdout.buffer.write(pack(result, args.catalogue_dir) + b"\n")
    else:
        print(json.dumps(result, ensure_ascii=False))
