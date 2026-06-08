from __future__ import annotations

import json
import os
import random
import secrets
import sqlite3
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import requests
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

load_dotenv()

try:
    import psutil
except ImportError:  # pragma: no cover - optional runtime dependency
    psutil = None

APP_NAME = "WestForge AI"
APP_SUBTITLE = "Private AI Infrastructure"
DEFAULT_MODEL = os.getenv("MODEL_NAME", "qwen2.5:3b")
ADMIN_KEY = os.getenv("ADMIN_KEY")
DB_PATH = os.path.join(os.path.dirname(__file__), "westforge_platform.sqlite3")
SEED_DEMO_DATA = os.getenv("SEED_DEMO_DATA", "1") != "0"

app = FastAPI(title="WestForge AI API", version="2.0.0")
app.state.active_model = DEFAULT_MODEL


class ChatRequest(BaseModel):
    message: str


class CreateKeyRequest(BaseModel):
    name: str
    limit: int = 100


class ActivateModelRequest(BaseModel):
    model: str


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=OFF")
    conn.execute("PRAGMA synchronous=OFF")
    return conn


def utc_now() -> datetime:
    return datetime.utcnow().replace(microsecond=0)


def iso_now() -> str:
    return utc_now().isoformat() + "Z"


def iso_at(delta_days: int = 0, minutes: int = 0) -> str:
    return (utc_now() + timedelta(days=delta_days, minutes=minutes)).isoformat() + "Z"


def table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {row[1] for row in rows}


def ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    if column not in table_columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def init_db() -> None:
    conn = db()
    cur = conn.cursor()

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS api_keys (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            key TEXT NOT NULL UNIQUE,
            active INTEGER DEFAULT 1,
            usage_count INTEGER DEFAULT 0,
            usage_limit INTEGER DEFAULT 100,
            created_at TEXT NOT NULL
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            role TEXT NOT NULL,
            active INTEGER DEFAULT 1,
            last_seen TEXT NOT NULL,
            requests INTEGER DEFAULT 0
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS usage_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            key_id INTEGER,
            user_name TEXT NOT NULL,
            model_name TEXT NOT NULL,
            endpoint TEXT NOT NULL,
            status INTEGER NOT NULL,
            tokens INTEGER NOT NULL,
            latency_ms INTEGER NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )

    ensure_column(conn, "api_keys", "revoked", "INTEGER DEFAULT 0")
    ensure_column(conn, "api_keys", "last_used_at", "TEXT")
    ensure_column(conn, "api_keys", "notes", "TEXT")

    conn.commit()
    if SEED_DEMO_DATA:
        seed_demo_data(conn)
    conn.close()


def seed_demo_data(conn: sqlite3.Connection) -> None:
    cur = conn.cursor()

    if cur.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        users = [
            ("Amina Karimova", "amina@westforge.ai", "Owner", 1, -1, 189),
            ("Rustam Yuldashev", "rustam@westforge.ai", "Admin", 1, 0, 146),
            ("Dilnoza Nur", "dilnoza@westforge.ai", "Developer", 1, 0, 134),
            ("Jahongir S.", "jahongir@westforge.ai", "Developer", 1, -2, 97),
            ("Madina T.", "madina@westforge.ai", "Analyst", 1, -1, 76),
            ("Azizbek K.", "azizbek@westforge.ai", "Support", 1, -3, 63),
            ("Lola H.", "lola@westforge.ai", "Viewer", 0, -8, 18),
            ("Sardor N.", "sardor@westforge.ai", "Viewer", 0, -12, 4),
        ]
        for name, email, role, active, last_seen_offset, requests_count in users:
            cur.execute(
                """
                INSERT INTO users (name, email, role, active, last_seen, requests)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (name, email, role, active, iso_at(last_seen_offset), requests_count),
            )

    if cur.execute("SELECT COUNT(*) FROM api_keys").fetchone()[0] == 0:
        demo_keys = [
            ("Platform Production", "westforge-ai-prod-" + secrets.token_hex(10), 1, 920, 1200, -14),
            ("Analytics Pipeline", "westforge-ai-analytics-" + secrets.token_hex(10), 1, 480, 800, -12),
            ("Mobile App", "westforge-ai-mobile-" + secrets.token_hex(10), 1, 263, 400, -9),
            ("Sandbox", "westforge-ai-sandbox-" + secrets.token_hex(10), 0, 38, 100, -22),
        ]
        for name, key, active, usage_count, usage_limit, created_offset in demo_keys:
            cur.execute(
                """
                INSERT INTO api_keys (name, key, active, usage_count, usage_limit, created_at, revoked, notes)
                VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    name,
                    key,
                    active,
                    usage_count,
                    usage_limit,
                    iso_at(created_offset),
                    "Production ready" if active else "Paused",
                ),
            )

    if cur.execute("SELECT COUNT(*) FROM usage_logs").fetchone()[0] == 0:
        keys = cur.execute("SELECT id, name FROM api_keys ORDER BY id").fetchall()
        users = cur.execute("SELECT name FROM users ORDER BY id").fetchall()
        models = ["qwen2.5:3b", "deepseek", "llama", "qwen2.5:3b"]
        random.seed(7)

        for day in range(7, -1, -1):
            day_base = utc_now() - timedelta(days=day)
            for _ in range(random.randint(8, 18)):
                key_row = random.choice(keys)
                user_row = random.choice(users)
                model_name = random.choice(models)
                endpoint = random.choice(["/ai/chat", "/ai/chat", "/ai/chat", "/admin/keys"])
                status = random.choices([200, 200, 200, 429, 500], weights=[60, 20, 10, 6, 4])[0]
                tokens = random.randint(420, 6200)
                latency = random.randint(70, 1320)
                timestamp = (day_base + timedelta(minutes=random.randint(0, 1439))).replace(microsecond=0)
                cur.execute(
                    """
                    INSERT INTO usage_logs (key_id, user_name, model_name, endpoint, status, tokens, latency_ms, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        key_row["id"],
                        user_row["name"],
                        model_name,
                        endpoint,
                        status,
                        tokens,
                        latency,
                        timestamp.isoformat() + "Z",
                    ),
                )

        usage_rows = cur.execute(
            """
            SELECT key_id, COUNT(*) AS usage_count, MAX(created_at) AS last_used_at
            FROM usage_logs
            WHERE key_id IS NOT NULL
            GROUP BY key_id
            """
        ).fetchall()

        for row in usage_rows:
            cur.execute(
                "UPDATE api_keys SET usage_count = ?, last_used_at = ? WHERE id = ?",
                (row["usage_count"], row["last_used_at"], row["key_id"]),
            )

    conn.commit()


def check_admin_key(x_admin_key: Optional[str]) -> None:
    if not ADMIN_KEY:
        raise HTTPException(status_code=500, detail="ADMIN_KEY is not configured")
    if x_admin_key != ADMIN_KEY:
        raise HTTPException(status_code=401, detail="Invalid admin key")


def active_model() -> str:
    return app.state.active_model


def set_active_model(model_name: str) -> None:
    app.state.active_model = model_name


def mask_key(value: str) -> str:
    if len(value) <= 16:
        return value
    return f"{value[:12]}...{value[-6:]}"


def friendly_number(value: int | float) -> str:
    n = float(value)
    if n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.1f}B"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    if n.is_integer():
        return str(int(n))
    return f"{n:.1f}"


def percent_change(current: int | float, previous: int | float) -> float:
    if previous <= 0:
        return 100.0 if current > 0 else 0.0
    return round(((current - previous) / previous) * 100.0, 1)


def safe_percent(value: float) -> float:
    return max(0.0, min(100.0, round(value, 1)))


def recent_days(days: int) -> List[str]:
    today = utc_now().date()
    return [(today - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]


def series_for_dates(conn: sqlite3.Connection, table: str, date_column: str, value_expr: str, days: int = 7) -> List[Dict[str, Any]]:
    labels = recent_days(days)
    series: List[Dict[str, Any]] = []
    for day in labels:
        row = conn.execute(
            f"""
            SELECT COALESCE(SUM({value_expr}), 0) AS total
            FROM {table}
            WHERE substr({date_column}, 1, 10) = ?
            """,
            (day,),
        ).fetchone()
        series.append({"label": day[5:], "value": int(row["total"] or 0)})
    return series


def count_series(conn: sqlite3.Connection, table: str, date_column: str, days: int = 7, where: str = "1=1") -> List[Dict[str, Any]]:
    labels = recent_days(days)
    series: List[Dict[str, Any]] = []
    for day in labels:
        row = conn.execute(
            f"""
            SELECT COUNT(*) AS total
            FROM {table}
            WHERE substr({date_column}, 1, 10) = ? AND {where}
            """,
            (day,),
        ).fetchone()
        series.append({"label": day[5:], "value": int(row["total"] or 0)})
    return series


def get_key_rows(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, name, key, active, revoked, usage_count, usage_limit, created_at, last_used_at, notes
        FROM api_keys
        ORDER BY created_at DESC, id DESC
        """
    ).fetchall()

    keys: List[Dict[str, Any]] = []
    for row in rows:
        usage_limit = int(row["usage_limit"] or 0)
        usage_count = int(row["usage_count"] or 0)
        progress = safe_percent((usage_count / usage_limit) * 100.0) if usage_limit else 0.0
        is_active = bool(row["active"]) and not bool(row["revoked"])
        status = "active" if is_active else "revoked" if row["revoked"] else "inactive"
        keys.append(
            {
                "id": row["id"],
                "name": row["name"],
                "key": row["key"],
                "masked_key": mask_key(row["key"]),
                "active": is_active,
                "revoked": bool(row["revoked"]),
                "status": status,
                "usage_count": usage_count,
                "usage_limit": usage_limit,
                "usage_percent": progress,
                "created_at": row["created_at"],
                "last_used_at": row["last_used_at"],
                "notes": row["notes"],
            }
        )
    return keys


def get_users(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, name, email, role, active, last_seen, requests
        FROM users
        ORDER BY active DESC, requests DESC, id ASC
        """
    ).fetchall()
    return [
        {
            "id": row["id"],
            "name": row["name"],
            "email": row["email"],
            "role": row["role"],
            "active": bool(row["active"]),
            "last_seen": row["last_seen"],
            "requests": int(row["requests"] or 0),
        }
        for row in rows
    ]


def get_logs(conn: sqlite3.Connection, limit: int = 40) -> List[Dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, key_id, user_name, model_name, endpoint, status, tokens, latency_ms, created_at
        FROM usage_logs
        ORDER BY created_at DESC, id DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [
        {
            "id": row["id"],
            "key_id": row["key_id"],
            "user_name": row["user_name"],
            "model_name": row["model_name"],
            "endpoint": row["endpoint"],
            "status": int(row["status"]),
            "tokens": int(row["tokens"]),
            "latency_ms": int(row["latency_ms"]),
            "created_at": row["created_at"],
        }
        for row in rows
    ]


def get_models(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    active = active_model()
    rows = conn.execute(
        """
        SELECT model_name, COUNT(*) AS requests, AVG(latency_ms) AS avg_latency
        FROM usage_logs
        GROUP BY model_name
        """
    ).fetchall()
    usage_map = {row["model_name"]: row for row in rows}

    catalog = [
        {
            "name": "Qwen 2.5 3B",
            "slug": "qwen2.5:3b",
            "memory": "4.8 GB / 8 GB",
            "requests_hint": "Optimized for balanced chat and code.",
        },
        {
            "name": "DeepSeek",
            "slug": "deepseek",
            "memory": "6.1 GB / 12 GB",
            "requests_hint": "Strong reasoning and long-context workflows.",
        },
        {
            "name": "Llama",
            "slug": "llama",
            "memory": "5.2 GB / 8 GB",
            "requests_hint": "Reliable general-purpose model for production.",
        },
        {
            "name": "Future Models",
            "slug": "future-models",
            "memory": "Reserved capacity",
            "requests_hint": "Incoming research models and private fine-tunes.",
            "planned": True,
        },
    ]

    models: List[Dict[str, Any]] = []
    for item in catalog:
        usage = usage_map.get(item["slug"])
        requests_count = int(usage["requests"]) if usage else 0
        latency_value = round(float(usage["avg_latency"]), 0) if usage and usage["avg_latency"] is not None else None
        models.append(
            {
                "name": item["name"],
                "slug": item["slug"],
                "memory": item["memory"],
                "requests": requests_count,
                "avg_latency": latency_value,
                "status": "Active" if item["slug"] == active else "Standby" if not item.get("planned") else "Planned",
                "active": item["slug"] == active,
                "planned": bool(item.get("planned")),
                "requests_hint": item["requests_hint"],
            }
        )
    return models


def get_analytics(conn: sqlite3.Connection) -> Dict[str, Any]:
    days = recent_days(7)
    request_series = count_series(conn, "usage_logs", "created_at")
    token_series = series_for_dates(conn, "usage_logs", "created_at", "tokens")
    error_rate_series: List[Dict[str, Any]] = []
    latency_series: List[Dict[str, Any]] = []
    active_user_series: List[Dict[str, Any]] = []

    for day in days:
        day_logs = conn.execute(
            """
            SELECT status, latency_ms, user_name
            FROM usage_logs
            WHERE substr(created_at, 1, 10) = ?
            """,
            (day,),
        ).fetchall()

        total = len(day_logs)
        errors = sum(1 for row in day_logs if int(row["status"]) >= 400)
        latency_avg = round(sum(int(row["latency_ms"]) for row in day_logs) / total, 0) if total else 0
        unique_users = len({row["user_name"] for row in day_logs})

        error_rate_series.append({"label": day[5:], "value": round((errors / total) * 100.0, 1) if total else 0.0})
        latency_series.append({"label": day[5:], "value": int(latency_avg)})
        active_user_series.append({"label": day[5:], "value": unique_users})

    top_users = conn.execute(
        """
        SELECT user_name, COUNT(*) AS requests, SUM(tokens) AS tokens, AVG(latency_ms) AS latency
        FROM usage_logs
        GROUP BY user_name
        ORDER BY requests DESC, tokens DESC
        LIMIT 5
        """
    ).fetchall()

    top_users_payload = [
        {
            "name": row["user_name"],
            "requests": int(row["requests"] or 0),
            "tokens": int(row["tokens"] or 0),
            "latency": round(float(row["latency"] or 0), 0),
        }
        for row in top_users
    ]

    errors_total = conn.execute("SELECT COUNT(*) AS total FROM usage_logs WHERE status >= 400").fetchone()["total"]
    total_requests = conn.execute("SELECT COUNT(*) AS total FROM usage_logs").fetchone()["total"] or 0
    error_rate = round((errors_total / total_requests) * 100.0, 1) if total_requests else 0.0
    avg_latency = conn.execute("SELECT AVG(latency_ms) AS avg_latency FROM usage_logs").fetchone()["avg_latency"] or 0

    return {
        "requests_per_day": request_series,
        "token_consumption": token_series,
        "error_rate_series": error_rate_series,
        "latency_series": latency_series,
        "active_users_series": active_user_series,
        "top_users": top_users_payload,
        "summary": {
            "error_rate": error_rate,
            "average_latency": round(float(avg_latency), 0),
        },
    }


def get_health_payload(conn: sqlite3.Connection) -> Dict[str, Any]:
    api_online = True
    ollama_online = False
    ollama_detail = "Unavailable"
    try:
        response = requests.get("http://localhost:11434/api/version", timeout=1.5)
        response.raise_for_status()
        ollama_online = True
        ollama_detail = response.json().get("version", "Connected")
    except Exception:
        ollama_online = False

    if psutil:
        cpu = round(float(psutil.cpu_percent(interval=0.1)), 1)
        ram = round(float(psutil.virtual_memory().percent), 1)
        disk_root = os.path.dirname(os.path.abspath(DB_PATH)) or os.getcwd()
        disk = round(float(psutil.disk_usage(disk_root).percent), 1)
    else:
        cpu = 42.0
        ram = 61.0
        disk = 48.0

    recent_connections = conn.execute(
        """
        SELECT COUNT(*) AS total
        FROM usage_logs
        WHERE created_at >= ?
        """,
        ((utc_now() - timedelta(hours=24)).isoformat() + "Z",),
    ).fetchone()["total"] or 0

    active_connections = max(3, int(recent_connections))

    def status_for_percent(value: float) -> str:
        if value < 65:
            return "healthy"
        if value < 85:
            return "warning"
        return "critical"

    return {
        "api": {"status": "online" if api_online else "offline", "label": "API Status"},
        "ollama": {
            "status": "online" if ollama_online else "offline",
            "label": "Ollama Status",
            "detail": ollama_detail,
        },
        "metrics": [
            {"label": "CPU Usage", "value": cpu, "status": status_for_percent(cpu)},
            {"label": "RAM Usage", "value": ram, "status": status_for_percent(ram)},
            {"label": "Disk Usage", "value": disk, "status": status_for_percent(disk)},
            {"label": "Active Connections", "value": active_connections, "status": "healthy" if active_connections < 40 else "warning"},
        ],
    }


def get_dashboard_payload(conn: sqlite3.Connection) -> Dict[str, Any]:
    keys = get_key_rows(conn)
    users = get_users(conn)
    logs = get_logs(conn, limit=12)
    analytics = get_analytics(conn)

    total_keys = len(keys)
    active_users = sum(1 for user in users if user["active"])
    total_requests = sum(key["usage_count"] for key in keys)
    total_tokens = conn.execute("SELECT COALESCE(SUM(tokens), 0) AS total FROM usage_logs").fetchone()["total"] or 0

    key_trend = count_series(conn, "api_keys", "created_at")
    request_trend = count_series(conn, "usage_logs", "created_at")
    token_trend = series_for_dates(conn, "usage_logs", "created_at", "tokens")
    active_user_trend = active_users_trend(conn)

    stats = [
        {
            "id": "total_api_keys",
            "label": "Total API Keys",
            "value": total_keys,
            "growth": percentage_label(key_trend),
            "trend": [item["value"] for item in key_trend],
            "icon": "key",
        },
        {
            "id": "active_users",
            "label": "Active Users",
            "value": active_users,
            "growth": percentage_label(active_user_trend),
            "trend": [item["value"] for item in active_user_trend],
            "icon": "users",
        },
        {
            "id": "total_requests",
            "label": "Total Requests",
            "value": total_requests,
            "growth": percentage_label(request_trend),
            "trend": [item["value"] for item in request_trend],
            "icon": "activity",
        },
        {
            "id": "tokens_processed",
            "label": "AI Tokens Processed",
            "value": total_tokens,
            "growth": percentage_label(token_trend),
            "trend": [item["value"] for item in token_trend],
            "icon": "spark",
        },
    ]

    return {
        "branding": {"name": APP_NAME, "subtitle": APP_SUBTITLE},
        "current_model": active_model(),
        "stats": stats,
        "keys": keys,
        "users": users,
        "models": get_models(conn),
        "analytics": analytics,
        "health": get_health_payload(conn),
        "logs": logs,
        "recent_activity": build_recent_activity(logs),
    }


def active_users_trend(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    days = recent_days(7)
    trend: List[Dict[str, Any]] = []
    for day in days:
        row = conn.execute(
            """
            SELECT COUNT(DISTINCT user_name) AS total
            FROM usage_logs
            WHERE substr(created_at, 1, 10) = ?
            """,
            (day,),
        ).fetchone()
        trend.append({"label": day[5:], "value": int(row["total"] or 0)})
    return trend


def percentage_label(trend: List[Dict[str, Any]]) -> str:
    if len(trend) < 2:
        return "+0.0%"
    growth = percent_change(trend[-1]["value"], trend[-2]["value"])
    prefix = "+" if growth > 0 else ""
    return f"{prefix}{growth:.1f}%"


def build_recent_activity(logs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for log in logs[:6]:
        if log["status"] >= 400:
            tone = "warning" if log["status"] < 500 else "danger"
            verb = "issue"
        else:
            tone = "success"
            verb = "request"
        items.append(
            {
                "title": f"{log['user_name']} generated a {verb}",
                "subtitle": f"{log['model_name']} on {log['endpoint']}  |  {log['tokens']} tokens  |  {log['latency_ms']} ms",
                "status": log["status"],
                "tone": tone,
                "time": log["created_at"],
            }
        )
    return items


def record_usage_log(
    *,
    key_id: Optional[int],
    user_name: str,
    model_name: str,
    endpoint: str,
    status: int,
    tokens: int,
    latency_ms: int,
) -> None:
    conn = db()
    conn.execute(
        """
        INSERT INTO usage_logs (key_id, user_name, model_name, endpoint, status, tokens, latency_ms, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (key_id, user_name, model_name, endpoint, status, tokens, latency_ms, iso_now()),
    )
    conn.commit()
    conn.close()


def fetch_api_key_row(conn: sqlite3.Connection, api_key: str) -> sqlite3.Row:
    row = conn.execute(
        """
        SELECT id, name, active, revoked, usage_count, usage_limit, key
        FROM api_keys
        WHERE key = ?
        """,
        (api_key,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=401, detail="Invalid API key")
    if not bool(row["active"]) or bool(row["revoked"]):
        raise HTTPException(status_code=403, detail="API key disabled")
    if int(row["usage_count"] or 0) >= int(row["usage_limit"] or 0):
        raise HTTPException(status_code=429, detail="API key limit reached")
    return row


def increment_api_key_usage(conn: sqlite3.Connection, key_id: int) -> None:
    conn.execute(
        """
        UPDATE api_keys
        SET usage_count = usage_count + 1,
            last_used_at = ?
        WHERE id = ?
        """,
        (iso_now(), key_id),
    )


def estimate_tokens(prompt: str, answer: str) -> int:
    return max(64, int((len(prompt) + len(answer)) / 3.8))


def app_logo_html() -> str:
    return """
    <div class="brand-mark">
      <span>WF</span>
    </div>
    """


def render_admin_html() -> str:
    return ADMIN_TEMPLATE.replace("__APP_NAME__", APP_NAME).replace("__APP_SUBTITLE__", APP_SUBTITLE).replace("__INITIAL_MODEL__", active_model())


@app.get("/")
def root() -> Dict[str, str]:
    return {
        "status": "online",
        "service": APP_NAME,
        "model": active_model(),
    }


@app.get("/health")
def health() -> Dict[str, str]:
    return {"status": "healthy"}


@app.get("/admin", response_class=HTMLResponse)
def admin_panel() -> HTMLResponse:
    return HTMLResponse(render_admin_html())


@app.get("/admin/bootstrap")
def admin_bootstrap(x_admin_key: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    check_admin_key(x_admin_key)
    conn = db()
    payload = get_dashboard_payload(conn)
    conn.close()
    return payload


@app.post("/admin/create-key")
def create_key(data: CreateKeyRequest, x_admin_key: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    check_admin_key(x_admin_key)
    new_key = "westforge-ai-" + secrets.token_hex(12)

    conn = db()
    conn.execute(
        """
        INSERT INTO api_keys (name, key, usage_limit, created_at, active, revoked, usage_count, last_used_at, notes)
        VALUES (?, ?, ?, ?, 1, 0, 0, NULL, ?)
        """,
        (data.name, new_key, data.limit, iso_now(), "Newly created"),
    )
    conn.commit()
    conn.close()

    return {
        "success": True,
        "name": data.name,
        "api_key": new_key,
        "limit": data.limit,
    }


@app.get("/admin/keys")
def list_keys(x_admin_key: Optional[str] = Header(default=None)) -> List[Dict[str, Any]]:
    check_admin_key(x_admin_key)
    conn = db()
    keys = get_key_rows(conn)
    conn.close()
    return keys


@app.post("/admin/disable-key/{key_id}")
def disable_key(key_id: int, x_admin_key: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    check_admin_key(x_admin_key)
    conn = db()
    conn.execute(
        """
        UPDATE api_keys
        SET active = 0,
            notes = COALESCE(notes, 'Paused')
        WHERE id = ? AND revoked = 0
        """,
        (key_id,),
    )
    conn.commit()
    conn.close()
    return {"success": True, "message": "API key disabled"}


@app.post("/admin/enable-key/{key_id}")
def enable_key(key_id: int, x_admin_key: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    check_admin_key(x_admin_key)
    conn = db()
    conn.execute(
        """
        UPDATE api_keys
        SET active = 1,
            notes = COALESCE(notes, 'Active')
        WHERE id = ? AND revoked = 0
        """,
        (key_id,),
    )
    conn.commit()
    conn.close()
    return {"success": True, "message": "API key enabled"}


@app.post("/admin/revoke-key/{key_id}")
def revoke_key(key_id: int, x_admin_key: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    check_admin_key(x_admin_key)
    conn = db()
    conn.execute(
        """
        UPDATE api_keys
        SET active = 0,
            revoked = 1,
            notes = 'Revoked'
        WHERE id = ?
        """,
        (key_id,),
    )
    conn.commit()
    conn.close()
    return {"success": True, "message": "API key revoked"}


@app.post("/admin/models/activate")
def activate_model(data: ActivateModelRequest, x_admin_key: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    check_admin_key(x_admin_key)
    allowed = {"qwen2.5:3b", "deepseek", "llama"}
    if data.model not in allowed:
        raise HTTPException(status_code=400, detail="Model is not available yet")
    set_active_model(data.model)
    return {"success": True, "model": data.model}


@app.get("/admin/data/models")
def admin_models(x_admin_key: Optional[str] = Header(default=None)) -> List[Dict[str, Any]]:
    check_admin_key(x_admin_key)
    conn = db()
    models = get_models(conn)
    conn.close()
    return models


@app.get("/admin/data/analytics")
def admin_analytics(x_admin_key: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    check_admin_key(x_admin_key)
    conn = db()
    analytics = get_analytics(conn)
    conn.close()
    return analytics


@app.get("/admin/data/health")
def admin_health(x_admin_key: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    check_admin_key(x_admin_key)
    conn = db()
    health_payload = get_health_payload(conn)
    conn.close()
    return health_payload


@app.get("/admin/data/logs")
def admin_logs(x_admin_key: Optional[str] = Header(default=None)) -> List[Dict[str, Any]]:
    check_admin_key(x_admin_key)
    conn = db()
    logs = get_logs(conn, limit=60)
    conn.close()
    return logs


@app.get("/admin/data/users")
def admin_users(x_admin_key: Optional[str] = Header(default=None)) -> List[Dict[str, Any]]:
    check_admin_key(x_admin_key)
    conn = db()
    users = get_users(conn)
    conn.close()
    return users


@app.post("/ai/chat")
def ai_chat(data: ChatRequest, x_api_key: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    if not x_api_key:
        raise HTTPException(status_code=401, detail="Missing API key")

    conn = db()
    api_key_row = fetch_api_key_row(conn, x_api_key)
    increment_api_key_usage(conn, int(api_key_row["id"]))
    conn.commit()
    conn.close()

    started_at = datetime.utcnow()
    model_name = active_model()

    try:
        response = requests.post(
            "http://localhost:11434/api/chat",
            json={
                "model": model_name,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "You are WestForge AI Assistant. "
                            "Answer clearly and helpfully. "
                            "Respond in the same language as the user."
                        ),
                    },
                    {
                        "role": "user",
                        "content": data.message,
                    },
                ],
                "stream": False,
            },
            timeout=120,
        )
        response.raise_for_status()
        result = response.json()
        answer = result["message"]["content"]
        latency_ms = int((datetime.utcnow() - started_at).total_seconds() * 1000)
        tokens = estimate_tokens(data.message, answer)
        record_usage_log(
            key_id=int(api_key_row["id"]),
            user_name=api_key_row["name"],
            model_name=model_name,
            endpoint="/ai/chat",
            status=200,
            tokens=tokens,
            latency_ms=latency_ms,
        )
        return {
            "success": True,
            "user": api_key_row["name"],
            "model": model_name,
            "answer": answer,
        }
    except Exception as exc:
        latency_ms = int((datetime.utcnow() - started_at).total_seconds() * 1000)
        record_usage_log(
            key_id=int(api_key_row["id"]),
            user_name=api_key_row["name"],
            model_name=model_name,
            endpoint="/ai/chat",
            status=500,
            tokens=0,
            latency_ms=latency_ms,
        )
        raise HTTPException(status_code=500, detail=str(exc))


ADMIN_TEMPLATE = r"""
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>__APP_NAME__ Admin</title>
  <style>
    :root {
      color-scheme: dark;
      --bg: #0a0a0a;
      --bg-2: #0f1115;
      --panel: rgba(18, 20, 24, 0.74);
      --panel-strong: rgba(14, 16, 20, 0.94);
      --border: rgba(255, 255, 255, 0.08);
      --border-strong: rgba(255, 255, 255, 0.12);
      --text: #f5f7fb;
      --muted: #9aa4b2;
      --muted-2: #6f7a88;
      --accent: #34d399;
      --accent-soft: rgba(52, 211, 153, 0.16);
      --accent-strong: #10b981;
      --success: #22c55e;
      --warning: #f59e0b;
      --danger: #f43f5e;
      --shadow: 0 30px 90px rgba(0, 0, 0, 0.45);
      --radius-xl: 28px;
      --radius-lg: 22px;
      --radius-md: 16px;
      --radius-sm: 12px;
      --sidebar: 292px;
      --topbar: 76px;
      --ease: 180ms cubic-bezier(.2, .8, .2, 1);
      font-synthesis-weight: none;
      text-rendering: geometricPrecision;
    }

    * { box-sizing: border-box; }
    html, body { height: 100%; }
    body {
      margin: 0;
      background:
        radial-gradient(circle at 18% 8%, rgba(52, 211, 153, 0.12), transparent 24%),
        radial-gradient(circle at 84% 14%, rgba(16, 185, 129, 0.08), transparent 22%),
        linear-gradient(180deg, #0a0a0a 0%, #0b0c0f 46%, #09090b 100%);
      color: var(--text);
      font-family: "Space Grotesk", "Sora", "Trebuchet MS", sans-serif;
      overflow-x: hidden;
    }

    a { color: inherit; text-decoration: none; }
    button, input, select, textarea {
      font: inherit;
      color: inherit;
    }

    .app {
      min-height: 100vh;
      display: grid;
      grid-template-columns: var(--sidebar) minmax(0, 1fr);
    }

    .sidebar {
      position: sticky;
      top: 0;
      height: 100vh;
      padding: 22px 18px;
      border-right: 1px solid rgba(255, 255, 255, 0.06);
      background: linear-gradient(180deg, rgba(12, 12, 14, 0.94), rgba(8, 8, 10, 0.92));
      backdrop-filter: blur(24px);
    }

    .brand {
      display: flex;
      align-items: center;
      gap: 14px;
      padding: 10px 12px 18px;
      margin-bottom: 18px;
    }

    .brand-mark {
      width: 44px;
      height: 44px;
      border-radius: 16px;
      display: grid;
      place-items: center;
      background:
        linear-gradient(135deg, rgba(52, 211, 153, 0.28), rgba(16, 185, 129, 0.16)),
        rgba(255, 255, 255, 0.03);
      border: 1px solid rgba(52, 211, 153, 0.26);
      box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.08);
      font-weight: 700;
      color: #bff7de;
      letter-spacing: 0.04em;
      font-size: 0.88rem;
    }

    .brand h1 {
      margin: 0;
      font-size: 1.05rem;
      letter-spacing: 0.02em;
    }

    .brand p {
      margin: 4px 0 0;
      color: var(--muted);
      font-size: 0.82rem;
    }

    .nav {
      display: grid;
      gap: 6px;
      padding: 8px;
    }

    .nav button {
      width: 100%;
      border: 0;
      border-radius: 16px;
      display: flex;
      align-items: center;
      gap: 12px;
      padding: 13px 14px;
      background: transparent;
      color: var(--muted);
      cursor: pointer;
      transition: transform var(--ease), background var(--ease), color var(--ease), border-color var(--ease);
      border: 1px solid transparent;
      text-align: left;
    }

    .nav button:hover {
      background: rgba(255, 255, 255, 0.03);
      color: var(--text);
      transform: translateX(2px);
      border-color: rgba(255, 255, 255, 0.06);
    }

    .nav button.active {
      color: var(--text);
      background: linear-gradient(135deg, rgba(52, 211, 153, 0.14), rgba(255, 255, 255, 0.02));
      border-color: rgba(52, 211, 153, 0.18);
      box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.05);
    }

    .nav-icon {
      width: 18px;
      height: 18px;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      opacity: 0.95;
    }

    .sidebar-footer {
      position: absolute;
      left: 18px;
      right: 18px;
      bottom: 18px;
      padding: 16px;
      border-radius: 20px;
      border: 1px solid rgba(255, 255, 255, 0.08);
      background: linear-gradient(180deg, rgba(255, 255, 255, 0.03), rgba(255, 255, 255, 0.01));
      color: var(--muted);
      box-shadow: var(--shadow);
    }

    .sidebar-footer strong {
      display: block;
      color: var(--text);
      margin-bottom: 6px;
    }

    .main {
      min-width: 0;
      padding: 18px 18px 24px;
    }

    .topbar {
      position: sticky;
      top: 0;
      z-index: 20;
      height: var(--topbar);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 18px;
      padding: 0 18px;
      margin-bottom: 18px;
      border-radius: 24px;
      border: 1px solid rgba(255, 255, 255, 0.07);
      background: rgba(12, 13, 15, 0.72);
      backdrop-filter: blur(22px);
      box-shadow: var(--shadow);
    }

    .topbar-left, .topbar-right {
      display: flex;
      align-items: center;
      gap: 12px;
      min-width: 0;
    }

    .title-stack {
      display: flex;
      flex-direction: column;
      gap: 2px;
      min-width: 0;
    }

    .title-stack h2 {
      margin: 0;
      font-size: 1.02rem;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .title-stack p {
      margin: 0;
      color: var(--muted);
      font-size: 0.8rem;
    }

    .pill {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      padding: 9px 12px;
      border-radius: 999px;
      border: 1px solid rgba(255, 255, 255, 0.08);
      background: rgba(255, 255, 255, 0.03);
      color: var(--text);
      font-size: 0.84rem;
      white-space: nowrap;
    }

    .pill .dot {
      width: 8px;
      height: 8px;
      border-radius: 999px;
      background: var(--accent);
      box-shadow: 0 0 0 4px rgba(52, 211, 153, 0.12);
    }

    .pill.warning .dot { background: var(--warning); box-shadow: 0 0 0 4px rgba(245, 158, 11, 0.12); }
    .pill.danger .dot { background: var(--danger); box-shadow: 0 0 0 4px rgba(244, 63, 94, 0.12); }

    .profile {
      position: relative;
    }

    .avatar-btn {
      border: 0;
      border-radius: 18px;
      display: flex;
      align-items: center;
      gap: 10px;
      padding: 8px 12px 8px 8px;
      cursor: pointer;
      background: rgba(255, 255, 255, 0.04);
      border: 1px solid rgba(255, 255, 255, 0.08);
      transition: transform var(--ease), background var(--ease);
    }

    .avatar-btn:hover { transform: translateY(-1px); background: rgba(255, 255, 255, 0.06); }

    .avatar {
      width: 34px;
      height: 34px;
      border-radius: 12px;
      background: linear-gradient(135deg, rgba(52, 211, 153, 0.3), rgba(16, 185, 129, 0.16));
      border: 1px solid rgba(52, 211, 153, 0.26);
      display: grid;
      place-items: center;
      font-weight: 700;
      color: #c8ffe7;
    }

    .avatar-meta {
      display: flex;
      flex-direction: column;
      align-items: flex-start;
      gap: 1px;
      text-align: left;
    }

    .avatar-meta span:first-child {
      font-size: 0.84rem;
      color: var(--text);
    }

    .avatar-meta span:last-child {
      font-size: 0.74rem;
      color: var(--muted);
    }

    .dropdown {
      position: absolute;
      top: calc(100% + 12px);
      right: 0;
      width: 320px;
      padding: 14px;
      border-radius: 22px;
      border: 1px solid rgba(255, 255, 255, 0.09);
      background: rgba(12, 13, 15, 0.95);
      box-shadow: var(--shadow);
      backdrop-filter: blur(24px);
      display: none;
    }

    .dropdown.open { display: block; }

    .dropdown h4 {
      margin: 0 0 6px;
      font-size: 0.92rem;
    }

    .dropdown p {
      margin: 0 0 12px;
      color: var(--muted);
      font-size: 0.82rem;
    }

    .field {
      display: grid;
      gap: 8px;
      margin-bottom: 12px;
    }

    .field label {
      color: var(--muted);
      font-size: 0.76rem;
      text-transform: uppercase;
      letter-spacing: 0.08em;
    }

    .field input, .field select, .field textarea {
      width: 100%;
      border-radius: 14px;
      border: 1px solid rgba(255, 255, 255, 0.08);
      background: rgba(255, 255, 255, 0.04);
      padding: 12px 14px;
      outline: none;
      transition: border-color var(--ease), box-shadow var(--ease), background var(--ease);
    }

    .field input:focus, .field select:focus, .field textarea:focus {
      border-color: rgba(52, 211, 153, 0.36);
      box-shadow: 0 0 0 4px rgba(52, 211, 153, 0.12);
      background: rgba(255, 255, 255, 0.055);
    }

    .grid {
      display: grid;
      gap: 18px;
    }

    .stats-grid {
      grid-template-columns: repeat(4, minmax(0, 1fr));
    }

    .two-col {
      grid-template-columns: minmax(0, 1.45fr) minmax(320px, 0.85fr);
      align-items: start;
    }

    .three-col {
      grid-template-columns: repeat(3, minmax(0, 1fr));
    }

    .panel {
      position: relative;
      border-radius: var(--radius-xl);
      background: linear-gradient(180deg, rgba(18, 20, 24, 0.86), rgba(12, 13, 16, 0.78));
      border: 1px solid rgba(255, 255, 255, 0.08);
      box-shadow: var(--shadow);
      backdrop-filter: blur(26px);
      overflow: hidden;
    }

    .panel::before {
      content: "";
      position: absolute;
      inset: 0;
      background: linear-gradient(135deg, rgba(255, 255, 255, 0.04), transparent 26%, transparent 72%, rgba(52, 211, 153, 0.05));
      pointer-events: none;
    }

    .panel-inner {
      position: relative;
      z-index: 1;
      padding: 22px;
    }

    .stat-head {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 18px;
    }

    .stat-label {
      color: var(--muted);
      font-size: 0.8rem;
      margin-bottom: 6px;
    }

    .stat-value {
      font-size: 2rem;
      letter-spacing: -0.03em;
      font-weight: 700;
      margin-bottom: 4px;
    }

    .stat-growth {
      color: var(--accent);
      font-size: 0.82rem;
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }

    .trend {
      margin-top: 18px;
      height: 44px;
    }

    .trend svg {
      width: 100%;
      height: 100%;
      display: block;
    }

    .section-title {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      margin-bottom: 16px;
    }

    .section-title h3 {
      margin: 0;
      font-size: 1rem;
      letter-spacing: -0.01em;
    }

    .section-title p {
      margin: 2px 0 0;
      color: var(--muted);
      font-size: 0.82rem;
    }

    .section-title .meta {
      color: var(--muted);
      font-size: 0.82rem;
    }

    .button-row {
      display: flex;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
    }

    .btn {
      border: 0;
      cursor: pointer;
      border-radius: 14px;
      padding: 11px 14px;
      font-weight: 600;
      transition: transform var(--ease), background var(--ease), border-color var(--ease), opacity var(--ease);
      display: inline-flex;
      align-items: center;
      gap: 10px;
    }

    .btn:hover { transform: translateY(-1px); }
    .btn:disabled { opacity: 0.5; cursor: not-allowed; transform: none; }

    .btn-primary {
      background: linear-gradient(135deg, rgba(52, 211, 153, 0.94), rgba(16, 185, 129, 0.88));
      color: #05110b;
      box-shadow: 0 10px 28px rgba(16, 185, 129, 0.16);
    }

    .btn-secondary {
      color: var(--text);
      background: rgba(255, 255, 255, 0.04);
      border: 1px solid rgba(255, 255, 255, 0.08);
    }

    .btn-danger {
      color: #ffe4ea;
      background: rgba(244, 63, 94, 0.14);
      border: 1px solid rgba(244, 63, 94, 0.22);
    }

    .btn-ghost {
      color: var(--muted);
      background: transparent;
      border: 1px solid rgba(255, 255, 255, 0.08);
    }

    .page {
      display: none;
      opacity: 0;
      transform: translateY(8px);
      transition: opacity 220ms ease, transform 220ms ease;
    }

    .page.active {
      display: block;
      opacity: 1;
      transform: translateY(0);
    }

    .hero {
      display: grid;
      grid-template-columns: minmax(0, 1.4fr) minmax(340px, 0.8fr);
      gap: 18px;
      margin-bottom: 18px;
    }

    .hero-copy {
      min-height: 240px;
      padding: 28px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      border-radius: 30px;
      background:
        radial-gradient(circle at 85% 18%, rgba(52, 211, 153, 0.18), transparent 18%),
        radial-gradient(circle at 16% 18%, rgba(16, 185, 129, 0.14), transparent 16%),
        linear-gradient(135deg, rgba(20, 24, 26, 0.96), rgba(10, 10, 12, 0.92));
      border: 1px solid rgba(255, 255, 255, 0.08);
      box-shadow: var(--shadow);
      position: relative;
      overflow: hidden;
    }

    .hero-copy::after {
      content: "";
      position: absolute;
      inset: auto -10% -22% auto;
      width: 220px;
      height: 220px;
      background: radial-gradient(circle, rgba(52, 211, 153, 0.12), transparent 65%);
      pointer-events: none;
    }

    .eyebrow {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      color: var(--accent);
      letter-spacing: 0.12em;
      text-transform: uppercase;
      font-size: 0.72rem;
      margin-bottom: 10px;
    }

    .hero h2 {
      margin: 0;
      font-size: clamp(2rem, 3vw, 3.4rem);
      letter-spacing: -0.05em;
      line-height: 1;
      max-width: 12ch;
    }

    .hero p {
      margin: 16px 0 0;
      max-width: 58ch;
      color: var(--muted);
      line-height: 1.6;
      font-size: 0.98rem;
    }

    .hero-summary {
      display: grid;
      gap: 18px;
    }

    .hero-summary .panel-inner {
      min-height: 111px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
    }

    .summary-label {
      color: var(--muted);
      font-size: 0.78rem;
      text-transform: uppercase;
      letter-spacing: 0.08em;
    }

    .summary-value {
      font-size: 1.42rem;
      font-weight: 700;
      letter-spacing: -0.03em;
      margin-top: 8px;
    }

    .summary-subtext {
      color: var(--muted);
      font-size: 0.84rem;
    }

    .toolbar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 14px;
      flex-wrap: wrap;
      margin-bottom: 18px;
    }

    .searchbar {
      flex: 1 1 320px;
      display: flex;
      gap: 10px;
      align-items: center;
      padding: 10px 12px;
      border-radius: 18px;
      border: 1px solid rgba(255, 255, 255, 0.08);
      background: rgba(255, 255, 255, 0.03);
    }

    .searchbar input {
      background: transparent;
      border: 0;
      outline: none;
      flex: 1;
      min-width: 0;
      color: var(--text);
    }

    .chips {
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
    }

    .chip {
      border: 1px solid rgba(255, 255, 255, 0.08);
      background: rgba(255, 255, 255, 0.03);
      color: var(--muted);
      padding: 9px 12px;
      border-radius: 999px;
      cursor: pointer;
      transition: background var(--ease), color var(--ease), border-color var(--ease);
    }

    .chip.active {
      color: var(--text);
      background: rgba(52, 211, 153, 0.12);
      border-color: rgba(52, 211, 153, 0.22);
    }

    .card-grid {
      display: grid;
      gap: 16px;
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }

    .api-card, .model-card, .metric-card, .log-card, .user-card, .health-card, .chart-card, .settings-card {
      border-radius: 24px;
      border: 1px solid rgba(255, 255, 255, 0.08);
      background: rgba(16, 18, 22, 0.86);
      box-shadow: var(--shadow);
      backdrop-filter: blur(24px);
    }

    .api-card, .model-card, .metric-card, .log-card, .user-card, .health-card, .chart-card, .settings-card {
      transition: transform var(--ease), border-color var(--ease), background var(--ease), box-shadow var(--ease);
    }

    .api-card:hover, .model-card:hover, .metric-card:hover, .log-card:hover, .user-card:hover, .health-card:hover, .chart-card:hover, .settings-card:hover {
      transform: translateY(-2px);
      border-color: rgba(52, 211, 153, 0.16);
    }

    .api-card .content, .model-card .content, .metric-card .content, .log-card .content, .user-card .content, .health-card .content, .chart-card .content, .settings-card .content {
      padding: 18px;
    }

    .key-head, .model-head, .user-head, .health-head {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 12px;
    }

    .key-head h4, .model-head h4, .user-head h4, .health-head h4 {
      margin: 0;
      font-size: 1rem;
    }

    .subline {
      color: var(--muted);
      font-size: 0.82rem;
      margin-top: 6px;
      line-height: 1.5;
    }

    .status-pill {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      padding: 7px 10px;
      border-radius: 999px;
      font-size: 0.74rem;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      border: 1px solid rgba(255, 255, 255, 0.08);
    }

    .status-pill.active, .status-pill.online, .status-pill.healthy {
      color: #b9f6d4;
      background: rgba(52, 211, 153, 0.12);
      border-color: rgba(52, 211, 153, 0.2);
    }

    .status-pill.warning {
      color: #fde68a;
      background: rgba(245, 158, 11, 0.12);
      border-color: rgba(245, 158, 11, 0.18);
    }

    .status-pill.danger, .status-pill.offline, .status-pill.revoked {
      color: #fecdd3;
      background: rgba(244, 63, 94, 0.12);
      border-color: rgba(244, 63, 94, 0.18);
    }

    .status-pill.standby, .status-pill.inactive, .status-pill.planned {
      color: #d1d5db;
      background: rgba(255, 255, 255, 0.03);
    }

    .key-value {
      margin-top: 14px;
      padding: 12px 14px;
      border-radius: 16px;
      background: rgba(255, 255, 255, 0.03);
      border: 1px solid rgba(255, 255, 255, 0.06);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      font-family: "SFMono-Regular", "Cascadia Code", Consolas, monospace;
      font-size: 0.8rem;
      overflow: hidden;
    }

    .key-value code {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      color: #dffcec;
    }

    .meta-row {
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
      margin-top: 14px;
    }

    .meta-chip {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 7px 10px;
      border-radius: 999px;
      font-size: 0.76rem;
      color: var(--muted);
      background: rgba(255, 255, 255, 0.03);
      border: 1px solid rgba(255, 255, 255, 0.06);
    }

    .progress {
      margin-top: 16px;
    }

    .progress-track {
      width: 100%;
      height: 10px;
      border-radius: 999px;
      overflow: hidden;
      background: rgba(255, 255, 255, 0.05);
      border: 1px solid rgba(255, 255, 255, 0.06);
    }

    .progress-fill {
      height: 100%;
      border-radius: 999px;
      background: linear-gradient(90deg, rgba(52, 211, 153, 0.95), rgba(16, 185, 129, 0.9));
    }

    .progress-meta {
      margin-top: 8px;
      display: flex;
      justify-content: space-between;
      gap: 12px;
      color: var(--muted);
      font-size: 0.8rem;
    }

    .card-actions {
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
      margin-top: 16px;
    }

    .card-actions .btn {
      padding: 9px 11px;
      font-size: 0.82rem;
      border-radius: 12px;
    }

    .chart-wrap {
      margin-top: 14px;
      height: 230px;
    }

    .chart-wrap.large { height: 280px; }
    .chart-wrap.small { height: 170px; }

    .chart-wrap svg {
      width: 100%;
      height: 100%;
      display: block;
      overflow: visible;
    }

    .metric-list {
      display: grid;
      gap: 12px;
      margin-top: 8px;
    }

    .metric-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 12px 0;
      border-bottom: 1px solid rgba(255, 255, 255, 0.06);
    }

    .metric-row:last-child { border-bottom: 0; padding-bottom: 0; }
    .metric-row:first-child { padding-top: 0; }

    .metric-row strong { display: block; font-size: 0.94rem; }
    .metric-row span { color: var(--muted); font-size: 0.8rem; }
    .metric-row .value { font-weight: 700; color: var(--text); }

    .log-list, .user-list {
      display: grid;
      gap: 12px;
    }

    .log-row, .user-row {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto;
      gap: 12px;
      padding: 14px 16px;
      border-radius: 18px;
      background: rgba(255, 255, 255, 0.03);
      border: 1px solid rgba(255, 255, 255, 0.06);
    }

    .log-row .top, .user-row .top {
      display: flex;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
      margin-bottom: 6px;
    }

    .log-row .top strong, .user-row .top strong {
      font-size: 0.96rem;
    }

    .log-row .sub, .user-row .sub {
      color: var(--muted);
      font-size: 0.82rem;
      line-height: 1.5;
    }

    .health-bars {
      display: grid;
      gap: 12px;
      margin-top: 8px;
    }

    .health-meter {
      display: grid;
      gap: 8px;
    }

    .health-meter .label {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      font-size: 0.84rem;
      color: var(--muted);
    }

    .health-meter .bar {
      height: 10px;
      border-radius: 999px;
      background: rgba(255, 255, 255, 0.05);
      overflow: hidden;
      border: 1px solid rgba(255, 255, 255, 0.06);
    }

    .health-meter .fill {
      height: 100%;
      border-radius: 999px;
      background: linear-gradient(90deg, rgba(52, 211, 153, 0.88), rgba(16, 185, 129, 0.9));
    }

    .overlay {
      position: fixed;
      inset: 0;
      background: rgba(3, 4, 6, 0.72);
      backdrop-filter: blur(10px);
      display: none;
      align-items: center;
      justify-content: center;
      padding: 20px;
      z-index: 100;
    }

    .overlay.open { display: flex; }

    .modal {
      width: min(680px, 100%);
      border-radius: 28px;
      border: 1px solid rgba(255, 255, 255, 0.09);
      background: rgba(12, 13, 15, 0.96);
      box-shadow: var(--shadow);
      overflow: hidden;
    }

    .modal.wide { width: min(940px, 100%); }

    .modal header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 18px 20px;
      border-bottom: 1px solid rgba(255, 255, 255, 0.06);
    }

    .modal header h3 {
      margin: 0;
      font-size: 1rem;
    }

    .modal .body {
      padding: 18px 20px 20px;
    }

    .modal-grid {
      display: grid;
      grid-template-columns: 1.2fr 0.8fr;
      gap: 18px;
    }

    .modal-actions {
      display: flex;
      justify-content: flex-end;
      gap: 10px;
      flex-wrap: wrap;
      margin-top: 18px;
    }

    .command-list {
      display: grid;
      gap: 8px;
      margin-top: 14px;
    }

    .command-item {
      width: 100%;
      border: 1px solid rgba(255, 255, 255, 0.06);
      background: rgba(255, 255, 255, 0.03);
      border-radius: 16px;
      padding: 12px 14px;
      display: flex;
      justify-content: space-between;
      gap: 12px;
      align-items: center;
      cursor: pointer;
      transition: background var(--ease), border-color var(--ease);
    }

    .command-item:hover {
      background: rgba(52, 211, 153, 0.12);
      border-color: rgba(52, 211, 153, 0.2);
    }

    .command-item strong {
      display: block;
      font-size: 0.92rem;
    }

    .command-item span {
      color: var(--muted);
      font-size: 0.78rem;
    }

    .toast-wrap {
      position: fixed;
      right: 20px;
      bottom: 20px;
      display: grid;
      gap: 10px;
      z-index: 150;
      pointer-events: none;
    }

    .toast {
      pointer-events: auto;
      min-width: 290px;
      max-width: 380px;
      border-radius: 18px;
      border: 1px solid rgba(255, 255, 255, 0.08);
      background: rgba(12, 13, 15, 0.96);
      box-shadow: var(--shadow);
      padding: 14px 16px;
      display: flex;
      gap: 12px;
      align-items: flex-start;
      animation: toast-in 240ms ease;
    }

    .toast .tone {
      width: 10px;
      height: 10px;
      margin-top: 5px;
      border-radius: 999px;
      background: var(--accent);
      flex: 0 0 auto;
    }

    .toast.warning .tone { background: var(--warning); }
    .toast.danger .tone { background: var(--danger); }

    .toast strong {
      display: block;
      font-size: 0.92rem;
      margin-bottom: 3px;
    }

    .toast span {
      display: block;
      color: var(--muted);
      font-size: 0.82rem;
      line-height: 1.5;
    }

    .skeleton {
      position: relative;
      overflow: hidden;
      background: rgba(255, 255, 255, 0.04);
    }

    .skeleton::after {
      content: "";
      position: absolute;
      inset: 0;
      transform: translateX(-100%);
      background: linear-gradient(90deg, transparent, rgba(255, 255, 255, 0.08), transparent);
      animation: shimmer 1.2s infinite;
    }

    .skeleton-line, .skeleton-block {
      border-radius: 14px;
      background: rgba(255, 255, 255, 0.04);
      overflow: hidden;
      position: relative;
    }

    .skeleton-line::after, .skeleton-block::after {
      content: "";
      position: absolute;
      inset: 0;
      transform: translateX(-100%);
      background: linear-gradient(90deg, transparent, rgba(255, 255, 255, 0.08), transparent);
      animation: shimmer 1.2s infinite;
    }

    .skeleton-stack {
      display: grid;
      gap: 10px;
    }

    .skeleton-line { height: 12px; }
    .skeleton-block { height: 120px; }

    .hidden { display: none !important; }

    @keyframes shimmer {
      100% { transform: translateX(100%); }
    }

    @keyframes toast-in {
      from { transform: translateY(10px); opacity: 0; }
      to { transform: translateY(0); opacity: 1; }
    }

    @media (max-width: 1280px) {
      .stats-grid, .three-col { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .hero, .two-col { grid-template-columns: 1fr; }
      .modal-grid { grid-template-columns: 1fr; }
      .sidebar { position: static; height: auto; }
      .app { grid-template-columns: 1fr; }
    }

    @media (max-width: 920px) {
      .card-grid { grid-template-columns: 1fr; }
      .stats-grid { grid-template-columns: 1fr; }
      .toolbar { align-items: stretch; }
      .topbar { height: auto; padding: 14px; flex-direction: column; align-items: flex-start; }
      .topbar-right { width: 100%; justify-content: space-between; flex-wrap: wrap; }
      .sidebar-footer { position: static; margin-top: 16px; }
      .main { padding: 14px; }
    }

    @media (prefers-reduced-motion: reduce) {
      *, *::before, *::after {
        animation: none !important;
        transition: none !important;
        scroll-behavior: auto !important;
      }
    }
  </style>
</head>
<body>
  <div class="app">
    <aside class="sidebar">
      <div class="brand">
        <div class="brand-mark">WF</div>
        <div>
          <h1>__APP_NAME__</h1>
          <p>__APP_SUBTITLE__</p>
        </div>
      </div>

      <nav class="nav" id="nav">
        <button class="active" data-view="dashboard"><span class="nav-icon">вЊ‚</span>Dashboard</button>
        <button data-view="keys"><span class="nav-icon">вЊЃ</span>API Keys</button>
        <button data-view="models"><span class="nav-icon">в—«</span>Models</button>
        <button data-view="analytics"><span class="nav-icon">в—Њ</span>Analytics</button>
        <button data-view="logs"><span class="nav-icon">в–¤</span>Usage Logs</button>
        <button data-view="health"><span class="nav-icon">в—‰</span>System Health</button>
        <button data-view="settings"><span class="nav-icon">вљ™</span>Settings</button>
      </nav>

      <div class="sidebar-footer">
        <strong>Private AI Infrastructure</strong>
        <div style="line-height: 1.6;">Control API keys, model routing, analytics, and health from a single premium operator console.</div>
      </div>
    </aside>

    <main class="main">
      <header class="topbar">
        <div class="topbar-left">
          <div class="brand-mark" style="width: 38px; height: 38px;">WF</div>
          <div class="title-stack">
            <h2>WestForge AI Dashboard</h2>
            <p>Private AI Infrastructure</p>
          </div>
          <span class="pill" id="model-pill"><span class="dot"></span><span id="model-name">__INITIAL_MODEL__</span></span>
          <span class="pill" id="server-pill"><span class="dot"></span><span id="server-status-label">Server ready</span></span>
        </div>
        <div class="topbar-right">
          <button class="btn btn-secondary" id="command-btn">Ctrl+K Command Palette</button>
          <div class="profile">
            <button class="avatar-btn" id="profile-btn">
              <div class="avatar">WF</div>
              <div class="avatar-meta">
                <span>Operator</span>
                <span id="session-label">Admin session</span>
              </div>
            </button>
            <div class="dropdown" id="profile-dropdown">
              <h4>Admin Session</h4>
              <p>Store your admin key locally to unlock the dashboard.</p>
              <div class="field">
                <label for="admin-key-input">Admin key</label>
                <input id="admin-key-input" type="password" placeholder="Paste ADMIN_KEY" autocomplete="off" />
              </div>
              <div class="button-row" style="justify-content: space-between;">
                <button class="btn btn-primary" id="save-admin-key">Save Session</button>
                <button class="btn btn-secondary" id="refresh-session">Refresh</button>
              </div>
            </div>
          </div>
        </div>
      </header>

      <section class="hero" id="hero">
        <div class="hero-copy">
          <div>
            <div class="eyebrow"><span class="dot" style="box-shadow:none;"></span> Premium control plane</div>
            <h2>Operate your private AI stack with confidence.</h2>
            <p>
              WestForge AI pairs a dark, focused enterprise dashboard with the controls you need for API key governance,
              model management, analytics, usage intelligence, and live system health.
            </p>
          </div>
          <div class="button-row">
            <button class="btn btn-primary" id="new-key-btn">Create API Key</button>
            <button class="btn btn-secondary" id="open-analytics-btn">Open Analytics</button>
            <button class="btn btn-ghost" id="open-command-btn">Quick Actions</button>
          </div>
        </div>
        <div class="hero-summary">
          <div class="panel">
            <div class="panel-inner">
              <div class="summary-label">Current model</div>
              <div class="summary-value" id="hero-model">__INITIAL_MODEL__</div>
              <div class="summary-subtext">Route chats through the active production model.</div>
            </div>
          </div>
          <div class="panel">
            <div class="panel-inner">
              <div class="summary-label">System posture</div>
              <div class="summary-value" id="hero-health">Stable</div>
              <div class="summary-subtext" id="hero-health-detail">All core services are ready.</div>
            </div>
          </div>
        </div>
      </section>

      <div class="page active" data-view="dashboard">
        <div class="grid stats-grid" id="stats-grid"></div>
        <div style="height: 18px;"></div>
        <div class="grid two-col">
          <div class="chart-card">
            <div class="content">
              <div class="section-title">
                <div>
                  <h3>Requests per day</h3>
                  <p>Rolling seven day throughput and request activity.</p>
                </div>
                <span class="meta" id="dashboard-requests-meta">Updated live</span>
              </div>
              <div class="chart-wrap large" id="dashboard-request-chart"></div>
            </div>
          </div>
          <div class="chart-card">
            <div class="content">
              <div class="section-title">
                <div>
                  <h3>Recent activity</h3>
                  <p>Latest requests, operational events, and usage spikes.</p>
                </div>
                <span class="meta">Live stream</span>
              </div>
              <div class="log-list" id="recent-activity"></div>
            </div>
          </div>
        </div>
      </div>

      <div class="page" data-view="keys">
        <div class="toolbar">
          <div class="searchbar">
            <span style="color: var(--muted);">вЊ•</span>
            <input id="key-search" type="text" placeholder="Search API keys" />
          </div>
          <div class="chips">
            <button class="chip active" data-filter="all">All</button>
            <button class="chip" data-filter="active">Active</button>
            <button class="chip" data-filter="inactive">Inactive</button>
            <button class="chip" data-filter="revoked">Revoked</button>
          </div>
          <button class="btn btn-primary" id="new-key-btn-2">Create New Key</button>
        </div>
        <div class="card-grid" id="keys-grid"></div>
      </div>

      <div class="page" data-view="models">
        <div class="grid three-col" id="models-grid"></div>
      </div>

      <div class="page" data-view="analytics">
        <div class="grid two-col">
          <div class="chart-card">
            <div class="content">
              <div class="section-title">
                <div>
                  <h3>Requests per day</h3>
                  <p>Vercel-style operational charting for request volume.</p>
                </div>
                <span class="meta" id="analytics-requests-meta"></span>
              </div>
              <div class="chart-wrap large" id="analytics-request-chart"></div>
            </div>
          </div>
          <div class="chart-card">
            <div class="content">
              <div class="section-title">
                <div>
                  <h3>Most active users</h3>
                  <p>Top operators by request count and token consumption.</p>
                </div>
                <span class="meta">Top 5</span>
              </div>
              <div class="metric-list" id="top-users"></div>
            </div>
          </div>
        </div>
        <div style="height: 18px;"></div>
        <div class="grid three-col">
          <div class="chart-card">
            <div class="content">
              <div class="section-title"><div><h3>Token consumption</h3><p>Daily tokens processed.</p></div></div>
              <div class="chart-wrap" id="token-chart"></div>
            </div>
          </div>
          <div class="chart-card">
            <div class="content">
              <div class="section-title"><div><h3>Error rate</h3><p>HTTP failures over the same period.</p></div></div>
              <div class="chart-wrap" id="error-chart"></div>
            </div>
          </div>
          <div class="chart-card">
            <div class="content">
              <div class="section-title"><div><h3>Average latency</h3><p>Mean response time in milliseconds.</p></div></div>
              <div class="chart-wrap" id="latency-chart"></div>
            </div>
          </div>
        </div>
      </div>

      <div class="page" data-view="logs">
        <div class="grid two-col">
          <div class="chart-card">
            <div class="content">
              <div class="section-title">
                <div>
                  <h3>Usage logs</h3>
                  <p>Recent requests and operational traces.</p>
                </div>
                <span class="meta">Latest 60</span>
              </div>
              <div class="log-list" id="log-list"></div>
            </div>
          </div>
          <div class="chart-card">
            <div class="content">
              <div class="section-title">
                <div>
                  <h3>User activity</h3>
                  <p>Active accounts and recent request volume.</p>
                </div>
                <span class="meta">Workspace</span>
              </div>
              <div class="user-list" id="user-list"></div>
            </div>
          </div>
        </div>
      </div>

      <div class="page" data-view="health">
        <div class="grid two-col">
          <div class="health-card">
            <div class="content">
              <div class="section-title">
                <div>
                  <h3>System health</h3>
                  <p>Live infrastructure and runtime telemetry.</p>
                </div>
                <span class="meta" id="health-summary-label">Healthy</span>
              </div>
              <div class="health-bars" id="health-meters"></div>
            </div>
          </div>
          <div class="chart-card">
            <div class="content">
              <div class="section-title">
                <div>
                  <h3>Status overview</h3>
                  <p>Service checks and capacity posture.</p>
                </div>
                <span class="meta">Green / Yellow / Red</span>
              </div>
              <div class="metric-list" id="health-cards"></div>
            </div>
          </div>
        </div>
      </div>

      <div class="page" data-view="settings">
        <div class="grid two-col">
          <div class="settings-card">
            <div class="content">
              <div class="section-title">
                <div>
                  <h3>Workspace settings</h3>
                  <p>Operator session, environment, and routing preferences.</p>
                </div>
              </div>
              <div class="metric-list">
                <div class="metric-row"><div><strong>Brand</strong><span>Product identity</span></div><div class="value">WestForge AI</div></div>
                <div class="metric-row"><div><strong>Subtitle</strong><span>Positioning</span></div><div class="value">Private AI Infrastructure</div></div>
                <div class="metric-row"><div><strong>Default model</strong><span>Routing target</span></div><div class="value" id="settings-model">__INITIAL_MODEL__</div></div>
                <div class="metric-row"><div><strong>Admin session</strong><span>Authentication</span></div><div class="value" id="settings-session">Not saved</div></div>
              </div>
            </div>
          </div>
          <div class="settings-card">
            <div class="content">
              <div class="section-title">
                <div>
                  <h3>Product principles</h3>
                  <p>Designed to feel like a funded startup platform, not an internal tool.</p>
                </div>
              </div>
              <div class="metric-list">
                <div class="metric-row"><div><strong>Premium dark theme</strong><span>Emerald accents, soft contrast</span></div><div class="value">Enabled</div></div>
                <div class="metric-row"><div><strong>Glassmorphism surfaces</strong><span>Blurred cards and overlays</span></div><div class="value">Enabled</div></div>
                <div class="metric-row"><div><strong>Command palette</strong><span>Ctrl+K quick navigation</span></div><div class="value">Enabled</div></div>
                <div class="metric-row"><div><strong>Skeleton loading</strong><span>Perceived performance layer</span></div><div class="value">Enabled</div></div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </main>
  </div>

  <div class="overlay" id="modal-overlay" aria-hidden="true">
    <div class="modal wide" id="create-key-modal">
      <header>
        <h3 id="modal-title">Create API Key</h3>
        <button class="btn btn-ghost" data-close-modal>Close</button>
      </header>
      <div class="body" id="modal-body">
        <div class="modal-grid">
          <div>
            <div class="field">
              <label for="key-name">Key name</label>
              <input id="key-name" type="text" placeholder="e.g. Production Gateway" />
            </div>
            <div class="field">
              <label for="key-limit">Request limit</label>
              <input id="key-limit" type="number" min="1" value="500" />
            </div>
            <div class="field">
              <label for="key-notes">Notes</label>
              <textarea id="key-notes" rows="4" placeholder="Optional operational note"></textarea>
            </div>
          </div>
          <div class="panel" style="min-height: 100%;">
            <div class="panel-inner">
              <div class="summary-label">Why this matters</div>
              <div class="summary-value" style="font-size: 1.28rem;">Govern access like a real platform.</div>
              <div class="summary-subtext" style="margin-top: 12px;">
                New keys are immediately available for secure copy, usage tracking, enable/disable toggles, and revocation.
              </div>
            </div>
          </div>
        </div>
        <div class="modal-actions">
          <button class="btn btn-secondary" data-close-modal>Cancel</button>
          <button class="btn btn-primary" id="create-key-submit">Create Key</button>
        </div>
      </div>
    </div>
  </div>

  <div class="overlay" id="confirm-overlay" aria-hidden="true">
    <div class="modal" style="width: min(520px, 100%);">
      <header>
        <h3 id="confirm-title">Confirm action</h3>
        <button class="btn btn-ghost" data-close-confirm>Close</button>
      </header>
      <div class="body">
        <p id="confirm-text" style="margin:0; color: var(--muted); line-height: 1.6;"></p>
        <div class="modal-actions">
          <button class="btn btn-secondary" data-close-confirm>Cancel</button>
          <button class="btn btn-danger" id="confirm-action">Confirm</button>
        </div>
      </div>
    </div>
  </div>

  <div class="overlay" id="command-overlay" aria-hidden="true">
    <div class="modal" style="width: min(720px, 100%);">
      <header>
        <h3>Command Palette</h3>
        <button class="btn btn-ghost" data-close-command>Close</button>
      </header>
      <div class="body">
        <div class="field" style="margin-bottom: 8px;">
          <label for="command-search">Search commands</label>
          <input id="command-search" type="text" placeholder="Type to filter actions" />
        </div>
        <div class="command-list" id="command-list"></div>
      </div>
    </div>
  </div>

  <div class="toast-wrap" id="toast-wrap"></div>

  <script>
    const API = "";
    const state = {
      adminKey: localStorage.getItem("westforge_admin_key") || "",
      data: null,
      view: "dashboard",
      filter: "all",
      keySearch: "",
      confirmAction: null,
      commands: [],
    };

    const el = (id) => document.getElementById(id);

    function apiHeaders(extra = {}) {
      return {
        ...extra,
        ...(state.adminKey ? { "x-admin-key": state.adminKey } : {}),
      };
    }

    async function apiRequest(path, options = {}) {
      const response = await fetch(API + path, {
        ...options,
        headers: apiHeaders({
          ...(options.headers || {}),
        }),
      });
      const contentType = response.headers.get("content-type") || "";
      const payload = contentType.includes("application/json") ? await response.json() : await response.text();
      if (!response.ok) {
        const message = payload && payload.detail ? payload.detail : (typeof payload === "string" ? payload : "Request failed");
        throw new Error(message);
      }
      return payload;
    }

    function formatNumber(value) {
      const n = Number(value || 0);
      if (n >= 1e9) return (n / 1e9).toFixed(1).replace(/\.0$/, "") + "B";
      if (n >= 1e6) return (n / 1e6).toFixed(1).replace(/\.0$/, "") + "M";
      if (n >= 1e3) return (n / 1e3).toFixed(1).replace(/\.0$/, "") + "K";
      return String(Math.round(n));
    }

    function escapeHtml(value) {
      return String(value)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
    }

    function toast(title, message, tone = "success") {
      const wrap = el("toast-wrap");
      const node = document.createElement("div");
      node.className = "toast " + tone;
      node.innerHTML = `
        <div class="tone"></div>
        <div>
          <strong>${escapeHtml(title)}</strong>
          <span>${escapeHtml(message)}</span>
        </div>
      `;
      wrap.appendChild(node);
      setTimeout(() => {
        node.style.opacity = "0";
        node.style.transform = "translateY(6px)";
        setTimeout(() => node.remove(), 220);
      }, 3000);
    }

    function showLoading() {
      el("stats-grid").innerHTML = skeletonStats();
      el("keys-grid").innerHTML = skeletonCards(4);
      el("models-grid").innerHTML = skeletonCards(4);
      el("log-list").innerHTML = skeletonList(6);
      el("user-list").innerHTML = skeletonList(5);
      el("recent-activity").innerHTML = skeletonList(4);
      el("health-meters").innerHTML = skeletonList(4);
      el("health-cards").innerHTML = skeletonList(4);
      el("top-users").innerHTML = skeletonList(5);
      el("dashboard-request-chart").innerHTML = skeletonChart();
      el("analytics-request-chart").innerHTML = skeletonChart();
      el("token-chart").innerHTML = skeletonChart();
      el("error-chart").innerHTML = skeletonChart();
      el("latency-chart").innerHTML = skeletonChart();
    }

    function skeletonStats() {
      return Array.from({ length: 4 }).map(() => `
        <div class="metric-card"><div class="content">
          <div class="skeleton-stack">
            <div class="skeleton-line" style="width: 38%;"></div>
            <div class="skeleton-line" style="width: 54%; height: 22px;"></div>
            <div class="skeleton-line" style="width: 28%;"></div>
            <div class="skeleton-block"></div>
          </div>
        </div></div>`).join("");
    }

    function skeletonCards(count) {
      return Array.from({ length: count }).map(() => `
        <div class="api-card"><div class="content">
          <div class="skeleton-stack">
            <div class="skeleton-line" style="width: 48%;"></div>
            <div class="skeleton-line" style="width: 82%; height: 18px;"></div>
            <div class="skeleton-line" style="width: 70%;"></div>
            <div class="skeleton-block" style="height: 160px;"></div>
          </div>
        </div></div>`).join("");
    }

    function skeletonList(count) {
      return Array.from({ length: count }).map(() => `
        <div class="skeleton-block" style="height: 78px; border-radius: 18px;"></div>`).join("");
    }

    function skeletonChart() {
      return `<div class="skeleton-block" style="height: 100%; min-height: 220px; border-radius: 18px;"></div>`;
    }

    function sparkline(values, accent = "rgba(52,211,153,0.95)") {
      const width = 180;
      const height = 44;
      const padding = 4;
      const max = Math.max(...values, 1);
      const min = Math.min(...values, 0);
      const range = Math.max(max - min, 1);
      const points = values.map((value, index) => {
        const x = padding + (index * (width - padding * 2)) / Math.max(values.length - 1, 1);
        const y = height - padding - ((value - min) / range) * (height - padding * 2);
        return [x, y];
      });
      const path = points.map((point, index) => (index === 0 ? `M ${point[0]} ${point[1]}` : `L ${point[0]} ${point[1]}`)).join(" ");
      const area = `${path} L ${width - padding} ${height - padding} L ${padding} ${height - padding} Z`;
      return `
        <svg viewBox="0 0 ${width} ${height}" preserveAspectRatio="none">
          <defs>
            <linearGradient id="spark-fill" x1="0" x2="0" y1="0" y2="1">
              <stop offset="0%" stop-color="rgba(52,211,153,0.28)" />
              <stop offset="100%" stop-color="rgba(52,211,153,0)" />
            </linearGradient>
          </defs>
          <path d="${area}" fill="url(#spark-fill)" />
          <path d="${path}" fill="none" stroke="${accent}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      `;
    }

    function lineChart(data, opts = {}) {
      const width = opts.width || 980;
      const height = opts.height || 260;
      const padding = 30;
      const values = data.map((item) => Number(item.value || 0));
      const labels = data.map((item) => item.label || "");
      const max = Math.max(...values, 1);
      const min = Math.min(...values, 0);
      const range = Math.max(max - min, 1);
      const plotWidth = width - padding * 2;
      const plotHeight = height - padding * 2;
      const points = values.map((value, index) => {
        const x = padding + (index * plotWidth) / Math.max(values.length - 1, 1);
        const y = padding + (1 - (value - min) / range) * plotHeight;
        return [x, y];
      });
      const curve = points.map((point, index) => (index === 0 ? `M ${point[0]} ${point[1]}` : `L ${point[0]} ${point[1]}`)).join(" ");
      const area = points.length ? `${curve} L ${padding + plotWidth} ${height - padding} L ${padding} ${height - padding} Z` : "";
      const grid = Array.from({ length: 4 }).map((_, idx) => {
        const y = padding + (idx * plotHeight) / 3;
        return `<line x1="${padding}" y1="${y}" x2="${width - padding}" y2="${y}" stroke="rgba(255,255,255,0.06)" stroke-width="1" />`;
      }).join("");
      const labelsHtml = labels.map((label, index) => {
        const x = padding + (index * plotWidth) / Math.max(labels.length - 1, 1);
        return `<text x="${x}" y="${height - 8}" fill="rgba(154,164,178,0.8)" font-size="11" text-anchor="middle">${escapeHtml(label)}</text>`;
      }).join("");
      return `
        <svg viewBox="0 0 ${width} ${height}" preserveAspectRatio="none">
          <defs>
            <linearGradient id="line-fill" x1="0" x2="0" y1="0" y2="1">
              <stop offset="0%" stop-color="rgba(52,211,153,0.26)" />
              <stop offset="100%" stop-color="rgba(52,211,153,0)" />
            </linearGradient>
          </defs>
          ${grid}
          <path d="${area}" fill="url(#line-fill)" />
          <path d="${curve}" fill="none" stroke="rgba(52,211,153,0.96)" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" />
          ${labelsHtml}
        </svg>
      `;
    }

    function barChart(data, opts = {}) {
      const width = opts.width || 980;
      const height = opts.height || 220;
      const padding = 24;
      const values = data.map((item) => Number(item.value || 0));
      const max = Math.max(...values, 1);
      const slot = (width - padding * 2) / Math.max(data.length, 1);
      const bars = data.map((item, index) => {
        const value = Number(item.value || 0);
        const h = ((height - padding * 2) * value) / max;
        const x = padding + index * slot + slot * 0.12;
        const y = height - padding - h;
        const barWidth = slot * 0.76;
        return `
          <rect x="${x}" y="${y}" width="${barWidth}" height="${h}" rx="10" fill="rgba(52,211,153,0.9)"></rect>
          <text x="${x + barWidth / 2}" y="${height - 6}" fill="rgba(154,164,178,0.86)" font-size="11" text-anchor="middle">${escapeHtml(item.label || "")}</text>
        `;
      }).join("");
      return `<svg viewBox="0 0 ${width} ${height}" preserveAspectRatio="none">${bars}</svg>`;
    }

    function renderStats() {
      const stats = state.data.stats || [];
      el("stats-grid").innerHTML = stats.map((stat) => `
        <div class="metric-card">
          <div class="content">
            <div class="stat-head">
              <div>
                <div class="stat-label">${escapeHtml(stat.label)}</div>
                <div class="stat-value">${formatNumber(stat.value)}</div>
                <div class="stat-growth">${stat.growth} growth</div>
              </div>
              <span class="status-pill active">${iconFor(stat.icon)}</span>
            </div>
            <div class="trend">${sparkline(stat.trend || [])}</div>
          </div>
        </div>
      `).join("");
    }

    function renderDashboard() {
      const analytics = state.data.analytics;
      el("dashboard-request-chart").innerHTML = lineChart(analytics.requests_per_day, { height: 290 });
      el("dashboard-requests-meta").textContent = "Last 7 days";
      el("recent-activity").innerHTML = (state.data.recent_activity || []).map((item) => `
        <div class="log-row">
          <div>
            <div class="top">
              <strong>${escapeHtml(item.title)}</strong>
              <span class="status-pill ${item.tone}">${item.status}</span>
            </div>
            <div class="sub">${escapeHtml(item.subtitle)}</div>
          </div>
          <div class="sub" style="white-space: nowrap;">${escapeHtml(item.time)}</div>
        </div>
      `).join("");
      el("hero-model").textContent = state.data.current_model;
      el("model-name").textContent = state.data.current_model;
      el("settings-model").textContent = state.data.current_model;
    }

    function renderKeys() {
      const query = state.keySearch.trim().toLowerCase();
      const filtered = (state.data.keys || []).filter((key) => {
        const matchesSearch = !query || [key.name, key.key, key.notes, key.status].join(" ").toLowerCase().includes(query);
        const matchesFilter = state.filter === "all" || key.status === state.filter;
        return matchesSearch && matchesFilter;
      });
      el("keys-grid").innerHTML = filtered.map((key) => {
        const actions = [];
        actions.push(`<button class="btn btn-secondary" data-copy-key="${key.id}">Copy key</button>`);
        if (!key.revoked) {
          actions.push(`<button class="btn ${key.active ? 'btn-secondary' : 'btn-primary'}" data-toggle-key="${key.id}">${key.active ? 'Disable' : 'Enable'}</button>`);
          actions.push(`<button class="btn btn-danger" data-revoke-key="${key.id}">Revoke</button>`);
        }
        return `
          <div class="api-card">
            <div class="content">
              <div class="key-head">
                <div>
                  <h4>${escapeHtml(key.name)}</h4>
                  <div class="subline">${escapeHtml(key.notes || "Managed credential")}</div>
                </div>
                <span class="status-pill ${key.status}">${escapeHtml(key.status)}</span>
              </div>
              <div class="key-value">
                <code>${escapeHtml(key.masked_key)}</code>
                <button class="btn btn-ghost" data-copy-key="${key.id}">Copy</button>
              </div>
              <div class="progress">
                <div class="progress-track"><div class="progress-fill" style="width: ${key.usage_percent}%"></div></div>
                <div class="progress-meta">
                  <span>${formatNumber(key.usage_count)} / ${formatNumber(key.usage_limit)} requests</span>
                  <span>${key.usage_percent.toFixed(1)}%</span>
                </div>
              </div>
              <div class="meta-row">
                <span class="meta-chip">Created ${escapeHtml(key.created_at)}</span>
                <span class="meta-chip">Last used ${escapeHtml(key.last_used_at || "never")}</span>
              </div>
              <div class="card-actions">${actions.join("")}</div>
            </div>
          </div>
        `;
      }).join("");
      bindKeyActions();
    }

    function renderModels() {
      el("models-grid").innerHTML = (state.data.models || []).map((model) => `
        <div class="model-card">
          <div class="content">
            <div class="model-head">
              <div>
                <h4>${escapeHtml(model.name)}</h4>
                <div class="subline">${escapeHtml(model.requests_hint)}</div>
              </div>
              <span class="status-pill ${model.status.toLowerCase()}">${escapeHtml(model.status)}</span>
            </div>
            <div class="meta-row">
              <span class="meta-chip">Memory ${escapeHtml(model.memory)}</span>
              <span class="meta-chip">${formatNumber(model.requests)} requests</span>
              <span class="meta-chip">${model.avg_latency ? model.avg_latency + " ms avg" : "No activity yet"}</span>
            </div>
            <div class="card-actions">
              <button class="btn ${model.active ? 'btn-primary' : 'btn-secondary'}" data-activate-model="${escapeHtml(model.slug)}" ${model.planned ? 'disabled' : ''}>${model.active ? 'Active' : model.planned ? 'Coming soon' : 'Activate model'}</button>
            </div>
          </div>
        </div>
      `).join("");
      document.querySelectorAll("[data-activate-model]").forEach((button) => {
        button.addEventListener("click", async () => {
          const slug = button.getAttribute("data-activate-model");
          if (!slug || button.disabled) return;
          try {
            await apiRequest("/admin/models/activate", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ model: slug }),
            });
            toast("Model updated", "Active routing model changed successfully.");
            await refreshData();
          } catch (error) {
            toast("Model update failed", error.message, "danger");
          }
        });
      });
    }

    function renderAnalytics() {
      const analytics = state.data.analytics;
      el("analytics-request-chart").innerHTML = lineChart(analytics.requests_per_day, { height: 290 });
      el("token-chart").innerHTML = barChart(analytics.token_consumption, { height: 230 });
      el("error-chart").innerHTML = lineChart(analytics.error_rate_series, { height: 230 });
      el("latency-chart").innerHTML = lineChart(analytics.latency_series, { height: 230 });
      el("analytics-requests-meta").textContent = analytics.summary.error_rate.toFixed(1) + "% error rate";
      el("top-users").innerHTML = (analytics.top_users || []).map((user) => `
        <div class="metric-row">
          <div>
            <strong>${escapeHtml(user.name)}</strong>
            <span>${formatNumber(user.requests)} requests  |  ${formatNumber(user.tokens)} tokens</span>
          </div>
          <div class="value">${Math.round(user.latency)} ms</div>
        </div>
      `).join("");
    }

    function renderLogs() {
      el("log-list").innerHTML = (state.data.logs || []).map((log) => `
        <div class="log-row">
          <div>
            <div class="top">
              <strong>${escapeHtml(log.user_name)}</strong>
              <span class="status-pill ${log.status >= 500 ? 'danger' : log.status >= 400 ? 'warning' : 'active'}">${log.status}</span>
              <span class="meta-chip">${escapeHtml(log.model_name)}</span>
            </div>
            <div class="sub">${escapeHtml(log.endpoint)}  |  ${formatNumber(log.tokens)} tokens  |  ${log.latency_ms} ms</div>
          </div>
          <div class="sub" style="white-space: nowrap;">${escapeHtml(log.created_at)}</div>
        </div>
      `).join("");
      el("user-list").innerHTML = (state.data.users || []).map((user) => `
        <div class="user-row">
          <div>
            <div class="top">
              <strong>${escapeHtml(user.name)}</strong>
              <span class="status-pill ${user.active ? 'active' : 'inactive'}">${user.role}</span>
            </div>
            <div class="sub">${escapeHtml(user.email)}  |  Last seen ${escapeHtml(user.last_seen)}</div>
          </div>
          <div class="sub" style="text-align: right; white-space: nowrap;">${formatNumber(user.requests)} requests</div>
        </div>
      `).join("");
    }

    function renderHealth() {
      const health = state.data.health;
      el("hero-health").textContent = health.api.status === "online" && health.ollama.status === "online" ? "Stable" : "Degraded";
      el("hero-health-detail").textContent = health.ollama.detail === "Unavailable" ? "Ollama is not currently responding." : "All core services are ready.";
      el("server-status-label").textContent = health.api.status === "online" ? "Server online" : "Server offline";
      el("server-pill").className = "pill " + (health.api.status === "online" ? "" : "danger");
      el("server-pill").innerHTML = '<span class="dot"></span><span id="server-status-label">' + (health.api.status === "online" ? "Server online" : "Server offline") + '</span>';
      el("health-summary-label").textContent = health.api.status === "online" && health.ollama.status === "online" ? "Healthy" : "Attention needed";
      el("health-meters").innerHTML = health.metrics.map((metric) => `
        <div class="health-meter">
          <div class="label"><span>${escapeHtml(metric.label)}</span><span>${formatHealthValue(metric.value, metric.label)}</span></div>
          <div class="bar"><div class="fill" style="width: ${healthWidth(metric.value, metric.label)}%; background: ${metricColor(metric.status)};"></div></div>
        </div>
      `).join("");
      el("health-cards").innerHTML = [
        healthCard("API Status", health.api.status, health.api.status === "online" ? "green" : "red"),
        healthCard("Ollama Status", health.ollama.status, health.ollama.status === "online" ? "green" : "red", health.ollama.detail),
        healthCard("CPU Usage", health.metrics[0].value + "%", bandTone(health.metrics[0].status)),
        healthCard("RAM Usage", health.metrics[1].value + "%", bandTone(health.metrics[1].status)),
      ].join("");
      el("settings-session").textContent = state.adminKey ? "Saved locally" : "Not saved";
      el("session-label").textContent = state.adminKey ? "Secure session" : "Admin session";
    }

    function formatHealthValue(value, label) {
      if (label === "Active Connections") return formatNumber(value);
      return Number(value).toFixed(1) + "%";
    }

    function healthWidth(value, label) {
      if (label === "Active Connections") return Math.min(100, Number(value) * 2);
      return Math.min(100, Number(value));
    }

    function metricColor(status) {
      if (status === "critical") return "linear-gradient(90deg, rgba(244,63,94,0.9), rgba(244,63,94,0.72))";
      if (status === "warning") return "linear-gradient(90deg, rgba(245,158,11,0.9), rgba(245,158,11,0.72))";
      return "linear-gradient(90deg, rgba(52,211,153,0.95), rgba(16,185,129,0.9))";
    }

    function bandTone(status) {
      if (status === "critical") return "danger";
      if (status === "warning") return "warning";
      return "healthy";
    }

    function healthCard(title, value, tone, detail = "") {
      return `
        <div class="metric-row">
          <div>
            <strong>${escapeHtml(title)}</strong>
            <span>${escapeHtml(detail || "Operational")}</span>
          </div>
          <div class="value"><span class="status-pill ${tone}">${escapeHtml(value)}</span></div>
        </div>
      `;
    }

    function iconFor(name) {
      const icons = {
        key: "вЊ",
        users: "в—Њ",
        activity: "в–ў",
        spark: "вњ¦",
      };
      return icons[name] || "в—‰";
    }

    function bindKeyActions() {
      document.querySelectorAll("[data-copy-key]").forEach((button) => {
        button.onclick = async () => {
          const id = Number(button.getAttribute("data-copy-key"));
          const key = (state.data.keys || []).find((item) => item.id === id);
          if (!key) return;
          await navigator.clipboard.writeText(key.key);
          toast("Copied", "API key copied to clipboard.");
        };
      });

      document.querySelectorAll("[data-toggle-key]").forEach((button) => {
        button.onclick = () => {
          const id = Number(button.getAttribute("data-toggle-key"));
          const key = (state.data.keys || []).find((item) => item.id === id);
          if (!key) return;
          const action = key.active ? "disable" : "enable";
          openConfirm(
            action === "disable" ? "Disable API key" : "Enable API key",
            action === "disable"
              ? "This key will stop authenticating requests until it is re-enabled."
              : "This key will immediately resume request access.",
            async () => {
              try {
                await apiRequest("/admin/" + action + "-key/" + id, { method: "POST" });
                toast("Key updated", "API key status changed.");
                await refreshData();
              } catch (error) {
                toast("Update failed", error.message, "danger");
              }
            }
          );
        };
      });

      document.querySelectorAll("[data-revoke-key]").forEach((button) => {
        button.onclick = () => {
          const id = Number(button.getAttribute("data-revoke-key"));
          const key = (state.data.keys || []).find((item) => item.id === id);
          if (!key) return;
          openConfirm(
            "Revoke API key",
            "Revocation is permanent for this session and disables the key immediately.",
            async () => {
              try {
                await apiRequest("/admin/revoke-key/" + id, { method: "POST" });
                toast("Key revoked", "The key has been revoked and disabled.");
                await refreshData();
              } catch (error) {
                toast("Revocation failed", error.message, "danger");
              }
            }
          );
        };
      });
    }

    function openModal() {
      el("modal-overlay").classList.add("open");
      el("modal-overlay").setAttribute("aria-hidden", "false");
    }

    function closeModal() {
      el("modal-overlay").classList.remove("open");
      el("modal-overlay").setAttribute("aria-hidden", "true");
    }

    function openCommandPalette() {
      renderCommands();
      el("command-overlay").classList.add("open");
      el("command-overlay").setAttribute("aria-hidden", "false");
      setTimeout(() => el("command-search").focus(), 50);
    }

    function closeCommandPalette() {
      el("command-overlay").classList.remove("open");
      el("command-overlay").setAttribute("aria-hidden", "true");
    }

    function openConfirm(title, text, action) {
      state.confirmAction = action;
      el("confirm-title").textContent = title;
      el("confirm-text").textContent = text;
      el("confirm-overlay").classList.add("open");
      el("confirm-overlay").setAttribute("aria-hidden", "false");
    }

    function closeConfirm() {
      state.confirmAction = null;
      el("confirm-overlay").classList.remove("open");
      el("confirm-overlay").setAttribute("aria-hidden", "true");
    }

    function renderCommands(query = "") {
      const actions = [
        { title: "Go to Dashboard", hint: "Main overview", run: () => setView("dashboard") },
        { title: "Open API Keys", hint: "Key management", run: () => setView("keys") },
        { title: "Open Models", hint: "Model routing", run: () => setView("models") },
        { title: "Open Analytics", hint: "Charts and trends", run: () => setView("analytics") },
        { title: "Open Logs", hint: "Usage stream", run: () => setView("logs") },
        { title: "Open System Health", hint: "Infra status", run: () => setView("health") },
        { title: "Create API Key", hint: "New credential", run: () => openCreateKeyModal() },
        { title: "Refresh Data", hint: "Reload dashboard state", run: () => refreshData() },
      ];
      state.commands = actions;
      const filtered = actions.filter((item) => item.title.toLowerCase().includes(query.toLowerCase()) || item.hint.toLowerCase().includes(query.toLowerCase()));
      el("command-list").innerHTML = filtered.map((item, index) => `
        <div class="command-item" data-command-index="${index}">
          <div>
            <strong>${escapeHtml(item.title)}</strong>
            <span>${escapeHtml(item.hint)}</span>
          </div>
          <span>Enter</span>
        </div>
      `).join("");
      document.querySelectorAll("[data-command-index]").forEach((button) => {
        button.onclick = () => {
          const idx = Number(button.getAttribute("data-command-index"));
          const item = filtered[idx];
          if (!item) return;
          closeCommandPalette();
          item.run();
        };
      });
    }

    function setView(view) {
      state.view = view;
      document.querySelectorAll(".nav button").forEach((button) => {
        button.classList.toggle("active", button.dataset.view === view);
      });
      document.querySelectorAll(".page").forEach((page) => {
        const active = page.dataset.view === view;
        page.classList.toggle("active", active);
      });
      const target = document.querySelector(`.page[data-view="${view}"]`);
      if (target) {
        target.style.opacity = "0";
        requestAnimationFrame(() => {
          target.style.opacity = "1";
        });
      }
    }

    function openCreateKeyModal() {
      el("modal-title").textContent = "Create API Key";
      el("modal-body").innerHTML = `
        <div class="modal-grid">
          <div>
            <div class="field">
              <label for="key-name">Key name</label>
              <input id="key-name" type="text" placeholder="e.g. Production Gateway" />
            </div>
            <div class="field">
              <label for="key-limit">Request limit</label>
              <input id="key-limit" type="number" min="1" value="500" />
            </div>
            <div class="field">
              <label for="key-notes">Notes</label>
              <textarea id="key-notes" rows="4" placeholder="Optional operational note"></textarea>
            </div>
          </div>
          <div class="panel" style="min-height: 100%;">
            <div class="panel-inner">
              <div class="summary-label">Why this matters</div>
              <div class="summary-value" style="font-size: 1.28rem;">Govern access like a real platform.</div>
              <div class="summary-subtext" style="margin-top: 12px;">
                New keys are immediately available for secure copy, usage tracking, enable/disable toggles, and revocation.
              </div>
            </div>
          </div>
        </div>
        <div class="modal-actions">
          <button class="btn btn-secondary" data-close-modal>Cancel</button>
          <button class="btn btn-primary" id="create-key-submit">Create Key</button>
        </div>
      `;
      bindModalEvents();
      openModal();
      el("create-key-submit").onclick = async () => {
        const name = el("key-name").value.trim();
        const limit = Number(el("key-limit").value || 0);
        const notes = el("key-notes").value.trim();
        if (!name) {
          toast("Missing name", "Enter a name for this API key.", "warning");
          return;
        }
        try {
          const result = await apiRequest("/admin/create-key", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ name, limit }),
          });
          closeModal();
          await refreshData();
          await showCreatedKey(result, notes);
        } catch (error) {
          toast("Creation failed", error.message, "danger");
        }
      };
    }

    async function showCreatedKey(result, notes) {
      el("modal-title").textContent = "API Key Created";
      el("modal-body").innerHTML = `
        <div class="panel" style="margin-bottom: 18px;">
          <div class="panel-inner">
            <div class="summary-label">New key</div>
            <div class="summary-value" style="font-size: 1.16rem;">${escapeHtml(result.name)}</div>
            <div class="key-value" style="margin-top: 16px;">
              <code id="new-key-code">${escapeHtml(result.api_key)}</code>
              <button class="btn btn-ghost" id="copy-new-key">Copy</button>
            </div>
            <div class="summary-subtext" style="margin-top: 12px;">Limit: ${formatNumber(result.limit)} requests</div>
            <div class="summary-subtext" style="margin-top: 6px;">${escapeHtml(notes || "No note provided")}</div>
          </div>
        </div>
        <div class="modal-actions">
          <button class="btn btn-secondary" data-close-modal>Close</button>
        </div>
      `;
      bindModalEvents();
      openModal();
      el("copy-new-key").onclick = async () => {
        await navigator.clipboard.writeText(result.api_key);
        toast("Copied", "New key copied to clipboard.");
      };
    }

    function bindModalEvents() {
      document.querySelectorAll("[data-close-modal]").forEach((button) => {
        button.onclick = closeModal;
      });
      document.querySelectorAll("[data-close-confirm]").forEach((button) => {
        button.onclick = closeConfirm;
      });
      document.querySelectorAll("[data-close-command]").forEach((button) => {
        button.onclick = closeCommandPalette;
      });
    }

    async function refreshData() {
      if (!state.adminKey) {
        showLoading();
        setAuthState(false);
        return;
      }
      showLoading();
      try {
        state.data = await apiRequest("/admin/bootstrap");
        renderAll();
        setAuthState(true);
        toast("Dashboard refreshed", "Live admin data loaded successfully.");
      } catch (error) {
        setAuthState(false);
        toast("Authentication failed", error.message, "danger");
        state.adminKey = "";
        localStorage.removeItem("westforge_admin_key");
        el("admin-key-input").value = "";
      }
    }

    function setAuthState(ready) {
      el("session-label").textContent = ready ? "Secure session" : "Admin session";
      el("settings-session").textContent = ready ? "Saved locally" : "Not saved";
    }

    function renderAll() {
      if (!state.data) return;
      renderStats();
      renderDashboard();
      renderKeys();
      renderModels();
      renderAnalytics();
      renderLogs();
      renderHealth();
      el("hero-model").textContent = state.data.current_model;
      el("model-name").textContent = state.data.current_model;
      el("settings-model").textContent = state.data.current_model;
    }

    function initNav() {
      document.querySelectorAll(".nav button").forEach((button) => {
        button.addEventListener("click", () => setView(button.dataset.view));
      });
      el("open-analytics-btn").addEventListener("click", () => setView("analytics"));
      el("new-key-btn").addEventListener("click", () => openCreateKeyModal());
      el("new-key-btn-2").addEventListener("click", () => openCreateKeyModal());
      el("command-btn").addEventListener("click", () => openCommandPalette());
      el("open-command-btn").addEventListener("click", () => openCommandPalette());
      el("profile-btn").addEventListener("click", (event) => {
        event.stopPropagation();
        el("profile-dropdown").classList.toggle("open");
      });
      document.addEventListener("click", (event) => {
        if (!el("profile-dropdown").contains(event.target) && !el("profile-btn").contains(event.target)) {
          el("profile-dropdown").classList.remove("open");
        }
      });
      document.addEventListener("keydown", (event) => {
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
          event.preventDefault();
          openCommandPalette();
        }
        if (event.key === "Escape") {
          closeModal();
          closeConfirm();
          closeCommandPalette();
          el("profile-dropdown").classList.remove("open");
        }
      });
      el("key-search").addEventListener("input", (event) => {
        state.keySearch = event.target.value;
        renderKeys();
      });
      document.querySelectorAll("[data-filter]").forEach((button) => {
        button.addEventListener("click", () => {
          state.filter = button.dataset.filter;
          document.querySelectorAll("[data-filter]").forEach((chip) => chip.classList.toggle("active", chip.dataset.filter === state.filter));
          renderKeys();
        });
      });
      el("save-admin-key").addEventListener("click", async () => {
        const value = el("admin-key-input").value.trim();
        if (!value) {
          toast("Missing admin key", "Paste the ADMIN_KEY to unlock the dashboard.", "warning");
          return;
        }
        state.adminKey = value;
        localStorage.setItem("westforge_admin_key", value);
        el("profile-dropdown").classList.remove("open");
        toast("Session saved", "Your admin session has been stored locally.");
        await refreshData();
      });
      el("refresh-session").addEventListener("click", () => refreshData());
      el("command-search").addEventListener("input", (event) => renderCommands(event.target.value));
      el("confirm-action").addEventListener("click", async () => {
        if (!state.confirmAction) return;
        const action = state.confirmAction;
        closeConfirm();
        await action();
      });
      bindModalEvents();
    }

    initNav();

    if (state.adminKey) {
      el("admin-key-input").value = state.adminKey;
      setAuthState(true);
      refreshData();
    } else {
      setAuthState(false);
      showLoading();
      toast("Admin key required", "Save your ADMIN_KEY to load the dashboard.", "warning");
    }
  </script>
</body>
</html>
"""


init_db()



