"""care.features — 每日硬指标：规则计算 → daily_features 落库。

  数字由规则算，LLM 不参与；日画像/健康判定/周报都从这里拿同一份数字。
  - compute_daily_features：算某住户某天，并 UPSERT 进表
  - ensure_daily_features：先查表，缺了才算
  - rebuild_features：历史日期批量回填
"""
import math
from datetime import datetime

import care.db
from care.config import RESIDENT, date_add, day_bounds
from care.rules import build_composites, count_composites

_FEATURE_KEYS = [
    "id", "resident", "date", "door_open_count", "entry_exit_count",
    "long_open_count", "night_open_count", "first_activity_time",
    "last_activity_time", "raw_event_count", "status", "abnormal",
    "computed_at",
]


def _row_to_dict(row):
    return dict(zip(_FEATURE_KEYS, row))


def _p90(values):
    """近似 p90：排序后取第 ceil(0.9*n) 个。"""
    if not values:
        return None
    vals = sorted(values)
    idx = max(0, min(len(vals) - 1, math.ceil(0.9 * len(vals)) - 1))
    return vals[idx]


def _abnormal_threshold(resident, date_str):
    """异常阈值：过去 28 天夜间开门次数的 p90，最低 3。
    历史不足 7 天时用固定 3，避免一开始就误报。"""
    start = date_add(date_str, -28)
    conn = care.db.mem_conn()
    try:
        rows = conn.execute(
            "SELECT night_open_count FROM daily_features "
            "WHERE resident=? AND status='observed' AND date<? AND date>=?",
            (resident, date_str, start)).fetchall()
    finally:
        conn.close()
    nights = [r[0] for r in rows if r[0] is not None]
    if len(nights) < 7:
        return 3
    return max(3, int(_p90(nights)))


def _save_features(f):
    conn = care.db.mem_conn()
    try:
        conn.execute("""
            INSERT INTO daily_features
              (resident, date, door_open_count, entry_exit_count, long_open_count,
               night_open_count, first_activity_time, last_activity_time,
               raw_event_count, status, abnormal, computed_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(resident, date) DO UPDATE SET
              door_open_count=excluded.door_open_count,
              entry_exit_count=excluded.entry_exit_count,
              long_open_count=excluded.long_open_count,
              night_open_count=excluded.night_open_count,
              first_activity_time=excluded.first_activity_time,
              last_activity_time=excluded.last_activity_time,
              raw_event_count=excluded.raw_event_count,
              status=excluded.status,
              abnormal=excluded.abnormal,
              computed_at=excluded.computed_at
        """, (
            f["resident"], f["date"], f["door_open_count"], f["entry_exit_count"],
            f["long_open_count"], f["night_open_count"],
            f["first_activity_time"], f["last_activity_time"],
            f["raw_event_count"], f["status"], f["abnormal"], f["computed_at"],
        ))
        conn.commit()
    finally:
        conn.close()


def compute_daily_features(resident: str, date_str: str) -> dict:
    """算某住户某天的硬指标，写入 daily_features，并返回该行。"""
    start, end = day_bounds(date_str)
    conn = care.db.sensor_conn()
    try:
        raw_count = conn.execute(
            "SELECT COUNT(*) FROM sensor "
            "WHERE resident=? AND event_time>=? AND event_time<?",
            (resident, start, end)).fetchone()[0]
        rows = conn.execute(
            "SELECT event_time, room, event_type FROM sensor "
            "WHERE resident=? AND event_type IN ('门开','门关') "
            "AND event_time>=? AND event_time<? "
            "ORDER BY event_time, id",
            (resident, start, end)).fetchall()
    finally:
        conn.close()

    comps = build_composites(rows)
    counts = count_composites(comps)
    door_open_count = sum(1 for _, _, etype in rows if etype == "门开")

    if raw_count == 0:
        status = "no_data"
    elif not rows:
        status = "quiet"
    else:
        status = "observed"

    threshold = _abnormal_threshold(resident, date_str)
    abnormal = int(counts["long_open_count"] > 0
                   or counts["night_open_count"] >= threshold)

    f = {
        "resident": resident,
        "date": date_str,
        "door_open_count": door_open_count,
        "entry_exit_count": counts["entry_exit_count"],
        "long_open_count": counts["long_open_count"],
        "night_open_count": counts["night_open_count"],
        "first_activity_time": rows[0][0] if rows else None,
        "last_activity_time": rows[-1][0] if rows else None,
        "raw_event_count": raw_count,
        "status": status,
        "abnormal": abnormal,
        "computed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    _save_features(f)
    return f


def ensure_daily_features(resident: str, date_str: str, force: bool = False) -> dict:
    """查表；没有或强制重算时才算。"""
    if not force:
        conn = care.db.mem_conn()
        try:
            row = conn.execute(
                "SELECT * FROM daily_features WHERE resident=? AND date=?",
                (resident, date_str)).fetchone()
        finally:
            conn.close()
        if row:
            return _row_to_dict(row)
    return compute_daily_features(resident, date_str)


def get_features_range(resident: str, start: str, end: str):
    conn = care.db.mem_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM daily_features "
            "WHERE resident=? AND date>=? AND date<=? ORDER BY date",
            (resident, start, end)).fetchall()
    finally:
        conn.close()
    return [_row_to_dict(r) for r in rows]


def ensure_features_range(resident: str, start: str, end: str):
    """补齐一段日期的硬指标；已存在的不重算。"""
    d = start
    while d <= end:
        ensure_daily_features(resident, d)
        d = date_add(d, 1)


def aggregate_features(resident: str, start: str, end: str) -> dict:
    """周指标：一周内各硬指标求和 + 状态天数。"""
    rows = get_features_range(resident, start, end)
    return {
        "start": start,
        "end": end,
        "days": len(rows),
        "observed_days": sum(1 for r in rows if r["status"] == "observed"),
        "quiet_days": sum(1 for r in rows if r["status"] == "quiet"),
        "no_data_days": sum(1 for r in rows if r["status"] == "no_data"),
        "night_open_total": sum(r["night_open_count"] for r in rows),
        "long_open_total": sum(r["long_open_count"] for r in rows),
        "entry_exit_total": sum(r["entry_exit_count"] for r in rows),
        "abnormal_days": sum(1 for r in rows if r["abnormal"]),
    }


def abnormal_days(resident: str, start: str, end: str, limit: int = 10):
    """最近 N 天内的异常日/无数据日，按时间正序返回。"""
    conn = care.db.mem_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM daily_features "
            "WHERE resident=? AND date>=? AND date<=? "
            "AND (abnormal=1 OR status='no_data') "
            "ORDER BY date DESC LIMIT ?",
            (resident, start, end, limit)).fetchall()
    finally:
        conn.close()
    rows.reverse()
    return [_row_to_dict(r) for r in rows]


def rebuild_features(resident: str, start: str, end: str) -> int:
    """历史回填：逐天重算（按日期正序，异常阈值能用到前 28 天数据）。"""
    n = 0
    d = start
    while d <= end:
        compute_daily_features(resident, d)
        n += 1
        d = date_add(d, 1)
    return n
