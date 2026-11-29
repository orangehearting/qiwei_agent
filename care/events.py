"""care.events — 瞬时门磁事件 → 复合语义事件 + 活动/风险总结。
  原 langgraph_step16_composite.py。分层: 瞬时(单条定) → 复合(看序列+时间窗口,归 LangGraph state)。
  依赖 care.llm(唯一client) / care.db(唯一连接)。
  跑法: python -m care.events   (见 __main__ 底部)"""
from typing import TypedDict
from datetime import datetime
from langgraph.graph import StateGraph, END
import care.db
from care.llm import get_client

client = get_client()

GAP_SEC = 120   # 门开→关 时间差阈值: ≤120s=进出一次; >120s=门久未关(业务参数,可调)

def to_dt(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")

def load_door_events(limit: int = 200):
    """读 sensor 库最近的门开/门关(瞬时事件), 时间正序返回给配对。"""
    conn = care.db.sensor_conn()
    rows = conn.execute(
        "SELECT ts, room, event_type FROM sensor "
        "WHERE event_type IN ('门开','门关') ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    conn.close()
    rows.reverse()          # 倒序取最近 → 翻正序, 配对才顺
    return rows

def build_composites(rows):
    """门开/门关序列 → 复合语义事件(进出/门久未关/夜间活动/疑似未归)。"""
    comps = []
    open_ts = None
    room = "?"
    for ts, rm, etype in rows:
        room = rm
        h = ts[11:13]                       # 取"小时"两位, 如 '23'/'05'
        nighttime = h < "06" or h >= "23"   # 深夜 = 23点后 ~ 6点前
        if etype == "门开":
            if open_ts is None:             # 只认第一次"开", 重复开忽略
                open_ts = ts
                if nighttime:
                    comps.append(f"{ts} {room} 夜间开门(可能起夜/外出)")
        elif etype == "门关" and open_ts:   # 有配对才处理
            gap = (to_dt(ts) - to_dt(open_ts)).total_seconds()
            if gap <= GAP_SEC:
                comps.append(f"{open_ts}→{ts} {room} 一次进出(开着{int(gap)}秒)")
            else:
                comps.append(f"{open_ts}开→{ts}关 {room} 门久未关({int(gap)}秒)")
            open_ts = None
    if open_ts:                              # 最后还开着没关
        comps.append(f"{open_ts} {room} 门开未关(疑似未关/外出未归)")
    return comps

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
        model="qwen3.8-flash",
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
    result = graph.invoke({}, config={"configurable": {"thread_id": "住户55"}})
    print("===== 识别出的复合事件 =====")
    print(result["events"])
    print("\n===== 活动+风险总结 =====")
    print(result["summary"])
