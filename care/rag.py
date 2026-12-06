"""care.rag — 健康判定 + 照护 RAG 知识库。

  关键改动：知识库改为**懒加载**，只有异常日才建库/检索；
  正常日、无数据日、安静日不碰 embedding，也不调 LLM。

  跑法: python -m care.rag --date 2023-09-06
"""
import argparse
from typing import TypedDict

from langgraph.graph import StateGraph, END

from care.config import RESIDENT, report_date, KB_FILE
from care.health import rule_flags
from care.llm import get_client
from care.memory import build_memory_block

client = get_client()
EMBED_MODEL = "text-embedding-v3"

_KB = None


def build_kb():
    """照护知识切段 → 向量。只在真正需要检索时调用。"""
    with open(KB_FILE, encoding="utf-8") as f:
        docs = [d.strip() for d in f.read().split("\n\n") if d.strip()]
    kb = []
    for d in docs:
        vec = client.embeddings.create(model=EMBED_MODEL, input=[d]).data[0].embedding
        kb.append((d, vec))
    return kb


def get_kb():
    global _KB
    if _KB is None:
        _KB = build_kb()
    return _KB


def cos_sim(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    la = sum(x * x for x in a) ** 0.5
    lb = sum(x * x for x in b) ** 0.5
    return dot / (la * lb)


def retrieve(query: str, top_k: int = 2):
    qv = client.embeddings.create(model=EMBED_MODEL, input=[query]).data[0].embedding
    scored = sorted(get_kb(), key=lambda kv: cos_sim(qv, kv[1]), reverse=True)
    return [d for d, _ in scored[:top_k]]


class RagState(TypedDict):
    resident: str
    date: str
    flags: dict
    comps: str
    knowledge: str
    verdict: str


def node_load(state: RagState) -> RagState:
    resident = state.get("resident") or RESIDENT
    date = state.get("date") or report_date()
    flags, comps = rule_flags(date, resident)
    state["resident"], state["date"] = resident, date
    state["flags"] = flags
    state["comps"] = "\n".join(comps)
    return state


def node_assess(state: RagState) -> RagState:
    f = state["flags"]

    # ---- 数据状态优先：不检索、不调 LLM ----
    if f["status"] == "no_data":
        state["verdict"] = "⚠️ 当日无传感器数据，无法判断；建议检查设备/网络。"
        return state
    if f["status"] == "quiet":
        state["verdict"] = "✅ 当日无门磁活动（安静日）；若连续多日无活动需关注。"
        return state

    # ---- 规则直判：正常日零成本 ----
    if f["夜间开门次数"] == 0 and f["门久未关次数"] == 0 and f["进出总次数"] > 0:
        state["verdict"] = "✅ 指标正常，无需关怀干预（规则直判，零成本）。"
        return state

    # ---- 异常日：这时才真正建库 + 检索 ----
    q = (f"老人夜间开门{f['夜间开门次数']}次, "
         f"门久未关{f['门久未关次数']}次, 近期活动有异常,可能有什么问题,该怎么关怀?")
    state["knowledge"] = "\n---\n".join(retrieve(q))

    memory_block = build_memory_block(state["resident"], days=7, end_date=state["date"])
    feed = (f"硬指标: {f}\n\n复合事件明细:\n{state['comps']}\n\n"
            f"统一记忆块:\n{memory_block}\n\n"
            f"照护知识库检索出的相关条目:\n{state['knowledge']}")

    resp = client.chat.completions.create(
        model="qwen3.8-flash",
        messages=[
            {"role": "system", "content":
                "你是居家养老健康守护助手。根据硬指标、事件、住户记忆和【照护知识库条目】"
                "判断是否需要关怀提醒。输出: ①是否需提醒 ②依据(必须引用知识库条目要点,不许编造) "
                "③给家属的建议动作。红线: 提醒与建议,非医疗诊断,必要时建议联系社区医生。"},
            {"role": "user", "content": feed},
        ],
    )
    state["verdict"] = resp.choices[0].message.content or ""
    return state


builder = StateGraph(RagState)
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
         "flags": {}, "comps": "", "knowledge": "", "verdict": ""},
        config={"configurable": {"thread_id": args.resident}})
    print("===== 硬指标 =====")
    print(result["flags"])
    if result["knowledge"]:
        print("\n===== 知识库检索命中的条目 =====")
        print(result["knowledge"])
    print("\n===== 带依据的健康初判 =====")
    print(result["verdict"])
