"""care.db — 全项目【唯一】的数据库连接封装。
  路径统一在这,别在各模块里散写 sqlite3.connect("sensor.db")。"""
import sqlite3

SENSOR_DB = "sensor.db"   # 原始流水账(可清可重建)
MEM_DB    = "memory.db"   # 长期记忆库(跨天留存,别乱清!)

def sensor_conn():
    return sqlite3.connect(SENSOR_DB)

def mem_conn():
    return sqlite3.connect(MEM_DB)
