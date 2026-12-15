"""care.health — 规则初判 + LLM 融合判定。

  规则先查 daily_features（不重数原始事件）→ 正常直接结束 → 异常才升级 LLM。
  无数据日 / 安静日单独处理，避免把“设备没数据”误判成“老人异常”。

  跑法: python -m care.health --date 2023-09-06
"""
import argparse
from typing import TypedDict

from langgraph.graph import StateGraph, END

from care.config import RESIDENT, report_date
from care.events import load_door_events
from care.features import ensure_daily_features
from care.llm import get_client, model as llm_model
from care.memory import build_memory_block
from care.rules import build_composites

client = get_client()


def rule_flags(date, resident=RESIDENT):
    """规则层：直接查 daily_features，再把当天复合事件取出来给 LLM 看细节。"""
    f = ensure_daily_features(resident, date)
    comps = build_composites(load_door_events(resident=resident, date=date))
    flags = {
        "夜间开门次数": f["night_open_count"],
        "门久未关次数": f["long_open_count"],
        "进出总次数": f["entry_exit_count"],
        "status": f["status"],
        "abnormal": bool(f["abnormal"]),
    }
    return flags, comps


class HealthState(TypedDict):
    resident: str
    date: str
    flags: dict
    comps: str
    verdict: str


def node_load(state: HealthState) -> HealthState:
    resident = state.get("resident") or RESIDENT
    date = state.get("date") or report_date()
    flags, comps = rule_flags(date, resident)
    state["resident"], state["date"] = resident, date
    state["flags"] = flags
    state["comps"] = "\n".join(comps)
    return state


def node_assess(state: HealthState) -> HealthState:
    f = state["flags"]

    # ---- 数据状态优先：无数据 / 安静日不调 LLM ----
    if f["status"] == "no_data":
        state["verdict"] = "⚠️ 当日无传感器数据，无法判断；建议检查设备/网络。"
        return state
    if f["status"] == "quiet":
        state["verdict"] = "✅ 当日无门磁活动（安静日）；若连续多日无活动需关注。"
        return state

    # ---- 规则直接判：全正常 → 不调 LLM ----
    if f["夜间开门次数"] == 0 and f["门久未关次数"] == 0 and f["进出总次数"] > 0:
        state["verdict"] = "✅ 指标正常: 活动规律、无夜间异常、无门久未关。无需关怀干预。"
        return state

    # ---- 有可疑指标 → 升级 LLM ----
    memory_block = build_memory_block(state["resident"], days=7, end_date=state["date"])
    feed = (f"硬指标: {f}\n\n复合事件明细:\n{state['comps']}\n\n"
            f"统一记忆块:\n{memory_block}")
    resp = client.chat.completions.create(
        model=llm_model(),
        messages=[
            {"role": "system", "content":
                "你是居家养老健康守护助手。根据传感器硬指标、事件明细、住户档案/日画像/周趋势, "
                "判断老人当前是否有需要关注的异常(如夜间频繁活动、作息紊乱、疑似外出未归)。"
                "输出: ①是否需要关怀提醒(是/否) ②一句话依据 ③如需提醒,给家属的关怀建议。"
                "红线: 你的输出是提醒与建议,不是医疗诊断,必要时建议联系社区医生。"},
            {"role": "user", "content": feed},
        ],
    )
    state["verdict"] = resp.choices[0].message.content or ""
    return state


builder = StateGraph(HealthState)
builder.add_node("load", node_load)
builder.add_node("assess", node_assess)
builder.set_entry_point("load")
builder.add_edge("load", "assess")
builder.add_edge("assess", END)
graph = builder.compile()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=report_date())
    ap.add_argument("--resident", default=RESIDENT)
    args = ap.parse_args()

    result = graph.invoke(
        {"resident": args.resident, "date": args.date,
         "flags": {}, "comps": "", "verdict": ""},
        config={"configurable": {"thread_id": args.resident}})
    print("===== 规则硬指标 =====")
    print(result["flags"])
    print("\n===== 健康初判(规则+LLM融合) =====")
    print(result["verdict"])
