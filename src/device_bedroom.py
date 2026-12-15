import paho.mqtt.client as mqtt
import time
import random

  # 1. 连邮局
client = mqtt.Client()                       # 造一个发信人
client.connect("localhost", 1883, 60)
client.loop_start()

door_state = random.choice(["open", "close"])   # 门磁当前状态(初始随机)

  # 2. 循环发信：模拟两种传感器
while True:
    # --- 温湿度：每3秒报一次 ---
    temp = round(random.uniform(24, 28), 1)     # 模拟温度 24~28℃
    hum  = round(random.uniform(40, 60), 1)     # 模拟湿度 40~60%
    topic = "home/卧室/sensor/temp_hum"
    payload = f'{{"temp": {temp}, "hum": {hum}}}'
    client.publish(topic, payload)
    print(f"发出 -> {topic}: {payload}")

    # --- 门磁：状态变了才发(模拟真实传感器只在开关门时上报,不是每秒刷) ---
    if random.random() < 0.3:                  # 30%概率翻转一次
        door_state = "open" if door_state == "close" else "close"
    d_topic = "home/卧室/sensor/door"
    now = time.strftime("%H:%M:%S")
    d_payload = f'{{"door": "{door_state}", "time": "{now}"}}'
    client.publish(d_topic, d_payload)
    print(f"发出 -> {d_topic}: {d_payload}")

    time.sleep(3)                              # 每3秒一轮
