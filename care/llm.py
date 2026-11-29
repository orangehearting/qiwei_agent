"""care.llm — 全项目【唯一】的 LLM 客户端(百炼兼容 OpenAI SDK)。
  其他模块一律 from care.llm import get_client。
  ⚠️ key 只从环境读,绝不明文进代码/进仓库。配法见项目根 .env.example。"""
import os
from openai import OpenAI

_BASE = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DEFAULT_MODEL = "qwen3.8-flash"   # 用户有额度的轻量模型,默认用它别猜

def get_key() -> str:
    key = os.environ.get("DASHSCOPE_API_KEY")
    if not key:
        raise RuntimeError(
            "没找到环境变量 DASHSCOPE_API_KEY。别把 key 写进代码——"
            "复制 .env.example 为 .env 填上你的 key 后设置环境变量再跑。"
        )
    return key

def get_client():
    return OpenAI(api_key=get_key(), base_url=_BASE)
