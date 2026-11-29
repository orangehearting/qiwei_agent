import paho.mqtt.client as mqtt
import sqlite3
import json
import time
from fastapi import FastAPI

app = FastAPI(title="栖卫·接收壳")

# ---- 建库：一张表，数字列 + 事件列并存 ----
DB = "sensor.db"

def init_db():
    conn = sqlite3.connect(DB)
    conn.execute("""CREATE TABLE IF NOT EXISTS sensor (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT, room TEXT, temp REAL, hum REAL,
        event_type TEXT, description TEXT)""")
    conn.commit()
    conn.close()

init_db()

def insert(row: dict):
    conn = sqlite3.connect(DB)
    conn.execute("INSERT INTO sensor (ts, room, temp, hum, event_type, description) VALUES (?,?,?,?,?,?)",
                 (row.get("ts"), row.get("room"), row.get("temp"), row.get("hum"),
                  row.get("event_type"), row.get("description")))
    conn.commit()
    conn.close()

# ---- 昨天看透的 parse：裸值 → 事件标签 → 人话 ----
def parse(room: str, data: dict):
    # room: 房间名(分发后传入)；data: 已loads的payload字典
    door = data.get("door")
    timestamp = data.get("time")
    if door == "open":
        event_type  = "门开"
        description = f"{timestamp} {room}的门被打开了"
    elif door == "close":
        event_type  = "门关"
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
    row = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "room": room}

    if msg.topic.endswith("temp_hum"):              # 温湿度 → 存数字
        row["temp"] = data.get("temp")
        row["hum"]  = data.get("hum")
    elif msg.topic.endswith("door"):                # 门磁 → parse 成事件
        ev = parse(room, data)
        if not ev:                                  # 判不了→静默跳过不崩
            return
        row["event_type"] = ev["event_type"]
        row["description"] = ev["description"]
    else:
        return
    insert(row)
    print(f"[入库] {row}")

mq = mqtt.Client()
mq.on_message = on_message
mq.connect("localhost", 1883, 60)
mq.subscribe("home/+/sensor/#")        # # 通配：temp_hum + door 一起接
mq.loop_start()

# ---- 查库证据：数字 + 人话都能看到 ----
@app.get("/data")
def data(limit: int = 20):
    conn = sqlite3.connect(DB)
    rows = conn.execute("SELECT * FROM sensor ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    conn.close()
    return [{"id": r[0], "ts": r[1], "room": r[2], "temp": r[3], "hum": r[4],
             "event_type": r[5], "description": r[6]} for r in rows]
