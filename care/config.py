"""care.config — 全局常量：库路径、住户、业务日期。

  所有模块统一从这里取值，别在各自文件里再写 "sensor.db" / "住户A"。
  - 库路径用项目根目录的绝对路径：从任何目录运行都命中同一个库。
  - 住户默认 住户55（仓库内真数据集就是 user 55），多住户时用 QIWEI_RESIDENT 覆盖。
  - 业务日期默认今天；重放历史数据时用 QIWEI_DATE=2023-09-06 指定。
"""
import os
from datetime import date, timedelta
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")   # 项目根 .env 才生效：换厂商/key 只改该文件，代码零动

SENSOR_DB = str(ROOT / "sensor.db")   # 原始流水账(可重建)
MEM_DB    = str(ROOT / "memory.db")   # 长期记忆库(跨天留存,别乱清!)
KB_FILE   = str(ROOT / "care_knowledge.txt")

RESIDENT = os.environ.get("QIWEI_RESIDENT", "住户55")

# ---- LLM 客户端配置（可切厂商：换家只改这里，care/llm.py 零动）----
LLM_BASE_URL = os.environ.get(
    "LLM_BASE_URL",
    "https://dashscope.aliyuncs.com/compatible-mode/v1",  # OpenAI 兼容端点
)
LLM_API_KEY_ENV = os.environ.get(
    "LLM_API_KEY_ENV", "DASHSCOPE_API_KEY",   # key 从哪个环境变量读；换厂商可指向其它 key
)
DEFAULT_MODEL = os.environ.get("LLM_MODEL", "qwen3.8-flash")
EMBED_MODEL = os.environ.get("LLM_EMBED_MODEL", "text-embedding-v3")


def report_date() -> str:
    """业务日期：默认今天；重放历史数据时用 QIWEI_DATE=2023-09-06 指定。"""
    return os.environ.get("QIWEI_DATE") or date.today().isoformat()


def date_add(date_str: str, days: int) -> str:
    """日期字符串加减天数，返回 YYYY-MM-DD。"""
    return (date.fromisoformat(date_str) + timedelta(days=days)).isoformat()


def day_bounds(date_str: str) -> tuple[str, str]:
    """一天的左闭右开时间范围：('2023-09-06 00:00:00', '2023-09-07 00:00:00')。"""
    return f"{date_str} 00:00:00", f"{date_add(date_str, 1)} 00:00:00"
