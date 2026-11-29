"""care.weekly — 周报雏形(步骤17③)。近7天日画像 + 本周规则指标 → LLM 聚合 → 结构化周报。
  (日画像/规则指标都是之前成品白拿不重算 = 分层记忆压缩)
  依赖 care.health(rule_flags) / care.memory(日画像) / care.llm。跑法: python -m care.weekly"""
from typing import TypedDict
from langgraph.graph import StateGraph, END
from care.health import rule_flags            # ①: 本周规则指标
from care.memory import get_recent_daily      # 步骤16: 近N天日画像
from care.llm import get_client

client = get_client()
RESIDENT = "住户A"

class WeekState(TypedDict):
    dailies: str      # 近7天日画像拼串
    flags: dict       # 本周规则指标
    report: str       # 产出的周报

def node_gather(state: WeekState) -> WeekState:
    dailies = get_recent_daily(RESIDENT, 7)
    state["dailies"] = "\n".join(f"{d}: {s}" for d, s in dailies) or "(不足7天)"
    state["flags"], _ = rule_flags()      # 只要指标, 事件明细周报用不上
    return state

def node_report(state: WeekState) -> WeekState:
    resp = client.chat.completions.create(
        model="qwen3.8-flash",
        messages=[
            {"role": "system", "content":
                "你生成一位独居老人的【本周健康周报】。素材: 近七天每日画像+本周门磁规则指标。"
                "按下面结构输出, 每段2-3句, 客观不夸大:"
                "一、本周活动概览; 二、作息与夜间情况; 三、异常或风险提示(无则写'本周无明显异常');"
                "四、给家属的关怀建议。"
                "红线: 提醒与建议,非医疗诊断,必要时建议联系社区医生。"},
            {"role": "user", "content":
                f"近7天日画像: \n{state['dailies']}\n\n本周规则指标: {state['flags']}"},
        ],
    )
    state["report"] = resp.choices[0].message.content or ""
    return state

builder = StateGraph(WeekState)
builder.add_node("gather", node_gather)
builder.add_node("report", node_report)
builder.set_entry_point("gather")
builder.add_edge("gather", "report")
builder.add_edge("report", END)
graph = builder.compile()

if __name__ == "__main__":
    r = graph.invoke({"dailies": "", "flags": {}, "report": ""},
                     config={"configurable": {"thread_id": RESIDENT}})
    print("===== 本周素材 =====")
    print(r["dailies"])
    print("\n本周规则指标:", r["flags"])
    print("\n===== 本周健康周报 =====")
    print(r["report"])
