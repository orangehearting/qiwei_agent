"""
replay_dataset.py — 数据源替换：把 Zenodo iHomeLab 真实门磁数据集
按【真实时间戳】重放成 MQTT，喂现有后端。

后端(receiver_api / LangGraph)【零改动】：topic 和 payload 结构跟 device_bedroom.py 完全一样。
真数据 vs 随机模拟 的本质差别：随机=没规律；这里是照着 235 天的真实作息"念档案"。

数据源: Zenodo record 14243471 (Smart Home environment data across 4 European countries, CC-BY-4.0)
"""
import paho.mqtt.client as mqtt
import json, csv, io, zipfile, argparse, time
from datetime import datetime, timedelta

ZIP   = "dataset/event_data.zip"        # 已下载，脚本从压缩包直接流式读(不用解到磁盘)
USER  = 55                              # 重放哪户: 门事件最足(11741条,235天)。可 --user 换
SPEED = 60                              # 压缩比: 真实 1 秒 → 1/60 秒。越大演示越紧凑
DAYS  = 14                              # 只放最近几天(默认14=够凑周报的"近7天画像",库秒填满不崩)


def load_door_events(user: int, days: int = None):
    """从 zip 筛出指定住户的门磁事件, 按真实时间排序. 返回 [(时间, 房间, open/close), ...]
    days: 只留最近 N 天的真实事件(够周报用就够, 别全量灌库); None=全量."""
    z = zipfile.ZipFile(ZIP)
    r = csv.reader(io.TextIOWrapper(z.open("event_data.csv")))
    next(r)                                     # 跳表头
    evs = []
    for row in r:
        if row[4] == "door" and row[1] == str(user):   # 只要门磁(对齐后端door分支), 只要这家
            evs.append((row[0], row[3], row[5]))       # (真实时间戳, 房间, open/close)
    evs.sort()                                # 真实数据本就按时间存, 再排一遍保底
    if days:
        last = datetime.fromisoformat(evs[-1][0][:19])
        cut = last - timedelta(days=days)
        evs = [e for e in evs if datetime.fromisoformat(e[0][:19]) >= cut]
    return evs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", type=int, default=USER)
    ap.add_argument("--speed", type=int, default=SPEED)
    ap.add_argument("--days", type=int, default=DAYS, help="只重放最近 N 天; 默认14=够出近7天周报画像")
    a = ap.parse_args()

    client = mqtt.Client()
    client.connect("localhost", 1883, 60)
    client.loop_start()

    evs = load_door_events(a.user, a.days)
    print(f"▶ 重放住户 {a.user}: {len(evs)} 条门磁事件 (最近{a.days}天, 压缩比 1:{a.speed})")
    prev = None
    for ts, room, val in evs:
        t = ts[:19]                       # "2023-06-04T08:30:05" 干净时间, fromisoformat 可解
        # ---- 字段翻译: 数据集 --> 你的标准结构 (后端零改动的关键) ----
        topic   = f"home/{room}/sensor/door"     # room -> topic 中段
        payload = json.dumps({"door": val, "time": t})  # value->door, 真实时刻->time(进描述=真数据铁证)
        client.publish(topic, payload)

        if prev is not None:              # 按真实相邻间隔压缩快进, 保留相对节奏
            gap = (datetime.fromisoformat(t) - datetime.fromisoformat(prev)).total_seconds()
            time.sleep(min(max(gap / a.speed, 0.02), 0.2))  # 封顶0.2s: 长空档秒跳, 不真等半天
        prev = t


if __name__ == "__main__":
    main()
