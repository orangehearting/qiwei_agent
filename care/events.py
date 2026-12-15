"""care.events — 瞬时门磁事件 → 复合语义事件 + 活动/风险总结。
  分层: 瞬时(单条定) → 复合(看序列+时间窗口,归 LangGraph state)。
  纯规则在 care.rules；这里只负责读库、跑 LangGraph、调 LLM。
  跑法: python -m care.events"""
from typing import TypedDict
from langgraph.graph import StateGraph, END
import care.db
from care.config import RESIDENT, day_bounds
from care.llm import get_client, model as llm_model
from care.rules import GAP_SEC, to_dt, build_composites   # 兼容旧的导入路径

client = get_client()


def load_door_events(limit: int = 200, resident: str = RESIDENT, date: str | None = None):
    """读某住户的门开/门关(瞬时事件), 按真实事件时间正序返回给配对。

    date 指定时取当天全部；不指定时取最近 limit 条。
    """
    conn = care.db.sensor_conn()
    try:
        if date:
            start, end = day_bounds(date)
            rows = conn.execute(
                "SELECT event_time, room, event_type FROM sensor "
                "WHERE resident=? AND event_type IN ('门开','门关') "
                "AND event_time>=? AND event_time<? "
                "ORDER BY event_time, id",
                (resident, start, end)).fetchall()
        else:
            rows = conn.execute(
                "SELECT event_time, room, event_type FROM sensor "
                "WHERE resident=? AND event_type IN ('门开','门关') "
                "AND event_time IS NOT NULL "
                "ORDER BY event_time DESC, id DESC LIMIT ?",
                (resident, limit)).fetchall()
            rows.reverse()          # 倒序取最近 → 翻正序, 配对才顺
    finally:
        conn.close()
    return rows


# ---- LangGraph: load(复合) → summarize(LLM产活动+风险总结) ----
class CompState(TypedDict):
    events: str
    summary: str


def node_load(state: CompState) -> CompState:
    comps = build_composites(load_door_events())
    state["events"] = "\n".join(comps) if comps else "(无门磁活动)"
    return state


def node_summarize(state: CompState) -> CompState:
    resp = client.chat.completions.create(
        model=llm_model(),
        messages=[
            {"role": "system", "content":
                "你是居家养老守护助手。以下是某住户今天门磁识别出的复合事件。"
                "请用一两句大白话概括老人今天的活动,并提示是否存在安全风险(尤其门久未关/夜间活动)。"},
            {"role": "user", "content": state["events"]},
        ],
    )
    state["summary"] = resp.choices[0].message.content or ""
    return state


builder = StateGraph(CompState)
builder.add_node("load", node_load)
builder.add_node("summarize", node_summarize)
builder.set_entry_point("load")
builder.add_edge("load", "summarize")
builder.add_edge("summarize", END)
graph = builder.compile()


if __name__ == "__main__":
    result = graph.invoke({}, config={"configurable": {"thread_id": RESIDENT}})
    print("===== 识别出的复合事件 =====")
    print(result["events"])
    print("\n===== 活动+风险总结 =====")
    print(result["summary"])
