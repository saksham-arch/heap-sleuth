import unittest
from dataclasses import asdict
from json import dumps
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock

from heap_sleuth.__main__ import load_snapshot

from heap_sleuth import (
    Allocation,
    AllocationDelta,
    allocations_from_tracemalloc,
    compare_snapshots,
    filter_deltas,
    group_deltas_by_file,
    summarize_deltas,
)


class SnapshotTests(unittest.TestCase):
    def test_tracemalloc_statistics_round_trip_through_snapshot_json(self) -> None:
        source = Mock()
        source.statistics.return_value = [
            SimpleNamespace(
                traceback=[SimpleNamespace(filename="worker.py", lineno=42)],
                size=4096,
                count=8,
            )
        ]
        allocations = allocations_from_tracemalloc(source)
        source.statistics.assert_called_once_with("lineno")

        with TemporaryDirectory() as directory:
            path = Path(directory) / "snapshot.json"
            path.write_text(
                dumps([asdict(item) for item in allocations]), encoding="utf-8"
            )
            self.assertEqual(
                load_snapshot(path), [Allocation("worker.py", 42, 4096, 8)]
            )

    def test_loader_rejects_duplicate_allocation_fields(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "snapshot.json"
            path.write_text(
                '[{"filename":"a.py","lineno":1,"size_bytes":10,'
                '"size_bytes":100,"count":1}]',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "duplicate field 'size_bytes'"):
                load_snapshot(path)

    def test_loader_rejects_coerced_allocation_fields(self) -> None:
        invalid = [
            '[{"filename":7,"lineno":1,"size_bytes":10,"count":1}]',
            '[{"filename":"a.py","lineno":1.5,"size_bytes":10,"count":1}]',
            '[{"filename":"a.py","lineno":1,"size_bytes":"10","count":1}]',
            '[{"filename":"a.py","lineno":1,"size_bytes":10,"count":true}]',
            '[null]',
        ]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "snapshot.json"
            for payload in invalid:
                with self.subTest(payload=payload):
                    path.write_text(payload, encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "allocation 0"):
                        load_snapshot(path)

    def test_reports_growth_release_and_new_sites(self) -> None:
        before = [Allocation("a.py", 10, 100, 2), Allocation("b.py", 5, 50, 1)]
        after = [Allocation("a.py", 10, 140, 3), Allocation("c.py", 7, 200, 4)]
        deltas = compare_snapshots(before, after)
        self.assertEqual(
            [(item.filename, item.size_delta_bytes) for item in deltas],
            [("c.py", 200), ("b.py", -50), ("a.py", 40)],
        )

    def test_merges_duplicate_sites(self) -> None:
        after = [Allocation("a.py", 1, 10, 1), Allocation("a.py", 1, 20, 2)]
        self.assertEqual(compare_snapshots([], after)[0].size_delta_bytes, 30)

    def test_omits_unchanged_sites(self) -> None:
        snapshot = [Allocation("a.py", 1, 10, 1)]
        self.assertEqual(compare_snapshots(snapshot, snapshot), [])

    def test_validates_allocations(self) -> None:
        with self.assertRaises(ValueError):
            Allocation("", 1, 0, 0)

    def test_groups_site_deltas_by_file(self) -> None:
        before = [Allocation("a.py", 1, 10, 1), Allocation("a.py", 2, 30, 3)]
        after = [Allocation("a.py", 1, 20, 2), Allocation("a.py", 2, 10, 1)]
        grouped = group_deltas_by_file(compare_snapshots(before, after))
        self.assertEqual(len(grouped), 1)
        self.assertEqual(grouped[0].changed_sites, 2)
        self.assertEqual(grouped[0].size_growth_sites, 1)
        self.assertEqual(grouped[0].size_release_sites, 1)
        self.assertEqual(grouped[0].bytes_grown, 10)
        self.assertEqual(grouped[0].bytes_released, 20)
        self.assertEqual(grouped[0].size_delta_bytes, -10)
        self.assertEqual(grouped[0].allocations_grown, 1)
        self.assertEqual(grouped[0].allocations_released, 2)
        self.assertEqual(grouped[0].count_delta, -1)

    def test_file_ranking_uses_gross_churn_instead_of_net_change(self) -> None:
        deltas = compare_snapshots(
            [
                Allocation("churn.py", 1, 100, 1),
                Allocation("churn.py", 2, 10, 1),
            ],
            [
                Allocation("churn.py", 1, 10, 1),
                Allocation("churn.py", 2, 100, 1),
                Allocation("net.py", 1, 20, 1),
            ],
        )

        churn, net = group_deltas_by_file(deltas)

        self.assertEqual(churn.filename, "churn.py")
        self.assertEqual(churn.bytes_grown, 90)
        self.assertEqual(churn.bytes_released, 90)
        self.assertEqual(churn.size_delta_bytes, 0)
        self.assertEqual(net.filename, "net.py")

    def test_file_ranking_uses_count_churn_when_byte_churn_ties(self) -> None:
        grouped = group_deltas_by_file(
            [
                AllocationDelta("quiet.py", 1, 0, 1),
                AllocationDelta("busy.py", 1, 0, 4),
                AllocationDelta("busy.py", 2, 0, -3),
            ]
        )

        self.assertEqual(
            [item.filename for item in grouped],
            ["busy.py", "quiet.py"],
        )
        self.assertEqual(grouped[0].allocations_grown, 4)
        self.assertEqual(grouped[0].allocations_released, 3)
        self.assertEqual(grouped[0].count_delta, 1)

    def test_filters_small_allocation_noise(self) -> None:
        deltas = compare_snapshots(
            [],
            [
                Allocation("large.py", 1, 4096, 2),
                Allocation("many.py", 2, 128, 20),
                Allocation("small.py", 3, 64, 1),
            ],
        )
        filtered = filter_deltas(
            deltas, minimum_size_bytes=1024, minimum_count=10
        )
        self.assertEqual({item.filename for item in filtered}, {"large.py", "many.py"})

    def test_filters_sites_by_literal_filename_before_summary(self) -> None:
        deltas = [
            AllocationDelta("src/cache/store.py", 1, 100, 2),
            AllocationDelta("src/api/handler.py", 2, -50, -1),
            AllocationDelta("tests/cache_test.py", 3, 20, 1),
        ]

        selected = filter_deltas(deltas, filename_contains="src/cache/")

        self.assertEqual([item.filename for item in selected], ["src/cache/store.py"])
        self.assertEqual(summarize_deltas(selected).net_size_delta_bytes, 100)
        self.assertEqual(group_deltas_by_file(selected)[0].filename, "src/cache/store.py")

    def test_rejects_empty_filename_filter(self) -> None:
        with self.assertRaises(ValueError):
            filter_deltas([], filename_contains="")

    def test_excludes_noisy_filenames_before_grouping_and_summary(self) -> None:
        deltas = [
            AllocationDelta("src/cache/store.py", 1, 100, 2),
            AllocationDelta("src/cache/generated.py", 2, 900, 3),
            AllocationDelta("tests/cache_test.py", 3, 20, 1),
        ]
        selected = filter_deltas(
            deltas,
            filename_contains="src/cache/",
            exclude_filename_contains="generated",
        )

        self.assertEqual([item.filename for item in selected], ["src/cache/store.py"])
        self.assertEqual(summarize_deltas(selected).net_size_delta_bytes, 100)
        self.assertEqual(group_deltas_by_file(selected)[0].filename, "src/cache/store.py")

    def test_rejects_empty_exclusion_filter(self) -> None:
        with self.assertRaises(ValueError):
            filter_deltas([], exclude_filename_contains="")

    def test_can_require_all_active_noise_thresholds(self) -> None:
        deltas = compare_snapshots(
            [],
            [
                Allocation("large.py", 1, 4096, 2),
                Allocation("many.py", 2, 128, 20),
                Allocation("both.py", 3, 4096, 20),
            ],
        )

        filtered = filter_deltas(
            deltas,
            minimum_size_bytes=1024,
            minimum_count=10,
            threshold_mode="all",
        )

        self.assertEqual([item.filename for item in filtered], ["both.py"])

    def test_all_mode_uses_only_active_thresholds(self) -> None:
        deltas = [AllocationDelta("large.py", 1, 4096, 1)]
        self.assertEqual(
            filter_deltas(
                deltas,
                minimum_size_bytes=1024,
                threshold_mode="all",
            ),
            deltas,
        )

    def test_filters_by_byte_delta_direction(self) -> None:
        deltas = [
            AllocationDelta("grow.py", 1, 2048, 2),
            AllocationDelta("release.py", 2, -1024, -1),
            AllocationDelta("count-only.py", 3, 0, 4),
        ]

        growth = filter_deltas(deltas, size_direction="growth")
        release = filter_deltas(deltas, size_direction="release")

        self.assertEqual([item.filename for item in growth], ["grow.py"])
        self.assertEqual([item.filename for item in release], ["release.py"])

    def test_applies_direction_before_noise_thresholds(self) -> None:
        deltas = [
            AllocationDelta("small-growth.py", 1, 100, 20),
            AllocationDelta("large-release.py", 2, -4096, -2),
        ]

        filtered = filter_deltas(
            deltas,
            minimum_size_bytes=1024,
            minimum_count=10,
            size_direction="growth",
        )

        self.assertEqual([item.filename for item in filtered], ["small-growth.py"])

    def test_filters_by_allocation_count_direction(self) -> None:
        deltas = [
            AllocationDelta("grow.py", 1, 0, 4),
            AllocationDelta("release.py", 2, 0, -3),
            AllocationDelta("bytes-only.py", 3, 1024, 0),
        ]

        growth = filter_deltas(deltas, count_direction="growth")
        release = filter_deltas(deltas, count_direction="release")

        self.assertEqual([item.filename for item in growth], ["grow.py"])
        self.assertEqual([item.filename for item in release], ["release.py"])

    def test_combines_byte_and_count_direction_filters(self) -> None:
        deltas = [
            AllocationDelta("mixed.py", 1, 2048, -2),
            AllocationDelta("all-growth.py", 2, 1024, 3),
        ]

        filtered = filter_deltas(
            deltas,
            size_direction="growth",
            count_direction="release",
        )

        self.assertEqual([item.filename for item in filtered], ["mixed.py"])

    def test_validates_delta_thresholds(self) -> None:
        with self.assertRaises(ValueError):
            filter_deltas([], minimum_size_bytes=-1)
        with self.assertRaises(ValueError):
            filter_deltas([], threshold_mode="neither")
        with self.assertRaises(ValueError):
            filter_deltas([], size_direction="flat")
        with self.assertRaises(ValueError):
            filter_deltas([], count_direction="flat")

    def test_summarizes_growth_release_and_net_change(self) -> None:
        deltas = compare_snapshots(
            [Allocation("old.py", 1, 100, 4), Allocation("mixed.py", 2, 50, 2)],
            [Allocation("new.py", 1, 180, 3), Allocation("mixed.py", 2, 80, 1)],
        )
        summary = summarize_deltas(deltas)
        self.assertEqual(summary.changed_sites, 3)
        self.assertEqual(summary.size_growth_sites, 2)
        self.assertEqual(summary.size_release_sites, 1)
        self.assertEqual(summary.count_growth_sites, 1)
        self.assertEqual(summary.count_release_sites, 2)
        self.assertEqual(summary.bytes_grown, 210)
        self.assertEqual(summary.bytes_released, 100)
        self.assertEqual(summary.net_size_delta_bytes, 110)
        self.assertEqual(summary.allocations_grown, 3)
        self.assertEqual(summary.allocations_released, 5)
        self.assertEqual(summary.net_count_delta, -2)

    def test_empty_delta_summary_reports_zeroes(self) -> None:
        summary = summarize_deltas([])
        self.assertEqual(summary.changed_sites, 0)
        self.assertEqual(summary.net_size_delta_bytes, 0)
        self.assertEqual(summary.count_growth_sites, 0)
        self.assertEqual(summary.count_release_sites, 0)


if __name__ == "__main__":
    unittest.main()
