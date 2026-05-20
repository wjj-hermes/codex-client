#!/usr/bin/env python3
"""
Codex Desktop - 本地 GUI 后端
Flask + SQLite + Server-Sent Events
"""

import json
import os
import subprocess
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from flask import Flask, request, jsonify, Response, send_from_directory
from flask_cors import CORS

# ============================================================
# 配置
# ============================================================
BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR.parent / "frontend"
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

DB_PATH = DATA_DIR / "conversations.db"
CODEX_CMD = "cmd /c codex exec --sandbox workspace-write --skip-git-repo-check --json -"

app = Flask(__name__, static_folder=str(FRONTEND_DIR), static_url_path="")
CORS(app)

# ============================================================
# 数据库
# ============================================================
import sqlite3


def get_db():
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    conn = get_db()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS conversations (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('user','assistant','system','tool')),
            content TEXT NOT NULL,
            timestamp TEXT NOT NULL,
            FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, id);
    """)
    conn.commit()
    conn.close()


init_db()

# ============================================================
# 对话管理 API
# ============================================================

@app.route("/api/conversations", methods=["GET"])
def list_conversations():
    conn = get_db()
    rows = conn.execute(
        "SELECT id, title, created_at, updated_at FROM conversations ORDER BY updated_at DESC"
    ).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@app.route("/api/conversations", methods=["POST"])
def create_conversation():
    data = request.get_json() or {}
    title = data.get("title", "新对话")
    now = datetime.now().isoformat()
    conv_id = str(uuid.uuid4())
    conn = get_db()
    conn.execute(
        "INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
        (conv_id, title, now, now),
    )
    conn.commit()
    conn.close()
    return jsonify({"id": conv_id, "title": title, "created_at": now, "updated_at": now}), 201


@app.route("/api/conversations/<conv_id>", methods=["DELETE"])
def delete_conversation(conv_id):
    conn = get_db()
    conn.execute("DELETE FROM conversations WHERE id = ?", (conv_id,))
    conn.commit()
    conn.close()
    return jsonify({"ok": True})


@app.route("/api/conversations/<conv_id>/rename", methods=["PATCH"])
def rename_conversation(conv_id):
    data = request.get_json()
    title = data.get("title", "未命名")
    conn = get_db()
    conn.execute(
        "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
        (title, datetime.now().isoformat(), conv_id),
    )
    conn.commit()
    conn.close()
    return jsonify({"ok": True})


@app.route("/api/conversations/<conv_id>/messages", methods=["GET"])
def get_messages(conv_id):
    conn = get_db()
    rows = conn.execute(
        "SELECT id, role, content, timestamp FROM messages WHERE conversation_id = ? ORDER BY id",
        (conv_id,),
    ).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


# ============================================================
# Codex 执行（SSE 流式）
# ============================================================

def save_message(conv_id, role, content):
    conn = get_db()
    conn.execute(
        "INSERT INTO messages (conversation_id, role, content, timestamp) VALUES (?, ?, ?, ?)",
        (conv_id, role, content, datetime.now().isoformat()),
    )
    conn.execute(
        "UPDATE conversations SET updated_at = ? WHERE id = ?",
        (datetime.now().isoformat(), conv_id),
    )
    conn.commit()
    conn.close()


@app.route("/api/chat/<conv_id>", methods=["POST"])
def chat(conv_id):
    data = request.get_json()
    prompt = data.get("prompt", "").strip()
    if not prompt:
        return jsonify({"error": "prompt is required"}), 400

    # 先存用户消息
    save_message(conv_id, "user", prompt)

    # 自动更新标题（取第一条消息的前30字）
    conn = get_db()
    msg_count = conn.execute(
        "SELECT COUNT(*) as cnt FROM messages WHERE conversation_id = ?", (conv_id,)
    ).fetchone()["cnt"]
    conn.close()
    if msg_count == 1:
        title = prompt[:40] + ("..." if len(prompt) > 40 else "")
        conn = get_db()
        conn.execute(
            "UPDATE conversations SET title = ? WHERE id = ?",
            (title, conv_id),
        )
        conn.commit()
        conn.close()

    def generate():
        full_response = ""
        try:
            proc = subprocess.Popen(
                CODEX_CMD,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                creationflags=subprocess.CREATE_NO_WINDOW,
            )

            # 发送 prompt（JSON 格式）
            input_data = json.dumps({"prompt": prompt})
            stdout, stderr = proc.communicate(input=input_data, timeout=300)

            if proc.returncode != 0:
                error_msg = stderr.strip() or f"exit code {proc.returncode}"
                yield f"data: {json.dumps({'error': error_msg})}\n\n"
                save_message(conv_id, "assistant", f"[错误] {error_msg}")
                return

            # 解析 JSON lines 输出
            for line in stdout.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError:
                    continue

                content = chunk.get("content", "")
                if chunk.get("type") == "text" and content:
                    full_response += content
                    yield f"data: {json.dumps({'type': 'text', 'content': content})}\n\n"
                elif chunk.get("type") == "tool_use":
                    tool_name = chunk.get("name", "")
                    tool_input = chunk.get("input", "")
                    if tool_name:
                        yield f"data: {json.dumps({'type': 'tool', 'name': tool_name, 'input': tool_input})}\n\n"
                elif chunk.get("type") == "tool_result":
                    result = chunk.get("result", "")
                    if result:
                        yield f"data: {json.dumps({'type': 'tool_result', 'content': result})}\n\n"
                elif chunk.get("type") == "finish":
                    yield f"data: {json.dumps({'type': 'finish'})}\n\n"

            if full_response:
                save_message(conv_id, "assistant", full_response)
            else:
                # 如果没解析出 content，保存 raw stdout
                save_message(conv_id, "assistant", stdout)
                yield f"data: {json.dumps({'type': 'text', 'content': stdout})}\n\n"
                yield f"data: {json.dumps({'type': 'finish'})}\n\n"

        except subprocess.TimeoutExpired:
            proc.kill()
            error_msg = "Codex 执行超时（5分钟）"
            yield f"data: {json.dumps({'error': error_msg})}\n\n"
            save_message(conv_id, "assistant", f"[错误] {error_msg}")
        except Exception as e:
            error_msg = str(e)
            yield f"data: {json.dumps({'error': error_msg})}\n\n"

    return Response(generate(), mimetype="text/event-stream")


# ============================================================
# 前端静态文件
# ============================================================

@app.route("/")
def index():
    return send_from_directory(str(FRONTEND_DIR), "index.html")


# ============================================================
# 启动
# ============================================================

if __name__ == "__main__":
    import webbrowser

    port = 5173
    # 设置 stdout 编码为 utf-8
    import sys
    sys.stdout.reconfigure(encoding='utf-8')
    print(f"\n[*] Codex Desktop 已启动 -> http://localhost:{port}")
    print("   按 Ctrl+C 停止\n")
    webbrowser.open(f"http://localhost:{port}")
    app.run(host="127.0.0.1", port=port, debug=False, threaded=True)