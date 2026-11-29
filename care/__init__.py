"""care — 栖卫·分层模块包(可插拔底座)。
  llm.py   全项目唯一 LLM client    db.py   唯一数据库连接
  events   瞬时门磁→复合事件       memory  长周期记忆(日/周画像)
  health   规则初判+LLM融合        rag     照护知识检索        weekly  周报
  骨架: 数据(event) → 记忆(memory) → 分析(health/rag) → 报告(weekly)
  注意: 包内互相 import, 跑法统一 python -m care.<模块>, 别 python care/<模块>.py
"""
