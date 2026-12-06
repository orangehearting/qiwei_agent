"""care.rules — 纯规则函数：不依赖数据库、LangGraph、LLM。

  把“门开/门关 → 复合事件”的判定单独放这里，
  events.py 和 features.py 都复用同一份逻辑，避免两处算法漂移。
"""
from datetime import datetime

GAP_SEC = 120   # 门开→关 时间差阈值: ≤120s=进出一次; >120s=门久未关(业务参数,可调)


def to_dt(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")


def is_night(ts: str) -> bool:
    """深夜 = 23点后 ~ 6点前。ts 格式 YYYY-MM-DD HH:MM:SS。"""
    h = ts[11:13]
    return h < "06" or h >= "23"


def build_composites(rows):
    """门开/门关序列 → 复合语义事件(进出/门久未关/夜间活动/疑似未归)。

    rows: [(event_time, room, event_type), ...]，按 event_time 正序。
    """
    comps = []
    open_ts = None
    room = "?"
    for ts, rm, etype in rows:
        room = rm
        nighttime = is_night(ts)
        if etype == "门开":
            if open_ts is None:             # 只认第一次"开", 重复开忽略
                open_ts = ts
                if nighttime:
                    comps.append(f"{ts} {room} 夜间开门(可能起夜/外出)")
        elif etype == "门关" and open_ts:   # 有配对才处理
            gap = (to_dt(ts) - to_dt(open_ts)).total_seconds()
            if gap <= GAP_SEC:
                comps.append(f"{open_ts}→{ts} {room} 一次进出(开着{int(gap)}秒)")
            else:
                comps.append(f"{open_ts}开→{ts}关 {room} 门久未关({int(gap)}秒)")
            open_ts = None
    if open_ts:                              # 最后还开着没关
        comps.append(f"{open_ts} {room} 门开未关(疑似未关/外出未归)")
    return comps


def count_composites(comps):
    """从复合事件文本里数硬指标。"""
    return {
        "night_open_count": sum(1 for c in comps if "夜间开门" in c),
        "long_open_count": sum(1 for c in comps if "门久未关" in c or "门开未关" in c),
        "entry_exit_count": sum(1 for c in comps if "一次进出" in c),
    }
