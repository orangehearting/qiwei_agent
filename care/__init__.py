"""care — 栖卫·分层模块包(可插拔底座)。
  config.py  全局常量(库路径/住户/业务日期)   db.py  唯一数据库连接+迁移
  rules.py   纯规则(门开/门关→复合事件)       features.py  每日硬指标落库
  llm.py     全项目唯一 LLM client
  events     瞬时门磁→复合事件       memory  长周期记忆(日画像/硬指标/周趋势/统一记忆块)
  health     规则初判+LLM融合        rag     照护知识检索(按需)     weekly  周报
  骨架: 数据(event) → 记忆(memory) → 分析(health/rag) → 报告(weekly)
  注意: 包内互相 import, 跑法统一 python -m care.<模块>, 别 python care/<模块>.py
"""
