"""WSGI application for the fishing map. Only Python's standard library is needed."""
from contextlib import closing
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time
from urllib.parse import parse_qsl
from wsgiref.simple_server import make_server

ROOT = Path(__file__).resolve().parent
DATABASE = Path(os.environ.get("FISH_DB", ROOT / "data" / "markers.sqlite3"))
BOT_TOKEN = os.environ.get("MAX_BOT_TOKEN", "")
LIFETIME = 5 * 3600
SESSION_LIFETIME = 12 * 3600
STATUS = {"biting", "quiet"}


class ApiError(Exception):
    pass


def database():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATABASE, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS markers (
            id INTEGER PRIMARY KEY, author INTEGER NOT NULL, lat REAL NOT NULL,
            lon REAL NOT NULL, lake TEXT NOT NULL, status TEXT NOT NULL,
            note TEXT NOT NULL, expires INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS markers_expires ON markers(expires);
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY, author INTEGER NOT NULL, expires INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS sessions_expires ON sessions(expires);
    """)
    return conn


def validate_max(raw, now):
    if not BOT_TOKEN:
        raise ApiError("503 Service Unavailable", "Авторизация MAX пока не подключена.")
    try:
        pairs = parse_qsl(raw, strict_parsing=True, errors="strict", max_num_fields=32)
        params = dict(pairs)
        if len(params) != len(pairs):
            raise ValueError
        signature = params.pop("hash")
        if not re.fullmatch(r"[a-fA-F0-9]{64}", signature):
            raise ValueError
        check = "\n".join(f"{key}={value}" for key, value in sorted(params.items()))
        key = hmac.digest(b"WebAppData", BOT_TOKEN.encode(), "sha256")
        expected = hmac.new(key, check.encode(), "sha256").hexdigest()
        if not hmac.compare_digest(expected, signature.lower()):
            raise ValueError
        if not -60 <= now - int(params["auth_date"]) <= 900:
            raise ValueError
        user = json.loads(params["user"])
        user_id = user["id"]
        if type(user_id) is not int or not 0 < user_id < 2**63:
            raise ValueError
        return user_id
    except (ValueError, KeyError, TypeError):
        raise ApiError("401 Unauthorized", "Откройте приложение заново через бота MAX.") from None


def request_json(environ):
    try:
        size = int(environ.get("CONTENT_LENGTH") or "0")
        if not 0 < size <= 16384:
            raise ValueError
        if environ.get("CONTENT_TYPE", "").split(";")[0] != "application/json":
            raise ValueError
        data = json.loads(environ["wsgi.input"].read(size))
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (ValueError, UnicodeError):
        raise ApiError("400 Bad Request", "Некорректный запрос.") from None


def marker_fields(data):
    lat, lon = data.get("lat"), data.get("lon")
    lake, status, note = data.get("lake"), data.get("status"), data.get("note")
    if type(lat) not in (int, float) or type(lon) not in (int, float):
        raise ApiError("400 Bad Request", "Выберите точку на карте.")
    if not (51.9 <= lat <= 56.4 and 57.1 <= lon <= 63.6):
        raise ApiError("400 Bad Request", "Выберите точку в районе Челябинской области.")
    if (not isinstance(lake, str) or not 1 <= len(lake.strip()) <= 60
            or not isinstance(status, str) or status not in STATUS
            or not isinstance(note, str) or len(note.strip()) > 280):
        raise ApiError("400 Bad Request", "Проверьте название озера, статус и комментарий.")
    return round(lat, 6), round(lon, 6), lake.strip(), status, note.strip()


def json_result(start_response, status, value):
    body = json.dumps(value, ensure_ascii=False).encode()
    start_response(status, [
        ("Content-Type", "application/json; charset=utf-8"),
        ("Cache-Control", "no-store"),
        ("X-Content-Type-Options", "nosniff"),
        ("Content-Length", str(len(body))),
    ])
    return [body]


def application(environ, start_response):
    path = environ.get("PATH_INFO", "/")
    method = environ["REQUEST_METHOD"]
    if path == "/" and method == "GET":
        body = (ROOT / "index.html").read_bytes()
        start_response("200 OK", [
            ("Content-Type", "text/html; charset=utf-8"),
            ("Content-Length", str(len(body))),
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "strict-origin-when-cross-origin"),
        ])
        return [body]

    try:
        now = int(time.time())
        if path == "/api/auth" and method == "POST":
            raw = request_json(environ).get("initData")
            if not isinstance(raw, str):
                raise ApiError("400 Bad Request", "Вход доступен через MAX.")
            author = validate_max(raw, now)
            token = secrets.token_urlsafe(32)
            with closing(database()) as conn, conn:
                conn.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
                conn.execute("INSERT INTO sessions VALUES (?, ?, ?)",
                             (hashlib.sha256(token.encode()).hexdigest(), author, now + SESSION_LIFETIME))
            return json_result(start_response, "200 OK", {"token": token})

        if path == "/api/markers" and method in ("GET", "POST"):
            with closing(database()) as conn, conn:
                if method == "GET":
                    rows = conn.execute(
                        "SELECT id, lat, lon, lake, status, note, expires FROM markers "
                        "WHERE expires > ? ORDER BY expires DESC, id DESC",
                        (now,),
                    ).fetchall()
                    result = {"markers": [dict(row) for row in rows], "now": now}
                else:
                    auth = environ.get("HTTP_AUTHORIZATION", "")
                    token = auth.removeprefix("Bearer ")
                    if not auth.startswith("Bearer ") or not re.fullmatch(r"[\w-]{43}", token):
                        raise ApiError("401 Unauthorized", "Для публикации откройте приложение в MAX.")
                    session = conn.execute(
                        "SELECT author FROM sessions WHERE token_hash = ? AND expires > ?",
                        (hashlib.sha256(token.encode()).hexdigest(), now),
                    ).fetchone()
                    if not session:
                        raise ApiError("401 Unauthorized", "Сессия истекла. Откройте приложение заново в MAX.")
                    fields = marker_fields(request_json(environ))
                    conn.execute("DELETE FROM markers WHERE expires <= ?", (now,))
                    cursor = conn.execute(
                        "INSERT INTO markers (lat, lon, lake, status, note, author, expires) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)", (*fields, session["author"], now + LIFETIME),
                    )
                    result = {"id": cursor.lastrowid, "expires": now + LIFETIME}
            return json_result(start_response, "200 OK" if method == "GET" else "201 Created", result)

        raise ApiError("404 Not Found", "Страница не найдена.")
    except ApiError as exc:
        status, message = exc.args
        return json_result(start_response, status, {"error": message})


if __name__ == "__main__":
    with make_server("127.0.0.1", int(os.environ.get("PORT", "8000")), application) as server:
        print(f"http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()
