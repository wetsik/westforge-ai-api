from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel
from dotenv import load_dotenv
import requests
import sqlite3
import secrets
from datetime import datetime
import os

load_dotenv()

app = FastAPI(
    title="WestForge AI API",
    version="1.1.0"
)

ADMIN_KEY = os.getenv("ADMIN_KEY")
MODEL_NAME = os.getenv("MODEL_NAME", "qwen2.5:3b")
DB_PATH = "api_keys.db"


class ChatRequest(BaseModel):
    message: str


class CreateKeyRequest(BaseModel):
    name: str
    limit: int = 100


def db():
    return sqlite3.connect(DB_PATH)


def init_db():
    conn = db()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS api_keys (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            key TEXT NOT NULL UNIQUE,
            active INTEGER DEFAULT 1,
            usage_count INTEGER DEFAULT 0,
            usage_limit INTEGER DEFAULT 100,
            created_at TEXT NOT NULL
        )
    """)
    conn.commit()
    conn.close()


def check_admin_key(x_admin_key: str):
    if not ADMIN_KEY:
        raise HTTPException(status_code=500, detail="ADMIN_KEY is not configured")

    if x_admin_key != ADMIN_KEY:
        raise HTTPException(status_code=401, detail="Invalid admin key")


def check_api_key(api_key: str):
    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT id, name, active, usage_count, usage_limit FROM api_keys WHERE key = ?",
        (api_key,)
    )
    row = cur.fetchone()

    if not row:
        conn.close()
        raise HTTPException(status_code=401, detail="Invalid API key")

    key_id, name, active, usage_count, usage_limit = row

    if active != 1:
        conn.close()
        raise HTTPException(status_code=403, detail="API key disabled")

    if usage_count >= usage_limit:
        conn.close()
        raise HTTPException(status_code=429, detail="API key limit reached")

    cur.execute(
        "UPDATE api_keys SET usage_count = usage_count + 1 WHERE id = ?",
        (key_id,)
    )

    conn.commit()
    conn.close()

    return name


init_db()


@app.get("/")
def root():
    return {
        "status": "online",
        "service": "WestForge AI API",
        "model": MODEL_NAME
    }


@app.get("/health")
def health():
    return {"status": "healthy"}


@app.post("/admin/create-key")
def create_key(data: CreateKeyRequest, x_admin_key: str = Header(None)):
    check_admin_key(x_admin_key)

    new_key = "westforge-ai-" + secrets.token_hex(12)

    conn = db()
    cur = conn.cursor()

    cur.execute(
        """
        INSERT INTO api_keys (name, key, usage_limit, created_at)
        VALUES (?, ?, ?, ?)
        """,
        (data.name, new_key, data.limit, datetime.utcnow().isoformat())
    )

    conn.commit()
    conn.close()

    return {
        "name": data.name,
        "api_key": new_key,
        "limit": data.limit
    }


@app.get("/admin/keys")
def list_keys(x_admin_key: str = Header(None)):
    check_admin_key(x_admin_key)

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        SELECT id, name, key, active, usage_count, usage_limit, created_at
        FROM api_keys
    """)

    rows = cur.fetchall()
    conn.close()

    return [
        {
            "id": r[0],
            "name": r[1],
            "key": r[2],
            "active": bool(r[3]),
            "usage_count": r[4],
            "usage_limit": r[5],
            "created_at": r[6]
        }
        for r in rows
    ]


@app.post("/admin/disable-key/{key_id}")
def disable_key(key_id: int, x_admin_key: str = Header(None)):
    check_admin_key(x_admin_key)

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "UPDATE api_keys SET active = 0 WHERE id = ?",
        (key_id,)
    )

    conn.commit()
    conn.close()

    return {"success": True, "message": "API key disabled"}


@app.post("/admin/enable-key/{key_id}")
def enable_key(key_id: int, x_admin_key: str = Header(None)):
    check_admin_key(x_admin_key)

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "UPDATE api_keys SET active = 1 WHERE id = ?",
        (key_id,)
    )

    conn.commit()
    conn.close()

    return {"success": True, "message": "API key enabled"}


@app.post("/ai/chat")
def ai_chat(data: ChatRequest, x_api_key: str = Header(None)):
    if not x_api_key:
        raise HTTPException(status_code=401, detail="Missing API key")

    user_name = check_api_key(x_api_key)

    try:
        response = requests.post(
            "http://localhost:11434/api/chat",
            json={
                "model": MODEL_NAME,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "You are WestForge AI Assistant. "
                            "Answer clearly and helpfully. "
                            "Respond in the same language as the user."
                        )
                    },
                    {
                        "role": "user",
                        "content": data.message
                    }
                ],
                "stream": False
            },
            timeout=120
        )

        response.raise_for_status()
        result = response.json()

        return {
            "success": True,
            "user": user_name,
            "model": MODEL_NAME,
            "answer": result["message"]["content"]
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))