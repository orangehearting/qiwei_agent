"""care.health — 规则初判 + LLM 融合判定(步骤17第①块)。
  规则算硬指标(快/便宜/确定)→ 可疑才升级 LLM 看语义 → 健康风险初判。
  依赖 care.events(复合标签白拿) / care.memory(日画像白拿) / care.llm。
  跑法: python -m care.health"""
from typing import TypedDict
from langgraph.graph import StateGraph, END
from care.events import load_door_events, build_composites   # 步骤16复合事件,标签白拿不重算
from care.memory import get_recent_daily                     # 步骤16日画像,当上下文白拿
from care.llm import get_client

client = get_client()
RESIDENT = "住户A"

# ---- ① 规则层: 从复合事件数硬指标(标签已打好,白拿) ----
def rule_flags():
    comps = build_composites(load_door_events())
    return {
        "夜间开门次数": sum(1 for c in comps if "夜间开门" in c),
        "门久未关次数": sum(1 for c in comps if "门久未关" in c or "门开未关" in c),
        "进出总次数":   sum(1 for c in comps if "一次进出" in c),
    }, comps

# ---- LangGraph ----
class HealthState(TypedDict):
    flags: dict
    comps: str
    verdict: str

def node_load(state: HealthState) -> HealthState:
    flags, comps = rule_flags()
    state["flags"] = flags
    state["comps"] = "\n".join(comps)
    return state

def node_assess(state: HealthState) -> HealthState:
    f = state["flags"]

    # ---- ② 规则直接判: 全正常 → 不调 LLM,直接收工(省钱省时=融合的本义) ----
    if f["夜间开门次数"] == 0 and f["门久未关次数"] == 0 and f["进出总次数"] > 0:
        state["verdict"] = "✅ 指标正常: 活动规律、无夜间异常、无门久未关。无需关怀干预。"
        return state

    # ---- ③ 有可疑指标 → 升级 LLM 融合判定 ----
    dailies = get_recent_daily(RESIDENT, 7)
    daily_feed = "\n".join(f"{d}: {s}" for d, s in dailies) or "(暂无日画像)"
    feed = (f"硬指标: {f}\n\n复合事件明细: \n{state['comps']}\n\n"
            f"最近几天日画像: \n{daily_feed}")
    resp = client.chat.completions.create(
        model="qwen3.8-flash",
        messages=[
            {"role": "system", "content":
                "你是居家养老健康守护助手。根据传感器硬指标、事件明细和近几日活动画像, "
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
    result = graph.invoke({"flags": {}, "comps": "", "verdict": ""},
                          config={"configurable": {"thread_id": RESIDENT}})
    print("===== 规则硬指标 =====")
    print(result["flags"])
    print("\n===== 健康初判(规则+LLM融合) =====")
    print(result["verdict"])
