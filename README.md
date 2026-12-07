# heap-sleuth

Deterministic primitives for comparing heap-allocation snapshots. The first
increment compares JSON snapshots by allocation site and reports byte/count
deltas, making growth and release visible without labeling either as a leak.

Snapshot format:

The loader requires a string filename and integer line, byte, and count
fields. It rejects numeric strings, fractional values, and booleans rather
than silently converting them.
Duplicate fields within an allocation are rejected because silently taking
the last value can change a site's identity or measured size.

```json
[{"filename":"worker.py","lineno":42,"size_bytes":4096,"count":8}]
```

```bash
PYTHONPATH=src python3 -m heap_sleuth before.json after.json --top 20
PYTHONPATH=src python3 -m heap_sleuth before.json after.json --group-by file
PYTHONPATH=src python3 -m heap_sleuth before.json after.json --minimum-size-bytes 4096
PYTHONPATH=src python3 -m heap_sleuth before.json after.json --minimum-size-bytes 4096 --minimum-count 10 --threshold-mode all
PYTHONPATH=src python3 -m heap_sleuth before.json after.json --size-direction growth --summary
PYTHONPATH=src python3 -m heap_sleuth before.json after.json --count-direction growth --summary
PYTHONPATH=src python3 -m heap_sleuth before.json after.json --filename-contains 'src/cache/' --summary
PYTHONPATH=src python3 -m heap_sleuth before.json after.json --exclude-filename-contains 'generated/' --summary
PYTHONPATH=src python3 -m heap_sleuth before.json after.json --summary
PYTHONPATH=src python3 -m unittest discover -s tests
```

A positive delta is retained growth between two observations, not proof of a
memory leak. Reproduce growth across controlled workloads before drawing that
conclusion.

To capture a real Python process, enable `tracemalloc` in that process and
write snapshots at two comparable points using the library adapter:

```python
import json
import tracemalloc
from dataclasses import asdict
from pathlib import Path
from heap_sleuth import allocations_from_tracemalloc

tracemalloc.start()
# Run the workload, then repeat this capture after the next workload interval.
allocations = allocations_from_tracemalloc(tracemalloc.take_snapshot())
Path("before.json").write_text(
    json.dumps([asdict(item) for item in allocations]), encoding="utf-8"
)
```

`tracemalloc` tracks Python-managed allocations only. Line grouping loses
individual call paths, and captured filenames may contain private local paths;
review snapshot JSON before sharing it. Keep tracing configuration and workload
comparable between captures.

Site-level output can be grouped by filename to reveal modules with distributed
changes. File groups report growth and release bytes separately, along with the
net delta and changed-site counts. Allocation counts are likewise split into
growth and release so count churn cannot disappear behind a small net value.
Files are ranked by gross byte churn, then gross allocation-count churn when
byte churn ties.

`--filename-contains` selects sites by a case-sensitive literal substring of
their filename. It runs before grouping, thresholds, and the optional summary,
so the summary describes only matching sites. It is useful for focusing on a
module; a missing match produces an empty result rather than an error.

`--exclude-filename-contains` removes sites with a case-sensitive literal
substring before grouping and summary. It can suppress known noisy sources;
use it with care because excluded growth will not appear in the results.
When both filename filters are supplied, exclusion is applied to the included
sites.

Optional absolute byte and allocation-count thresholds suppress small deltas;
when both are supplied, a site is retained if it meets either threshold. These
are practical noise filters, not statistical tests or leak classifications.
Use `--threshold-mode all` to require every active threshold; thresholds left
at zero remain disabled rather than rejecting every site.

Use `--size-direction growth` to inspect only sites retaining more bytes, or
`--size-direction release` to inspect sites that released bytes. Direction is
applied before thresholds and summaries. Count-only changes have a zero byte
delta, so they remain visible with the default `any` direction but are excluded
from both byte-direction views.

`--count-direction growth` and `--count-direction release` provide the same
separation for allocation counts, including count-only changes. When byte and
count directions are both selected, a site must match both filters. Opposing
byte and count movement can reflect changing average allocation size; it is a
lead for investigation rather than evidence of a leak or improvement.

Summary mode separates bytes and allocation counts that grew from those that
were released, then reports their net changes. It also counts sites where the
allocation count grew or fell. These site counts can diverge from byte-direction
counts when average allocation size changes. The summary is computed after
optional filters, while `--top` limits only the displayed delta rows. Growth
remains an observation between snapshots, not proof of a leak.
