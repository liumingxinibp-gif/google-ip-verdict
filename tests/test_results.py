"""Synthetic-only tests for the GUI result snapshot; no live scan or proxy."""

import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from google_node_scanner.results import export_csv, summarize_results, visible_results


class ResultTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            dict(node="Ａ站 甲", status="clean", ms=202, code=200, api="403"),
            dict(node="a站 乙", status="cn", ms=8, code=302, api="000"),
            dict(node="東京", status="dead", ms="8", code=0),
            dict(node="香港", status="captcha", ms=0, code=429),
            dict(node="待定", status="other"),
        ]
        self.by_name = {r["node"]: r for r in self.rows}

    def test_filter_query_mapping_and_unchanged_source(self):
        before = [r.copy() for r in self.rows]
        self.assertEqual(visible_results(self.by_name, query=" a站 ", status="全部"), self.rows[:2])
        self.assertEqual(visible_results(self.rows, "a站", "clean"), self.rows[:1])
        self.assertEqual(visible_results(self.rows, "a站", "送中"), self.rows[1:2])
        self.assertEqual(visible_results(self.rows, "東京", "clean"), [])
        self.assertEqual(visible_results(self.rows, status="nonsense"), [])
        self.assertEqual(self.rows, before)

    def test_numeric_sort_stable_no_response_last(self):
        for field, descending, expected in [
            ("ms", False, [3, 1, 2, 0, 4]), ("ms", True, [0, 1, 2, 3, 4]),
            ("code", False, [0, 1, 3, 2, 4]), ("api", True, [0, 1, 2, 3, 4]),
        ]:
            with self.subTest(field=field, descending=descending):
                result = visible_results(self.rows, sort_by=field, descending=descending)
                self.assertEqual(result, [self.rows[n] for n in expected])

    def test_sort_status_detail_and_name(self):
        ordered = visible_results(self.rows, sort_by="verdict")
        self.assertEqual([r["status"] for r in ordered], ["clean", "cn", "captcha", "dead", "other"])
        key = lambda r: {"clean": "bbb", "cn": "AA"}[r["status"]]
        self.assertEqual(visible_results(self.rows[:2], sort_by="detail", detail_key=key), self.rows[1::-1])
        self.assertEqual(visible_results([{"node": "b"}, {"node": "Ａ"}], sort_by="node")[0]["node"], "Ａ")
        with self.assertRaises(ValueError):
            visible_results(self.rows, sort_by="private_field")

    def test_summary_including_unknown_and_empty(self):
        self.assertEqual(summarize_results(iter([])), dict(total=0, clean=0, cn=0, captcha=0, dead=0, other=0))
        self.assertEqual(summarize_results(self.by_name), dict(total=5, clean=1, cn=1, captcha=1, dead=1, other=1))
        self.assertEqual(summarize_results([{}, {"status": "NEW"}])["other"], 2)
        self.assertEqual(len(visible_results([{}], status="其他")), 1)


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.out = Path(self.folder.name, "结果.CSV")

    def read(self):
        with self.out.open(encoding="utf-8-sig", newline="") as handle:
            return list(csv.reader(handle))

    def test_exact_snapshot_bom_and_column_allowlist(self):
        rows = [
            dict(node="hide", status="dead"),
            dict(node='上海, "A"', status="clean", ms=123, code=200, api="000",
                 url="PRIVATE_URL", err="PRIVATE_ERROR", err_msg="PRIVATE_LOG", extra="PRIVATE_OTHER"),
            dict(node="上海 B", status="clean", ms=0, code=0),
        ]
        visible = visible_results(rows, query="上海", sort_by="ms")
        self.assertEqual(export_csv(self.out, iter(visible)), 2)
        raw = self.out.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"PRIVATE", raw)
        header, first, second = self.read()
        self.assertEqual(len(header), 5)
        self.assertEqual(first, ["上海 B", "可用", "0", "", ""])
        self.assertEqual(second, ['上海, "A"', "可用", "123", "200", "无响应"])

    def test_excel_untrusted_names_and_cells(self):
        names = ["=1+1", " +1", "\t-5", "\r\n@abc", "\ufeff=3", "＝10", "\u200b＋2"]
        rows = [dict(node=n, status="=bad", ms="=bad", code="-1", api="+4") for n in names]
        self.assertEqual(export_csv(self.out, rows), len(names))
        for entry in self.read()[1:]:
            self.assertTrue(entry[0].startswith("'"))
            self.assertFalse(set("\n\r\t").intersection(entry[0]))
            self.assertEqual(entry[1:], ["其他", "", "", ""])

    def test_links_and_secret_alias_redacted(self):
        entries = [dict(node=s) for s in ("https://mock.invalid/?p=HAZARD", "名称 secret=HAZARD")]
        export_csv(self.out, entries)
        self.assertNotIn(b"HAZARD", self.out.read_bytes())

    def test_failed_replace_preserves_old_file_and_cleans_temp(self):
        self.out.write_bytes(b"original")
        with patch("google_node_scanner.results.os.replace", side_effect=PermissionError("busy")):
            with self.assertRaises(PermissionError):
                export_csv(self.out, [{"node": "safe"}])
        self.assertEqual(self.out.read_bytes(), b"original")
        self.assertEqual(list(self.out.parent.iterdir()), [self.out])

    def test_empty_and_non_csv_never_overwrite(self):
        self.out.write_bytes(b"original")
        with self.assertRaises(ValueError):
            export_csv(self.out, [])
        with self.assertRaises(ValueError):
            export_csv(self.out.with_suffix(".txt"), [{"node": "sample", "status": "clean"}])
        self.assertEqual(self.out.read_bytes(), b"original")
        self.assertEqual(list(self.out.parent.iterdir()), [self.out])


if __name__ == "__main__":
    unittest.main()
