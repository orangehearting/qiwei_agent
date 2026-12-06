"""care.db — 全项目【唯一】的数据库连接封装。
  路径统一在 care.config,别在各模块里散写 sqlite3.connect("sensor.db")。

  结构版本用 SQLite 自带的 PRAGMA user_version:
  - 它存在每个 .db 文件的文件头里,不是一张表;
  - sensor.db / memory.db 各记各的版本;
  - 每次结构变更 +1,迁移代码按版本顺序补跑,跑过的库不会重复执行。
"""
import sqlite3
from datetime import datetime

from care.config import SENSOR_DB, MEM_DB, RESIDENT

# 每个库当前代码期望的最新结构版本
SENSOR_SCHEMA_VERSION = 4
MEM_SCHEMA_VERSION = 3


def _connect(path):
    """统一连接参数：WAL 让读写不互锁，NORMAL 降低 commit 刷盘开销，
    busy_timeout 把偶发锁冲突从报错变成等待。"""
    conn = sqlite3.connect(path, timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _has_tables(conn):
    """库里是否已经有业务表；空的库不需要迁移前备份。"""
    return conn.execute(
        "SELECT 1 FROM sqlite_master "
        "WHERE type='table' AND name NOT LIKE 'sqlite_%' LIMIT 1"
    ).fetchone() is not None


def _backup(conn, path, version):
    """迁移前备份：文件名带旧版本号和时间戳，方便回退。"""
    dst_path = f"{path}.bak-v{version}-{datetime.now():%Y%m%d-%H%M%S}"
    dst = sqlite3.connect(dst_path)
    try:
        conn.backup(dst)          # SQLite 在线备份 API，WAL 内容也会带上
    finally:
        dst.close()
    return dst_path


def _migrate(path, target, migrations):
    conn = _connect(path)
    try:
        current = conn.execute("PRAGMA user_version").fetchone()[0]
        if current > target:
            raise RuntimeError(
                f"{path} 的结构版本是 v{current}，比代码期望的 v{target} 新。"
                "请先更新代码，别用旧代码读写新库。")
        if current == target:
            return

        if _has_tables(conn):
            _backup(conn, path, current)

        for version in range(current + 1, target + 1):
            migrations[version](conn)
            conn.commit()
            # user_version 是库文件头里的整数，不支持参数绑定，用整数拼接。
            conn.execute(f"PRAGMA user_version = {version}")
            conn.commit()
    finally:
        conn.close()


# ---- sensor v1: 现有结构基线 ----
def _sensor_v1(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS sensor (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT, room TEXT, temp REAL, hum REAL,
        event_type TEXT, description TEXT)""")


# ---- sensor v2: event_time（真实事件时间）----
def _parse_event_time(description, ts):
    """老数据回填：description 前 19 位是完整时间就直接用，否则退回入库时间 ts。"""
    if description:
        head = str(description)[:19]
        for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
            try:
                return datetime.strptime(head, fmt).strftime("%Y-%m-%d %H:%M:%S")
            except ValueError:
                pass
    return ts


def _sensor_v2(conn):
    cols = {row[1] for row in conn.execute("PRAGMA table_info(sensor)")}
    if "event_time" not in cols:
        conn.execute("ALTER TABLE sensor ADD COLUMN event_time TEXT")

    rows = conn.execute(
        "SELECT id, ts, description FROM sensor WHERE event_time IS NULL").fetchall()
    if rows:
        conn.executemany(
            "UPDATE sensor SET event_time=? WHERE id=?",
            [(_parse_event_time(desc, ts), row_id)
             for row_id, ts, desc in rows])


# ---- sensor v3: resident（住户归属）----
def _sensor_v3(conn):
    cols = {row[1] for row in conn.execute("PRAGMA table_info(sensor)")}
    if "resident" not in cols:
        conn.execute("ALTER TABLE sensor ADD COLUMN resident TEXT")
    conn.execute(
        "UPDATE sensor SET resident=? WHERE resident IS NULL", (RESIDENT,))


# ---- sensor v4: 查询索引 ----
def _sensor_v4(conn):
    # 所有查询都是“先按住户、再按时间”，一个组合索引覆盖全部。
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_sensor_resident_event_time "
        "ON sensor(resident, event_time)")


# ---- memory v1: 日画像基线 ----
def _mem_v1(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS daily (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        resident TEXT, date TEXT, summary TEXT,
        UNIQUE(resident, date))""")


# ---- memory v2: 把旧代码写死的“住户A”归并到当前住户 ----
def _mem_v2(conn):
    conn.execute(
        "INSERT OR IGNORE INTO daily (resident, date, summary) "
        "SELECT ?, date, summary FROM daily WHERE resident='住户A'",
        (RESIDENT,))
    conn.execute("DELETE FROM daily WHERE resident='住户A'")


# ---- memory v3: 硬指标 / 周报 / 住户档案 ----
def _mem_v3(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS daily_features (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        resident TEXT NOT NULL,
        date TEXT NOT NULL,
        door_open_count INTEGER DEFAULT 0,
        entry_exit_count INTEGER DEFAULT 0,
        long_open_count INTEGER DEFAULT 0,
        night_open_count INTEGER DEFAULT 0,
        first_activity_time TEXT,
        last_activity_time TEXT,
        raw_event_count INTEGER DEFAULT 0,
        status TEXT,
        abnormal INTEGER DEFAULT 0,
        computed_at TEXT,
        UNIQUE(resident, date))""")

    conn.execute("""CREATE TABLE IF NOT EXISTS weekly (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        resident TEXT NOT NULL,
        week_start TEXT NOT NULL,
        week_end TEXT NOT NULL,
        summary TEXT,
        report TEXT,
        metrics_json TEXT,
        created_at TEXT,
        UNIQUE(resident, week_end))""")

    conn.execute("""CREATE TABLE IF NOT EXISTS resident (
        resident TEXT PRIMARY KEY,
        display_name TEXT,
        living_alone INTEGER,
        sensor_scope TEXT,
        risk_notes TEXT,
        updated_at TEXT)""")

    conn.execute(
        "INSERT OR IGNORE INTO resident "
        "(resident, display_name, living_alone, sensor_scope, risk_notes, updated_at) "
        "VALUES (?,?,?,?,?,?)",
        (RESIDENT, RESIDENT, 1,
         f"客厅前门门磁（iHomeLab {RESIDENT} 数据集）",
         "独居；当前仅有门磁，无温湿度/摄像头；夜间开门与门久未关为主要风险信号。",
         datetime.now().strftime("%Y-%m-%d %H:%M:%S")))


_SENSOR_MIGRATIONS = {
    1: _sensor_v1,
    2: _sensor_v2,
    3: _sensor_v3,
    4: _sensor_v4,
}
_MEM_MIGRATIONS = {
    1: _mem_v1,
    2: _mem_v2,
    3: _mem_v3,
}


_sensor_ready = False
_mem_ready = False


def migrate_sensor():
    global _sensor_ready
    _migrate(SENSOR_DB, SENSOR_SCHEMA_VERSION, _SENSOR_MIGRATIONS)
    _sensor_ready = True


def migrate_mem():
    global _mem_ready
    _migrate(MEM_DB, MEM_SCHEMA_VERSION, _MEM_MIGRATIONS)
    _mem_ready = True


def migrate():
    """初始化/升级两个库。幂等，可重复调用。"""
    migrate_sensor()
    migrate_mem()


def sensor_conn():
    """拿 sensor 连接；第一次调用会自动建表/升级。"""
    if not _sensor_ready:
        migrate_sensor()
    return _connect(SENSOR_DB)


def mem_conn():
    """拿 memory 连接；第一次调用会自动建表/升级。"""
    if not _mem_ready:
        migrate_mem()
    return _connect(MEM_DB)
