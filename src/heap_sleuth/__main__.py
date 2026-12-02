import argparse
from dataclasses import asdict
import json
from pathlib import Path

from .snapshots import (
    Allocation,
    compare_snapshots,
    filter_deltas,
    group_deltas_by_file,
    summarize_deltas,
)


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields: dict[str, object] = {}
    for name, value in pairs:
        if name in fields:
            raise ValueError(f"duplicate field {name!r}")
        fields[name] = value
    return fields


def load_snapshot(path: Path) -> list[Allocation]:
    payload = json.loads(
        path.read_text(encoding="utf-8"), object_pairs_hook=_unique_fields
    )
    if not isinstance(payload, list):
        raise ValueError("snapshot root must be a list")
    allocations: list[Allocation] = []
    for index, item in enumerate(payload):
        if not isinstance(item, dict):
            raise ValueError(f"allocation {index} must be an object")
        if not isinstance(item.get("filename"), str) or any(
            type(item.get(field)) is not int
            for field in ("lineno", "size_bytes", "count")
        ):
            raise ValueError(f"allocation {index} has invalid field types")
        allocations.append(
            Allocation(item["filename"], item["lineno"], item["size_bytes"], item["count"])
        )
    return allocations


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare heap allocation snapshots")
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--top", type=int, default=20)
    parser.add_argument("--group-by", choices=("site", "file"), default="site")
    parser.add_argument("--minimum-size-bytes", type=int, default=0)
    parser.add_argument("--minimum-count", type=int, default=0)
    parser.add_argument(
        "--filename-contains",
        help="include only allocation sites whose filename contains this literal text",
    )
    parser.add_argument(
        "--exclude-filename-contains",
        help="exclude allocation sites whose filename contains this literal text",
    )
    parser.add_argument(
        "--threshold-mode",
        choices=("any", "all"),
        default="any",
        help="require any or all active minimum thresholds",
    )
    parser.add_argument(
        "--size-direction",
        choices=("any", "growth", "release"),
        default="any",
        help="include all byte deltas, retained growth, or released bytes",
    )
    parser.add_argument(
        "--count-direction",
        choices=("any", "growth", "release"),
        default="any",
        help="include all count deltas, allocation growth, or release",
    )
    parser.add_argument("--summary", action="store_true")
    args = parser.parse_args()
    if args.top < 1:
        parser.error("--top must be positive")
    deltas = filter_deltas(
        compare_snapshots(load_snapshot(args.before), load_snapshot(args.after)),
        minimum_size_bytes=args.minimum_size_bytes,
        minimum_count=args.minimum_count,
        threshold_mode=args.threshold_mode,
        size_direction=args.size_direction,
        count_direction=args.count_direction,
        filename_contains=args.filename_contains,
        exclude_filename_contains=args.exclude_filename_contains,
    )
    results = group_deltas_by_file(deltas) if args.group_by == "file" else deltas
    visible = [asdict(item) for item in results[: args.top]]
    payload = (
        {"summary": asdict(summarize_deltas(deltas)), "deltas": visible}
        if args.summary
        else visible
    )
    print(json.dumps(payload, indent=2))


if __name__ == "__main__":
    main()
