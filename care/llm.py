"""care.llm — 全项目【唯一】的 LLM 客户端（OpenAI 兼容协议）。

  换厂商(OpenAI/DeepSeek/Kimi/百炼…)只改 care.config 的 LLM_* 配置，这里零动。
  ⚠️ key 只从环境读，绝不写进代码/进仓库；懒加载：用到才建，import 不逼你配 key。

  from care.llm import get_client
  client = get_client()   # 首次调用才读 key/建连接
"""
import os
from openai import OpenAI

from care.config import LLM_BASE_URL, LLM_API_KEY_ENV, DEFAULT_MODEL

_clients = {}   # 懒加载缓存：provider → client，import 时什么都不发生


def get_key() -> str:
    """从配置指定的那个环境变量读 key（换厂商改 LLM_API_KEY_ENV 即可指到别的 key）。"""
    key = os.environ.get(LLM_API_KEY_ENV)
    if not key:
        raise RuntimeError(
            f"没找到环境变量 {LLM_API_KEY_ENV}。别把 key 写进代码——"
            "把 .env.example 复制成 .env 填上 key，再设置环境变量后运行。"
        )
    return key


def get_client():
    """懒加载：第一次真要用才建 client；之后复用同一份（不再 connect 一次建一次）。"""
    key = LLM_BASE_URL
    if key not in _clients:
        _clients[key] = OpenAI(api_key=get_key(), base_url=LLM_BASE_URL)
    return _clients[key]


def model() -> str:
    return DEFAULT_MODEL

