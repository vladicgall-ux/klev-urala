"""Persistent delivery queues for MAX bot messages."""
import base64
import binascii
from contextlib import closing
import json
import re
import sqlite3
import time

import max_chat

FILE_LIMIT = 5 * 1024 * 1024
REQUEST_LIMIT = 4 * ((FILE_LIMIT + 2) // 3) + 16384

SCHEMA = """
CREATE TABLE IF NOT EXISTS news (
    id TEXT PRIMARY KEY, body TEXT NOT NULL, files TEXT, attachments TEXT, created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS news_deliveries (
    news_id TEXT NOT NULL REFERENCES news(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL, part INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
    PRIMARY KEY (news_id, user_id, part)
);
CREATE INDEX IF NOT EXISTS news_pending ON news_deliveries(status, news_id, user_id, part);
CREATE TABLE IF NOT EXISTS comment_notifications (
    comment_id INTEGER PRIMARY KEY REFERENCES comments(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS comment_message_links (
    message_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
    comment_id INTEGER NOT NULL REFERENCES comments(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS comment_message_links_comment ON comment_message_links(comment_id);
CREATE TABLE IF NOT EXISTS comment_reply_drafts (
    user_id INTEGER PRIMARY KEY, comment_id INTEGER NOT NULL REFERENCES comments(id) ON DELETE CASCADE,
    selected_at INTEGER NOT NULL, expires INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS comment_reply_drafts_comment ON comment_reply_drafts(comment_id);
"""


def enqueue(conn, data, now):
    identifier, body, files = (data.get(key) for key in ("id", "text", "files"))
    if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9-]{36}", identifier):
        raise ValueError("Обновите страницу и повторите отправку.")
    if not isinstance(body, str) or not 1 <= len(body.strip()) <= 3500:
        raise ValueError("Введите текст новости, до 3 500 символов.")
    if not isinstance(files, list) or len(files) > 3:
        raise ValueError("Можно прикрепить до трёх файлов.")
    total = 0
    for file in files:
        filename = file.get("name") if isinstance(file, dict) else None
        encoded = file.get("data") if isinstance(file, dict) else None
        if not isinstance(filename, str) or not re.fullmatch(r'[^/\\\x00-\x1f\x7f"]{1,160}', filename) or not isinstance(encoded, str):
            raise ValueError("Некорректное имя или содержимое файла.")
        try:
            length = len(base64.b64decode(encoded, validate=True))
        except (ValueError, binascii.Error):
            raise ValueError("Не удалось прочитать файл.") from None
        total += length
        if not length or total > FILE_LIMIT:
            raise ValueError("Общий размер файлов — до 5 МБ.")
    conn.execute("BEGIN IMMEDIATE")
    if conn.execute("SELECT 1 FROM news WHERE id = ?", (identifier,)).fetchone():
        return latest(conn, identifier)
    if not conn.execute("SELECT 1 FROM bot_users WHERE active = 1 LIMIT 1").fetchone():
        raise ValueError("Пока нет получателей. Пользователям нужно запустить бота.")
    conn.execute("INSERT INTO news VALUES (?, ?, ?, ?, ?)", (identifier, body.strip(),
                 json.dumps(files) if files else None, None if files else "[]", now))
    for part in range(max(1, len(files))):
        conn.execute(
            "INSERT INTO news_deliveries (news_id, user_id, part) "
            "SELECT ?, id, ? FROM bot_users WHERE active = 1", (identifier, part))
    return latest(conn, identifier)


def latest(conn, identifier=None):
    if identifier is None:
        row = conn.execute("SELECT id FROM news ORDER BY rowid DESC LIMIT 1").fetchone()
        if row is None:
            return None
        identifier = row["id"]
    result = {"total": 0, "pending": 0, "sent": 0, "failed": 0}
    for row in conn.execute(
        "SELECT SUM(status IN ('pending','sending')) AS pending, SUM(status <> 'sent') AS unsuccessful "
        "FROM news_deliveries WHERE news_id = ? GROUP BY user_id", (identifier,)
    ):
        result["total"] += 1
        status = "pending" if row["pending"] else "failed" if row["unsuccessful"] else "sent"
        result[status] += 1
    return result


def send(bot_token, user_id, message, attachments=()):
    for delay in (0, 1, 3, 7):
        time.sleep(delay)
        try:
            return max_chat.send_message(bot_token, user_id, message, attachments)
        except max_chat.MaxApiError as exc:
            if exc.status != 429 and exc.code != "attachment.not.ready":
                return None
        except max_chat.MAX_API_ERRORS:
            # The remote API may have accepted the message before the connection failed.
            return None
    return None


def send_part(bot_token, delivery):
    attachments = json.loads(delivery["attachments"])
    part = delivery["part"]
    message = delivery["body"] if part == 0 else "Файл к новости"
    sent = send(bot_token, delivery["user_id"], message, attachments[part:part + 1])
    return "sent" if sent is not None else "failed"


def deliver_comment(database, bot_token):
    with closing(database()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        delivery = conn.execute("""
            SELECT q.comment_id, q.user_id, c.marker_id, c.display_name, c.text, c.reply_to,
                   m.lake, m.expires, COALESCE(u.active, 1) AS active
            FROM comment_notifications q
            JOIN comments c ON c.id = q.comment_id
            JOIN markers m ON m.id = c.marker_id
            LEFT JOIN bot_users u ON u.id = q.user_id
            ORDER BY q.comment_id LIMIT 1
        """).fetchone()
        if delivery is None:
            return False
        # Claim before sending so concurrent workers cannot send the same message.
        conn.execute("DELETE FROM comment_notifications WHERE comment_id = ?", (delivery["comment_id"],))
    if delivery["active"] and delivery["expires"] > time.time():
        title = "Вам ответили на комментарий" if delivery["reply_to"] else "Новый комментарий к вашей метке"
        message = f"{title} · {delivery['lake']}\n\n{delivery['display_name']}: {delivery['text']}"
        keyboard = {"type": "inline_keyboard", "payload": {"buttons": [[{
            "type": "callback", "text": "Ответить",
            "payload": f"reply:{delivery['marker_id']}:{delivery['comment_id']}",
        }]]}}
        sent = send(bot_token, delivery["user_id"], message, [keyboard])
        if sent is None:
            print("MAX: уведомление о комментарии не доставлено.", flush=True)
        else:
            sent_message = sent.get("message")
            body = sent_message.get("body") if isinstance(sent_message, dict) else None
            message_id = body.get("mid") if isinstance(body, dict) else None
            if isinstance(message_id, str) and message_id:
                with closing(database()) as conn, conn:
                    conn.execute(
                        "INSERT OR IGNORE INTO comment_message_links "
                        "SELECT ?, ?, id FROM comments WHERE id = ?",
                        (message_id, delivery["user_id"], delivery["comment_id"]),
                    )
    return True


def work_once(database, bot_token):
    if deliver_comment(database, bot_token):
        return True
    with closing(database()) as conn, conn:
        item = conn.execute(
            "SELECT n.id, n.files FROM news n WHERE n.files IS NOT NULL ORDER BY n.rowid LIMIT 1"
        ).fetchone()
    if item is not None:
        try:
            attachments = [max_chat.upload_file(bot_token, file["name"], base64.b64decode(file["data"]))
                           for file in json.loads(item["files"])]
        except max_chat.MAX_API_ERRORS as exc:
            print(f"MAX: загрузка вложения к новости не удалась ({type(exc).__name__}).", flush=True)
            with closing(database()) as conn, conn:
                conn.execute("UPDATE news SET files = NULL WHERE id = ?", (item["id"],))
                conn.execute("UPDATE news_deliveries SET status = 'failed' WHERE news_id = ? AND status = 'pending'",
                             (item["id"],))
        else:
            with closing(database()) as conn, conn:
                conn.execute("UPDATE news SET files = NULL, attachments = ? WHERE id = ?",
                             (json.dumps(attachments), item["id"]))
        return True
    with closing(database()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        delivery = conn.execute(
            "SELECT d.news_id, d.user_id, d.part, n.body, n.attachments, COALESCE(u.active, 0) AS active "
            "FROM news_deliveries d JOIN news n ON n.id = d.news_id "
            "LEFT JOIN bot_users u ON u.id = d.user_id "
            "WHERE d.status = 'pending' AND n.attachments IS NOT NULL "
            "ORDER BY n.rowid, d.user_id, d.part LIMIT 1"
        ).fetchone()
        if delivery is None:
            return False
        key = (delivery["news_id"], delivery["user_id"], delivery["part"])
        conn.execute("UPDATE news_deliveries SET status = 'sending' WHERE news_id = ? AND user_id = ? AND part = ?", key)
    status = send_part(bot_token, delivery) if delivery["active"] else "failed"
    with closing(database()) as conn, conn:
        conn.execute("UPDATE news_deliveries SET status = ? WHERE news_id = ? AND user_id = ? AND part = ?", (status, *key))
        if status != "sent":
            conn.execute("UPDATE news_deliveries SET status = 'failed' WHERE news_id = ? AND user_id = ? AND status = 'pending'",
                         key[:2])
    return True


def run(database, bot_token):
    with closing(database()) as conn, conn:
        conn.execute("UPDATE news_deliveries SET status = 'failed' WHERE status = 'sending'")
    while True:
        try:
            busy = work_once(database, bot_token)
        except sqlite3.Error:
            print("MAX: очередь сообщений временно недоступна.", flush=True)
            busy = False
        time.sleep(.15 if busy else 2)
