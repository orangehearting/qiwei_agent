import paho.mqtt.client as mqtt
import json
import time
import queue
import threading
import atexit
import traceback
from datetime import datetime
from fastapi import FastAPI

import care.db
from care.config import RESIDENT

app = FastAPI(title="栖卫·接收壳")


# ---- 建库/升级：schema 统一由 care.db 管理 ----
def init_db():
    care.db.migrate_sensor()


init_db()


# ---- 写队列：MQTT 回调只入队，后台线程批量落库 ----
_INSERT_BATCH = 100          # 攒够 100 条提交一次
_FLUSH_SECONDS = 1.0         # 或者最多等 1 秒
_write_queue = queue.Queue(maxsize=10000)

_INSERT_SQL = (
    "INSERT INTO sensor "
    "(ts, event_time, room, temp, hum, event_type, description, resident) "
    "VALUES (?,?,?,?,?,?,?,?)"
)

_writer_thread = None


def _row_tuple(row):
    return (row.get("ts"), row.get("event_time"), row.get("room"),
            row.get("temp"), row.get("hum"), row.get("event_type"),
            row.get("description"), row.get("resident"))


def _flush(conn, batch):
    if not batch:
        return
    try:
        conn.executemany(_INSERT_SQL, [_row_tuple(r) for r in batch])
        conn.commit()
    except Exception:
        # 持续失败时这批会丢；传感器流可接受，要“一条不丢”需换磁盘队列/重试
        conn.rollback()
        traceback.print_exc()


def _writer_loop():
    # 连接必须在这个线程里创建，SQLite 默认不允许跨线程使用连接
    conn = care.db.sensor_conn()
    batch = []
    while True:
        try:
            item = _write_queue.get(timeout=_FLUSH_SECONDS)
        except queue.Empty:
            _flush(conn, batch)
            batch.clear()
            continue

        if item is None:          # 退出信号
            _flush(conn, batch)
            batch.clear()
            break

        batch.append(item)
        if len(batch) >= _INSERT_BATCH:
            _flush(conn, batch)
            batch.clear()

    conn.close()


def _start_writer():
    global _writer_thread
    if _writer_thread and _writer_thread.is_alive():
        return
    _writer_thread = threading.Thread(
        target=_writer_loop, name="sensor-db-writer", daemon=True)
    _writer_thread.start()


def _shutdown_writer():
    if _writer_thread and _writer_thread.is_alive():
        try:
            _write_queue.put(None, timeout=1)
        except queue.Full:
            pass
        _writer_thread.join(timeout=5)


def insert(row: dict):
    # 队列满时会阻塞，形成背压；不会无限吃内存
    _write_queue.put(row)


_start_writer()
atexit.register(_shutdown_writer)


def normalize_event_time(raw, fallback):
    """把设备/重放给的时间统一成 'YYYY-MM-DD HH:MM:SS'。
    完整时间直接用；只有时分秒就拼上收到消息的日期；缺失则退回入库时间。"""
    if not raw:
        return fallback
    s = str(raw).strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            t = datetime.strptime(s, fmt).time()
            d = datetime.strptime(fallback, "%Y-%m-%d %H:%M:%S").date()
            return datetime.combine(d, t).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    return fallback


# ---- parse：裸值 → 事件标签 → 人话 ----
def parse(room: str, data: dict):
    door = data.get("door")
    timestamp = data.get("time")
    if door == "open":
        event_type = "门开"
        description = f"{timestamp} {room}的门被打开了"
    elif door == "close":
        event_type = "门关"
        description = f"{timestamp} {room}的门关上了"
    else:
        return None                     # 判不了→返回None，上层跳过
    return {"timestamp": timestamp, "room": room,
            "event_type": event_type, "description": description}


# ---- 收到信：按 topic 分发，一套壳接多种传感器 ----
def on_message(client, userdata, msg):
    parts = msg.topic.split("/")
    room = parts[1] if len(parts) > 1 else "?"      # home/卧室/... → 卧室
    data = json.loads(msg.payload.decode("utf-8"))
    # 单户演示：住户由配置常量决定；多住户时 topic 需带住户段
    row = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
           "room": room, "resident": RESIDENT}

    if msg.topic.endswith("temp_hum"):              # 温湿度 → 存数字
        row["temp"] = data.get("temp")
        row["hum"] = data.get("hum")
        row["event_time"] = normalize_event_time(data.get("time"), row["ts"])
    elif msg.topic.endswith("door"):                # 门磁 → parse 成事件
        ev = parse(room, data)
        if not ev:                                  # 判不了→静默跳过不崩
            return
        row["event_time"] = normalize_event_time(ev["timestamp"], row["ts"])
        row["event_type"] = ev["event_type"]
        row["description"] = ev["description"]
    else:
        return
    insert(row)
    print(f"[入队] {row}")


mq = mqtt.Client()
mq.on_message = on_message
mq.connect("localhost", 1883, 60)
mq.subscribe("home/+/sensor/#")        # # 通配：temp_hum + door 一起接
mq.loop_start()


# ---- 查库证据：数字 + 人话都能看到 ----
@app.get("/data")
def data(limit: int = 20):
    conn = care.db.sensor_conn()
    try:
        rows = conn.execute(
            "SELECT id, ts, event_time, room, temp, hum, event_type, description, resident "
            "FROM sensor ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    finally:
        conn.close()
    return [{"id": r[0], "ts": r[1], "event_time": r[2], "room": r[3], "temp": r[4],
             "hum": r[5], "event_type": r[6], "description": r[7],
             "resident": r[8]} for r in rows]
