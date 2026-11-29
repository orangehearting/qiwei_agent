"""care.memory — 长周期记忆(含原 step16_summary 的"今日活动"——被 node_daily 吸收)。
  短期state=今天事件(活画面); 长期memory.db=跨天留存的日画像(念档案不回头重算原始)。
  依赖 care.db / care.llm。跑法: python -m care.memory"""
from typing import TypedDict
from datetime import datetime
from langgraph.graph import StateGraph, END
import care.db
from care.llm import get_client

client = get_client()

# ---- 长期记忆库: 一天一条日画像 ----
def init_mem():
    conn = care.db.mem_conn()
    conn.execute("""CREATE TABLE IF NOT EXISTS daily (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        resident TEXT, date TEXT, summary TEXT,
        UNIQUE(resident, date))""")
    conn.commit(); conn.close()

init_mem()

def save_daily(resident, date, summary):
    conn = care.db.mem_conn()
    conn.execute("INSERT OR REPLACE INTO daily (resident, date, summary) VALUES (?,?,?)",
                 (resident, date, summary))
    conn.commit(); conn.close()

def get_recent_daily(resident, days=7):
    conn = care.db.mem_conn()
    rows = conn.execute(
        "SELECT date, summary FROM daily WHERE resident=? ORDER BY date DESC LIMIT ?",
        (resident, days)).fetchall()
    conn.close()
    return list(reversed(rows))        # 取最近N天 → 翻时间正序

# ---- 读今天的事件(这是"短期") —— 产今日画像的素材 ----
def load_today_events(date):
    conn = care.db.sensor_conn()
    rows = conn.execute(
        "SELECT ts, description FROM sensor "
        "WHERE event_type IS NOT NULL AND ts LIKE ? ORDER BY ts", (date + "%",)).fetchall()
    conn.close()
    return "\n".join(f"{r[0][11:]} {r[1]}" for r in rows)   # 只要时分秒+人话

# ---- LangGraph: daily(今日画像→落库) → weekly(近7天日画像→周趋势) ----
class MemState(TypedDict):
    resident: str
    date: str
    daily_summary: str
    weekly_summary: str

def node_daily(state: MemState) -> MemState:
    events = load_today_events(state["date"])
    if not events:
        state["daily_summary"] = "(今天无活动记录)"
        return state
    resp = client.chat.completions.create(
        model="qwen3.8-flash",
        messages=[
            {"role": "system", "content": "你是居家养老守护助手。根据今天的事件,用一句话概括这位老人今天的活动与状态。"},
            {"role": "user", "content": events},
        ],
    )
    state["daily_summary"] = resp.choices[0].message.content or ""
    save_daily(state["resident"], state["date"], state["daily_summary"])  # 落长期记忆
    return state

def node_weekly(state: MemState) -> MemState:
    recents = get_recent_daily(state["resident"], 7)
    if len(recents) < 2:
        state["weekly_summary"] = "(数据不足2天,周趋势积累中)"
        return state
    feed = "\n".join(f"{d}: {s}" for d, s in recents)
    resp = client.chat.completions.create(
        model="qwen3.8-flash",
        messages=[
            {"role": "system", "content":
                "以下是这位老人最近几天的每日活动画像。请用一两句话总结这几天健康趋势变化(活动量/作息/有无异常)。"},
            {"role": "user", "content": feed},
        ],
    )
    state["weekly_summary"] = resp.choices[0].message.content or ""
    return state

builder = StateGraph(MemState)
builder.add_node("daily", node_daily)
builder.add_node("weekly", node_weekly)
builder.set_entry_point("daily")
builder.add_edge("daily", "weekly")
builder.add_edge("weekly", END)
graph = builder.compile()

if __name__ == "__main__":
    state = {"resident": "住户55", "date": datetime.now().strftime("%Y-%m-%d"),
             "daily_summary": "", "weekly_summary": ""}
    result = graph.invoke(state, config={"configurable": {"thread_id": "住户55"}})
    print("===== 今日画像 =====")
    print(result["daily_summary"])
    print("\n===== 本周趋势 =====")
    print(result["weekly_summary"])
