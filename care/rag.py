"""care.rag — 健康判定 + 照护 RAG 知识库(步骤17第②块)。
  可疑指标 → 拿指标当 query 检索照护知识库 → 知识段拼进上下文 → LLM 带依据判定。
  (同步骤12/13套路: 切段→embed→余弦top-k→拼prompt; 素材换成照护知识)
  依赖 care.health(rule_flags) / care.memory(日画像) / care.llm。跑法: python -m care.rag"""
from typing import TypedDict
from langgraph.graph import StateGraph, END
from care.health import rule_flags          # 复用①: 规则数标签
from care.memory import get_recent_daily    # 复用①: 日画像当上下文
from care.llm import get_client

client = get_client()
EMBED_MODEL = "text-embedding-v3"   # 百炼 embedding, 同 key 同 SDK 走兼容模式
RESIDENT = "住户A"
KB_FILE = "care_knowledge.txt"     # 照护通识知识库(6段)

# ---- ① 建库: 照护知识切段 → 向量 ----
def build_kb():
    with open(KB_FILE, encoding="utf-8") as f:
        docs = [d.strip() for d in f.read().split("\n\n") if d.strip()]
    kb = []
    for d in docs:
        vec = client.embeddings.create(model=EMBED_MODEL, input=[d]).data[0].embedding
        kb.append((d, vec))      # [(原文, 向量)]
    return kb

KB = build_kb()                  # 模块级建一次(demo 规模够小; 被 import 时即建)

def cos_sim(a, b):               # 步骤12手写的余弦相似度, 原样复用
    dot = sum(x * y for x, y in zip(a, b))
    la = sum(x * x for x in a) ** 0.5
    lb = sum(x * x for x in b) ** 0.5
    return dot / (la * lb)

def retrieve(query: str, top_k: int = 2):
    qv = client.embeddings.create(model=EMBED_MODEL, input=[query]).data[0].embedding
    scored = sorted(KB, key=lambda kv: cos_sim(qv, kv[1]), reverse=True)
    return [d for d, _ in scored[:top_k]]     # 只要原文段

# ---- LangGraph ----
class RagState(TypedDict):
    flags: dict
    comps: str
    knowledge: str
    verdict: str

def node_load(state: RagState) -> RagState:
    flags, comps = rule_flags()
    state["flags"], state["comps"] = flags, "\n".join(comps)
    return state

def node_assess(state: RagState) -> RagState:
    f = state["flags"]
    if f["夜间开门次数"] == 0 and f["门久未关次数"] == 0 and f["进出总次数"] > 0:
        state["verdict"] = "✅ 指标正常，无需关怀干预（规则直判，零成本）。"
        return state

    # ---- ② 灵魂: 把可疑指标拼成自然语言 query, 去知识库检索 ----
    q = (f"老人夜间开门{f['夜间开门次数']}次, "
         f"门久未关{f['门久未关次数']}次, 近期活动有异常,可能有什么问题,该怎么关怀?")
    state["knowledge"] = "\n---\n".join(retrieve(q))

    dailies = get_recent_daily(RESIDENT, 7)
    daily_feed = "\n".join(f"{d}: {s}" for d, s in dailies) or "(暂无日画像)"
    feed = (f"硬指标: {f}\n\n复合事件明细: \n{state['comps']}\n\n"
            f"最近几天日画像: \n{daily_feed}\n\n"
            f"照护知识库检索出的相关条目: \n{state['knowledge']}")

    resp = client.chat.completions.create(
        model="qwen3.8-flash",
        messages=[
            {"role": "system", "content":
                "你是居家养老健康守护助手。根据硬指标、事件、活动画像和【照护知识库条目】判断是否需要关怀提醒。"
                "输出: ①是否需提醒 ②依据(必须引用知识库条目要点,不许编造) ③给家属的建议动作。"
                "红线: 提醒与建议,非医疗诊断,必要时建议联系社区医生。"},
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
    result = graph.invoke({"flags": {}, "comps": "", "knowledge": "", "verdict": ""},
                          config={"configurable": {"thread_id": RESIDENT}})
    print("===== 硬指标 =====")
    print(result["flags"])
    if result["knowledge"]:
        print("\n===== 知识库检索命中的条目 =====")
        print(result["knowledge"])
    print("\n===== 带依据的健康初判 =====")
    print(result["verdict"])
