"""care.memory — 长周期记忆：日画像 + 硬指标 + 周趋势 + 统一记忆块。

  分层：
  - daily           每天一句 LLM 日画像（observed 才调 LLM）
  - daily_features  每天硬指标（规则算，见 care.features）
  - weekly          周趋势 / 周报
  - resident        住户档案
  build_memory_block() 把以上拼成可直接塞进 prompt 的完整片段。

  跑法:
    python -m care.memory --date 2023-09-06
    python -m care.memory --rebuild-features 2023-06-01 2023-09-30
    python -m care.memory --block --date 2023-09-06
"""
import argparse
import json
from typing import TypedDict

from langgraph.graph import StateGraph, END

import care.db
from care.config import RESIDENT, report_date, date_add, day_bounds
from care.features import (
    ensure_daily_features,
    ensure_features_range,
    get_features_range,
    aggregate_features,
    abnormal_days,
    rebuild_features,
)
from care.llm import get_client, model as llm_model

client = get_client()


def init_mem():
    care.db.migrate_mem()


init_mem()


# ---- daily: 一天一条日画像 ----
def save_daily(resident, date, summary):
    conn = care.db.mem_conn()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO daily (resident, date, summary) VALUES (?,?,?)",
            (resident, date, summary))
        conn.commit()
    finally:
        conn.close()


def get_recent_daily(resident, days=7, end_date=None):
    """取截至 end_date 的最近 N 天日画像，时间正序。"""
    end_date = end_date or report_date()
    start = date_add(end_date, -(days - 1))
    conn = care.db.mem_conn()
    try:
        rows = conn.execute(
            "SELECT date, summary FROM daily "
            "WHERE resident=? AND date>=? AND date<=? ORDER BY date",
            (resident, start, end_date)).fetchall()
    finally:
        conn.close()
    return rows


# ---- weekly: 周趋势 / 周报 ----
def save_weekly(resident, week_start, week_end, summary=None, report=None, metrics=None):
    conn = care.db.mem_conn()
    try:
        conn.execute("""
            INSERT INTO weekly
              (resident, week_start, week_end, summary, report, metrics_json, created_at)
            VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(resident, week_end) DO UPDATE SET
              week_start=excluded.week_start,
              summary=COALESCE(excluded.summary, weekly.summary),
              report=COALESCE(excluded.report, weekly.report),
              metrics_json=COALESCE(excluded.metrics_json, weekly.metrics_json),
              created_at=excluded.created_at
        """, (
            resident, week_start, week_end, summary, report,
            json.dumps(metrics, ensure_ascii=False) if metrics is not None else None,
            _now(),
        ))
        conn.commit()
    finally:
        conn.close()


def get_latest_weekly(resident, end_date=None):
    end_date = end_date or report_date()
    conn = care.db.mem_conn()
    try:
        row = conn.execute(
            "SELECT week_start, week_end, summary, report FROM weekly "
            "WHERE resident=? AND week_end<=? ORDER BY week_end DESC LIMIT 1",
            (resident, end_date)).fetchone()
    finally:
        conn.close()
    return row


# ---- resident: 住户档案 ----
def get_resident_profile(resident=RESIDENT):
    conn = care.db.mem_conn()
    try:
        row = conn.execute(
            "SELECT resident, display_name, living_alone, sensor_scope, risk_notes "
            "FROM resident WHERE resident=?", (resident,)).fetchone()
    finally:
        conn.close()
    return row


# ---- 读当天事件（日画像素材）----
def load_today_events(date, resident=RESIDENT):
    start, end = day_bounds(date)
    conn = care.db.sensor_conn()
    try:
        rows = conn.execute(
            "SELECT event_time, description FROM sensor "
            "WHERE resident=? AND event_type IS NOT NULL "
            "AND event_time>=? AND event_time<? ORDER BY event_time",
            (resident, start, end)).fetchall()
    finally:
        conn.close()
    return "\n".join(f"{r[0][11:]} {r[1]}" for r in rows)


# ---- 统一记忆块：住户档案 + 日画像 + 周趋势 + 硬指标 + 异常日 ----
def _hhmmss(s):
    return s[11:] if s else "-"


def build_memory_block(resident=RESIDENT, days=7, end_date=None):
    end = end_date or report_date()
    start = date_add(end, -(days - 1))
    start28 = date_add(end, -27)

    # 补齐 28 天硬指标，保证异常日判断有数据可查
    ensure_features_range(resident, start28, end)

    profile = get_resident_profile(resident)
    dailies = get_recent_daily(resident, days, end)
    weekly = get_latest_weekly(resident, end)
    feats = get_features_range(resident, start, end)
    abns = abnormal_days(resident, start28, end, limit=10)

    lines = []

    lines.append("【住户档案】")
    if profile:
        _, name, alone, scope, notes = profile
        lines.append(f"- {name}｜{'独居' if alone else '非独居'}｜传感器：{scope or '未知'}")
        if notes:
            lines.append(f"- 备注：{notes}")
    else:
        lines.append(f"- {resident}（暂无档案）")

    lines.append("\n【近7天日画像】")
    if dailies:
        lines.extend(f"{d}: {s}" for d, s in dailies)
    else:
        lines.append("(暂无)")

    lines.append("\n【本周趋势】")
    if weekly:
        lines.append(weekly[2] or "(周趋势尚未生成)")
    else:
        lines.append("(暂无)")

    lines.append(f"\n【近{days}天硬指标】")
    if feats:
        lines.append("日期 | 夜间开门 | 门久未关 | 进出 | 首次活动 | 末次活动 | 状态")
        for f in feats:
            lines.append(
                f"{f['date']} | {f['night_open_count']} | {f['long_open_count']} | "
                f"{f['entry_exit_count']} | {_hhmmss(f['first_activity_time'])} | "
                f"{_hhmmss(f['last_activity_time'])} | {f['status']}")
    else:
        lines.append("(暂无)")

    lines.append("\n【近28天异常/缺失日】")
    if abns:
        for f in abns:
            lines.append(
                f"{f['date']} | 夜间开门{f['night_open_count']}次 | "
                f"门久未关{f['long_open_count']}次 | {f['status']}")
    else:
        lines.append("(无)")

    return "\n".join(lines)


def _now():
    from datetime import datetime
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---- LangGraph: daily(今日画像) → weekly(周趋势) ----
class MemState(TypedDict):
    resident: str
    date: str
    daily_summary: str
    weekly_summary: str


def node_daily(state: MemState) -> MemState:
    resident, date = state["resident"], state["date"]
    f = ensure_daily_features(resident, date)

    if f["status"] == "no_data":
        summary = "（当日无传感器数据，无法判断）"
    elif f["status"] == "quiet":
        summary = "（当日无门磁活动，安静日）"
    else:
        events = load_today_events(date, resident)
        resp = client.chat.completions.create(
            model=llm_model(),
            messages=[
                {"role": "system", "content":
                    "你是居家养老守护助手。根据今天的事件,用一句话概括这位老人今天的活动与状态。"},
                {"role": "user", "content": events},
            ],
        )
        summary = resp.choices[0].message.content or ""

    state["daily_summary"] = summary
    save_daily(resident, date, summary)
    return state


def node_weekly(state: MemState) -> MemState:
    resident, date = state["resident"], state["date"]
    week_start = date_add(date, -6)
    ensure_features_range(resident, week_start, date)

    recents = get_recent_daily(resident, 7, date)
    metrics = aggregate_features(resident, week_start, date)

    if len(recents) < 2:
        summary = "(数据不足2天,周趋势积累中)"
    else:
        feed = "\n".join(f"{d}: {s}" for d, s in recents)
        resp = client.chat.completions.create(
            model=llm_model(),
            messages=[
                {"role": "system", "content":
                    "以下是这位老人最近几天的每日活动画像。请用一两句话总结这几天健康趋势变化"
                    "(活动量/作息/有无异常)。"},
                {"role": "user", "content": feed},
            ],
        )
        summary = resp.choices[0].message.content or ""

    state["weekly_summary"] = summary
    save_weekly(resident, week_start, date, summary=summary, metrics=metrics)
    return state


builder = StateGraph(MemState)
builder.add_node("daily", node_daily)
builder.add_node("weekly", node_weekly)
builder.set_entry_point("daily")
builder.add_edge("daily", "weekly")
builder.add_edge("weekly", END)
graph = builder.compile()


def _cli():
    ap = argparse.ArgumentParser(description="栖卫记忆：日画像 / 周趋势 / 硬指标")
    ap.add_argument("--resident", default=RESIDENT)
    ap.add_argument("--date", default=report_date())
    ap.add_argument("--rebuild-features", nargs=2, metavar=("START", "END"),
                    help="只回填指定日期范围的硬指标，不调 LLM")
    ap.add_argument("--block", action="store_true", help="只打印统一记忆块")
    args = ap.parse_args()

    if args.rebuild_features:
        n = rebuild_features(args.resident, *args.rebuild_features)
        print(f"已回填 {n} 天硬指标")
        return

    if args.block:
        print(build_memory_block(args.resident, days=7, end_date=args.date))
        return

    state = {"resident": args.resident, "date": args.date,
             "daily_summary": "", "weekly_summary": ""}
    result = graph.invoke(state, config={"configurable": {"thread_id": args.resident}})
    print("===== 今日画像 =====")
    print(result["daily_summary"])
    print("\n===== 本周趋势 =====")
    print(result["weekly_summary"])
    print("\n===== 统一记忆块 =====")
    print(build_memory_block(args.resident, days=7, end_date=args.date))


if __name__ == "__main__":
    _cli()
