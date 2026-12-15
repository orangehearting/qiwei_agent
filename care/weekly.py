"""care.weekly — 本周健康周报。

  素材来自 daily / daily_features / weekly / resident，统一由 build_memory_block 拼装，
  不再现场重数最近 200 条原始事件。
  生成后写入 weekly.report，metrics 一并落库。

  跑法: python -m care.weekly --date 2023-09-06
"""
import argparse
from typing import TypedDict

from langgraph.graph import StateGraph, END

from care.config import RESIDENT, report_date, date_add
from care.features import aggregate_features, ensure_features_range
from care.llm import get_client, model as llm_model
from care.memory import build_memory_block, get_recent_daily, save_weekly

client = get_client()


class WeekState(TypedDict):
    resident: str
    date: str
    dailies: str
    flags: dict
    memory_block: str
    report: str


def node_gather(state: WeekState) -> WeekState:
    resident = state.get("resident") or RESIDENT
    date = state.get("date") or report_date()
    state["resident"], state["date"] = resident, date

    start = date_add(date, -6)
    ensure_features_range(resident, start, date)

    dailies = get_recent_daily(resident, 7, date)
    state["dailies"] = "\n".join(f"{d}: {s}" for d, s in dailies) or "(不足7天)"
    state["flags"] = aggregate_features(resident, start, date)
    state["memory_block"] = build_memory_block(resident, days=7, end_date=date)
    return state


def node_report(state: WeekState) -> WeekState:
    resp = client.chat.completions.create(
        model=llm_model(),
        messages=[
            {"role": "system", "content":
                "你生成一位独居老人的【本周健康周报】。素材是统一记忆块和本周硬指标。"
                "按下面结构输出, 每段2-3句, 客观不夸大:"
                "一、本周活动概览; 二、作息与夜间情况; 三、异常或风险提示(无则写'本周无明显异常');"
                "四、给家属的关怀建议。"
                "红线: 提醒与建议,非医疗诊断,必要时建议联系社区医生。"},
            {"role": "user", "content":
                f"统一记忆块:\n{state['memory_block']}\n\n"
                f"本周硬指标: {state['flags']}"},
        ],
    )
    report = resp.choices[0].message.content or ""
    state["report"] = report
    save_weekly(state["resident"], date_add(state["date"], -6), state["date"],
                report=report, metrics=state["flags"])
    return state


builder = StateGraph(WeekState)
builder.add_node("gather", node_gather)
builder.add_node("report", node_report)
builder.set_entry_point("gather")
builder.add_edge("gather", "report")
builder.add_edge("report", END)
graph = builder.compile()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=report_date())
    ap.add_argument("--resident", default=RESIDENT)
    args = ap.parse_args()

    r = graph.invoke(
        {"resident": args.resident, "date": args.date,
         "dailies": "", "flags": {}, "memory_block": "", "report": ""},
        config={"configurable": {"thread_id": args.resident}})
    print("===== 本周素材 =====")
    print(r["dailies"])
    print("\n本周硬指标:", r["flags"])
    print("\n===== 本周健康周报 =====")
    print(r["report"])
