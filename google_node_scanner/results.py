"""Offline result views and spreadsheet-safe exports. No proxy or GUI IO."""

from __future__ import annotations

import csv
import os
import re
import tempfile
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

from .probe import RES_LABEL, RES_ORDER

Row = Mapping[str, object]
Rows = Mapping[str, Row] | Iterable[Row]
_STATUS_RANK = {key: index for index, key in enumerate(RES_ORDER)}
_FILTERS = {**{value: key for key, value in RES_LABEL.items()}, "全部": None, "all": None, "": None}
_HEADER = ("节点", "Google 判定", "耗时 (ms)", "HTTP 状态码", "Gemini HTTP 状态码")
# Never write raw URLs, exceptions, settings, provider configs or extra row fields.
_SENSITIVE_ALIAS = re.compile(
    r"(?i)(?:[a-z][a-z0-9+.-]{1,20}://|(?:token|password|secret|apikey|api_key|authorization)\s*[:=])"
)


def _values(rows: Rows) -> Iterable[Row]:
    return rows.values() if isinstance(rows, Mapping) else rows


def _state(row: Row) -> str:
    key = row.get("status")
    return key if isinstance(key, str) and key in _STATUS_RANK else "other"


def _fold(text: object) -> str:
    return unicodedata.normalize("NFKC", str(text or "")).casefold()


def _integer(value: object) -> int | None:
    # Numeric fields also come from untrusted input. Never export the raw fallback.
    if isinstance(value, int) and not isinstance(value, bool):
        return value if value >= 0 else None
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,12}", value):
        return int(value)
    return None


def visible_results(
    rows: Rows,
    query: str = "",
    status: str | None = None,
    sort_by: str | None = None,
    descending: bool = False,
    *,
    detail_key: Callable[[Row], str] | None = None,
) -> list[Row]:
    """Return original rows, never mutate them. Missing numbers always sort last."""
    want = _FILTERS.get(status, status)
    term = _fold(query).strip()
    view = [
        row for row in _values(rows)
        if (want is None or _state(row) == want)
        and (not term or term in _fold(row.get("node")))
    ]
    if not sort_by:
        return view
    if sort_by in ("ms", "code", "api"):
        def numeric(row: Row):
            value = _integer(row.get(sort_by))
            # No HTTP response is a missing value, not a successful, faster probe.
            if value is None or (sort_by != "ms" and value == 0):
                return (1, 0)
            return (0, -value if descending else value)

        return sorted(view, key=numeric)
    if sort_by == "node":
        return sorted(view, key=lambda r: _fold(r.get("node")), reverse=descending)
    if sort_by in ("status", "verdict"):
        return sorted(view, key=lambda r: _STATUS_RANK[_state(r)], reverse=descending)
    if sort_by == "detail":
        def detail(row: Row):
            if detail_key is not None:
                return _fold(detail_key(row))
            return (_STATUS_RANK[_state(row)], _fold(row.get("code")), _fold(row.get("api")))

        return sorted(view, key=detail, reverse=descending)
    raise ValueError("不支持的排序字段")


def summarize_results(rows: Rows) -> dict[str, int]:
    """Include every status (even if zero) and group unknown verdicts as other."""
    counts = dict.fromkeys(RES_ORDER, 0)
    counts["total"] = 0
    for row in _values(rows):
        counts[_state(row)] += 1
        counts["total"] += 1
    return counts


def _safe_node(name: object) -> str:
    # Quotes alone do not stop Excel from interpreting formulas. Collapse line
    # controls, ignore invisible prefixes and recognize fullwidth operators.
    text = "".join(
        " " if unicodedata.category(ch) in ("Cc", "Zl", "Zp") else ch
        for ch in str(name or "")
    )
    probe = "".join(ch for ch in _fold(text) if unicodedata.category(ch) != "Cf").lstrip()
    if _SENSITIVE_ALIAS.search(probe):
        return "（已隐藏链接或敏感字段）"
    if probe.startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def _http(value: object):
    code = _integer(value)
    return code if code is not None and 100 <= code <= 599 else ""


def export_csv(path: str | os.PathLike, rows: Rows) -> int:
    """Write exactly the visible snapshot in order, after UI overwrite consent.

    A failed write or empty selection must not truncate an existing export.
    """
    dest = Path(path)
    if dest.suffix.casefold() != ".csv" or dest.is_symlink():
        raise ValueError("请另选一个 .csv 文件")
    snapshot = list(_values(rows))
    if not snapshot:
        raise ValueError("没有可导出的结果")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8-sig", newline="", dir=dest.parent,
            prefix=".scanner-", suffix=".tmp", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            writer = csv.writer(stream, quoting=csv.QUOTE_ALL)
            writer.writerow(_HEADER)
            for row in snapshot:
                ms = _integer(row.get("ms"))
                writer.writerow((
                    _safe_node(row.get("node")), RES_LABEL[_state(row)],
                    ms if ms is not None else "", _http(row.get("code")),
                    "无响应" if row.get("api") == "000" else _http(row.get("api")),
                ))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, dest)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return len(snapshot)
