"""WSGI application for the fishing map. Only Python's standard library is needed."""
from contextlib import closing
from functools import lru_cache
import gzip
from decimal import Decimal
import hashlib
import hmac
import json
import os
import random
from pathlib import Path
import re
import secrets
import sqlite3
import sys
from threading import Lock, Thread
import time
from urllib.parse import parse_qsl, parse_qs, urlencode
from wsgiref.simple_server import make_server

import legal
import max_chat
import news

ROOT = Path(__file__).resolve().parent
DATABASE = Path(os.environ.get("FISH_DB", ROOT / "data" / "markers.sqlite3"))
BOT_TOKEN = os.environ.get("MAX_BOT_TOKEN", "").strip()
ADMIN_IDS = frozenset(os.environ.get("MAX_ADMIN_IDS", "").replace(",", " ").split())
LIFETIME = 5 * 3600
SESSION_LIFETIME = 12 * 3600
ONLINE_WINDOW = 60
STATUS = {"biting", "quiet"}
MARKER_INTERVAL = 3600
DISCUSSION_LABEL = " · Вопрос от «Клёва Урала»"
LEGACY_DISCUSSION_LABEL = " · автовопрос"
DISCUSSION_NAMES = ("Андрей", "Макс", "Сергей", "Дима", "Илья", "Виктор", "Павел", "Роман")
DISCUSSION_DELAY = 10 * 60
BITING_NOTES = (
    "Кто сегодня на водоёме «{lake}»? Поделитесь, на что берёт.",
    "Какой горизонт сегодня работает на водоёме «{lake}»?",
    "Кто рыбачит на водоёме «{lake}», подскажите, у берега активнее или дальше?",
    "Что сегодня лучше пробовать на водоёме «{lake}»: мотыля или безмотылку?",
    "Как шла рыбалка с утра на водоёме «{lake}»?",
    "У кого на водоёме «{lake}» были поклёвки, на какой глубине ловили?",
    "На водоёме «{lake}» получилось раскормить лунку или лучше искать рыбу?",
    "Кто уже вернулся с водоёма «{lake}», какая снасть сработала?",
    "Как сегодня на водоёме «{lake}»: рыба стоит у дна или поднимается?",
    "На водоёме «{lake}» кто-нибудь пробовал мелкую мормышку? Поделитесь, как вышло.",
    "Кто ловил на водоёме «{lake}» ближе к обеду, клёв менялся?",
    "Какой темп проводки сработал сегодня на водоёме «{lake}»?",
    "Что сегодня ловилось на водоёме «{lake}»? Напишите, если уже проверили.",
    "На водоёме «{lake}» ловили с одной лунки или приходилось перемещаться?",
    "Стоило ли сегодня на водоёме «{lake}» менять насадку в течение дня?",
    "Кто был на водоёме «{lake}», какая оснастка оказалась удачной?",
    "На водоёме «{lake}» клёв лучше шёл сразу после прикормки или позже?",
    "Поделитесь, в какое время лучше отзывалась рыба на водоёме «{lake}».",
)
UELGI_NOTES = (
    "Кто сегодня на Уелгах, отзывается карась на мотыля?",
    "Как карась на Уелгах сегодня: у дна или выше?",
    "Кто рыбачит на Уелгах, на какой глубине были поклёвки?",
    "Как по времени на Уелгах: карась активнее утром или к обеду?",
)
FOLLOWUP_QUESTIONS = (
    "На что сегодня лучше берёт?",
    "На какой глубине были поклёвки?",
    "Кто ловил с утра, во сколько началось?",
    "Мотыль сработал или лучше без насадки?",
    "У берега было тише или наоборот?",
    "Поклёвки у дна или рыба поднималась?",
    "Какой размер мормышки сработал?",
    "Какая рыба попадалась сегодня?",
    "Кто прикармливал, рыба подошла к лунке?",
    "К вечеру клёв оживился?",
    "Поклёвки шли короткими выходами или стабильно?",
    "Рыба отзывалась на игру или на паузу?",
    "Кто менял глубину, на какой остановился?",
    "На стоячую снасть пробовали? Как результат?",
    "Кто ловил ближе к обеду, как там по активности?",
    "Какая насадка сегодня удивила?",
    "Одна лунка работала или лучше было поискать?",
    "Мормышку какого цвета пробовали?",
    "Поклёвки были уверенные или еле заметные?",
    "Кто ещё на месте, как клёв прямо сейчас?",
    "По одному мотылю насаживали или пучком?",
    "Пробовали ставить две разные насадки рядом?",
    "После прикормки сколько ждали первую поклёвку?",
    "Сработала мелкая мормышка или ставили потяжелее?",
    "Поклёвки были на подъёме или на опускании?",
    "На какой проводке рыба отзывалась чаще?",
    "Поплавок поднимало или сразу тянуло вниз?",
    "Кто пробовал опарыша, были поклёвки?",
    "Стало ли лучше ближе к сумеркам?",
    "Смена насадки помогла, когда клёв стих?",
    "Рыба брала сразу или сначала теребила насадку?",
    "С какой глубины начали искать рыбу?",
    "Были поклёвки на верхнюю мормышку?",
    "После первой рыбы лунка продолжила работать?",
    "Кто менял цвет мормышки, какой сработал?",
    "Какую паузу выдерживали между проводками?",
    "С прикормкой было больше поклёвок?",
    "Кто пробовал ловить ночью, во сколько вышла рыба?",
    "Чаще брало на краю участка или ближе к середине?",
    "Какая снасть сегодня лучше показала осторожные поклёвки?",
    "Стоило менять лунку после долгой паузы?",
    "Пробовали насадить мотыля колечком? Был толк?",
    "Поклёвки были ближе к камышу или на открытом месте?",
    "Кто менял кивок, стало лучше видно поклёвки?",
    "Пробовали поднимать приманку выше обычного?",
    "Кто ловил поплавочной удочкой, как она сегодня?",
    "Какая форма мормышки сработала лучше?",
)
UELGI_LAKE_ID = "way/32337488"
MAP_FILES = {region: ROOT / "map" / f"{region}.json.gz" for region in ("chelyabinsk", "sverdlovsk")}
DEFAULT_REGION = "chelyabinsk"
WELCOME_LOCK = Lock()


class ApiError(Exception):
    pass


def database():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATABASE, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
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
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, username TEXT NOT NULL,
            joined INTEGER NOT NULL, last_seen INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS users_last_seen ON users(last_seen);
        CREATE TABLE IF NOT EXISTS verified_contacts (
            author INTEGER PRIMARY KEY, verified_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS marker_ids (
            singleton INTEGER PRIMARY KEY CHECK(singleton = 1), last_id INTEGER NOT NULL
        );
        INSERT OR IGNORE INTO marker_ids SELECT 1, COALESCE(MAX(id), 0) FROM markers;
        CREATE TABLE IF NOT EXISTS marker_rotation (
            singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
            first_slot INTEGER NOT NULL, last_slot INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS scheduled_catches (
            id INTEGER PRIMARY KEY, author INTEGER NOT NULL, region TEXT NOT NULL,
            water_id TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL,
            lake TEXT NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS comments (
            id INTEGER PRIMARY KEY, marker_id INTEGER NOT NULL REFERENCES markers(id) ON DELETE CASCADE,
            author INTEGER NOT NULL, display_name TEXT NOT NULL, text TEXT NOT NULL,
            reply_to INTEGER REFERENCES comments(id) ON DELETE SET NULL, created INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS comments_marker ON comments(marker_id, id);
        CREATE INDEX IF NOT EXISTS comments_author ON comments(author, created);
        CREATE TABLE IF NOT EXISTS marker_followups (
            marker_id INTEGER PRIMARY KEY REFERENCES markers(id) ON DELETE CASCADE,
            due_at INTEGER NOT NULL, question TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS bot_users (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, joined INTEGER NOT NULL,
            event_at INTEGER NOT NULL, active INTEGER NOT NULL, profile_url TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS welcome_deliveries (
            event_key TEXT PRIMARY KEY, sent_at INTEGER NOT NULL
        );
    """)
    conn.executescript(news.SCHEMA + legal.SCHEMA)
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
        names = [profile_text(user.get(field)) for field in ("first_name", "last_name")]
        return user_id, " ".join(filter(None, names)) or "Пользователь MAX", profile_text(user.get("username"))
    except (ValueError, KeyError, TypeError):
        raise ApiError("401 Unauthorized", "Откройте приложение заново через бота MAX.") from None


def profile_text(value):
    if not isinstance(value, str):
        return ""
    return " ".join(value.encode("utf-8", errors="replace").decode().split())[:80]


def verify_contact(contact, author, now):
    if not isinstance(contact, dict):
        raise ApiError("400 Bad Request", "Подтвердите номер в окне MAX.")
    phone, auth_date, signature = (contact.get(field) for field in ("phone", "authDate", "hash"))
    if isinstance(auth_date, int) and not isinstance(auth_date, bool):
        auth_date = str(auth_date)
    if (not isinstance(phone, str) or not re.fullmatch(r"\+?[0-9]{7,15}", phone)
            or not isinstance(auth_date, str) or not re.fullmatch(r"[0-9]{10}|[0-9]{13}", auth_date)
            or not isinstance(signature, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", signature)):
        raise ApiError("401 Unauthorized", "MAX не подтвердил номер. Попробуйте ещё раз.")
    timestamp = int(auth_date) / (1000 if len(auth_date) == 13 else 1)
    if not -60 <= now - timestamp <= 900:
        raise ApiError("401 Unauthorized", "Подтверждение устарело. Запросите номер ещё раз.")
    message = f"authDate={auth_date}\nphone={phone.removeprefix('+')}\nuserId={author}"
    expected = hmac.new(BOT_TOKEN.encode(), message.encode(), "sha256").hexdigest()
    if not hmac.compare_digest(expected, signature.lower()):
        raise ApiError("401 Unauthorized", "MAX не подтвердил номер. Попробуйте ещё раз.")


def session_author(conn, environ, now):
    auth = environ.get("HTTP_AUTHORIZATION", "")
    token = auth.removeprefix("Bearer ")
    if auth.startswith("Bearer ") and re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        session = conn.execute(
            "SELECT s.author FROM sessions s JOIN verified_contacts v ON v.author = s.author "
            "WHERE s.token_hash = ? AND s.expires > ?",
            (hashlib.sha256(token.encode()).hexdigest(), now),
        ).fetchone()
        if session and not legal.missing(conn, session["author"]):
            return session["author"]
    raise ApiError("401 Unauthorized", "Для этого действия откройте приложение заново в MAX.")


def record_presence(conn, author, now):
    conn.execute(
        "INSERT INTO users VALUES (?, 'Пользователь MAX', '', ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET last_seen = MAX(users.last_seen, excluded.last_seen)",
        (author, now, now),
    )


def request_json(environ, max_size=16384):
    try:
        size = int(environ.get("CONTENT_LENGTH") or "0")
        if not 0 < size <= max_size:
            raise ValueError
        if environ.get("CONTENT_TYPE", "").split(";")[0] != "application/json":
            raise ValueError
        data = json.loads(environ["wsgi.input"].read(size))
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (ValueError, UnicodeError):
        raise ApiError("400 Bad Request", "Некорректный запрос.") from None


@lru_cache(maxsize=len(MAP_FILES))
def map_data(region=DEFAULT_REGION):
    return json.loads(gzip.decompress(MAP_FILES[region].read_bytes()))


def inside_ring(lon, lat, ring):
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        if (y1 > lat) != (y2 > lat):
            crossing = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
            if lon < crossing:
                inside = not inside
    return inside


def inside_polygons(lon, lat, polygons):
    return any(inside_ring(lon, lat, outer) and not any(
        inside_ring(lon, lat, hole) for hole in holes
    ) for outer, *holes in polygons)


def lake_at(lat, lon, region=None):
    for name in (region,) if region else MAP_FILES:
        lake = region_lake_at(lat, lon, name)
        if lake is not None:
            return lake
    return None


def region_lake_at(lat, lon, region):
    data = map_data(region)
    west, south, east, north = data["bounds"]
    if not (west <= lon <= east and south <= lat <= north):
        return None
    for lake in data["lakes"]:
        west, south, east, north = lake[2]
        if west <= lon <= east and south <= lat <= north and inside_polygons(lon, lat, lake[4]):
            return lake
    return None


def allocate_marker_ids(conn, count):
    conn.execute(
        "UPDATE marker_ids SET last_id = MAX(last_id, "
        "(SELECT COALESCE(MAX(id), 0) FROM markers)) + ? WHERE singleton = 1", (count,),
    )
    last = conn.execute("SELECT last_id FROM marker_ids WHERE singleton = 1").fetchone()[0]
    return range(last - count + 1, last + 1)


@lru_cache(maxsize=len(MAP_FILES))
def poll_lakes(region):
    lakes = {}
    for identifier, name, _, (lon, lat), polygons in map_data(region)["lakes"]:
        if name and inside_polygons(lon, lat, polygons):
            lakes.setdefault(name.casefold().replace("ё", "е"), (identifier, lat, lon, name))
    return tuple(lakes.values())


def ensure_rotating_markers(conn, now):
    slot = now // MARKER_INTERVAL
    query = "SELECT first_slot, last_slot FROM marker_rotation WHERE singleton = 1"
    rotation = conn.execute(query).fetchone()
    if rotation is not None and rotation["last_slot"] >= slot:
        return set()
    conn.execute("BEGIN IMMEDIATE")
    rotation = conn.execute(query).fetchone()
    if rotation is not None and rotation["last_slot"] >= slot:
        return set()
    first_slot = rotation["first_slot"] if rotation is not None else slot
    offset = slot - first_slot
    region = DEFAULT_REGION if offset % 2 == 0 else "sverdlovsk"
    uelgi_slot = region == DEFAULT_REGION and offset % 4 == 0
    catch = conn.execute(
        "SELECT * FROM scheduled_catches WHERE region = ? AND (water_id = ?) = ? ORDER BY id LIMIT 1",
        (region, UELGI_LAKE_ID, uelgi_slot),
    ).fetchone()

    previous_questions = {row[0] for row in conn.execute("SELECT question FROM marker_followups")}
    previous = {(row["lat"], row["lon"]): row["note"] for row in conn.execute(
        "SELECT lat, lon, note FROM markers WHERE author = 0 ORDER BY id",
    )}
    lakes = poll_lakes(region)
    note = ""
    author = 0
    status = "quiet" if (offset // 2) % 10 == 9 else "biting"
    if catch:
        lat, lon, lake, status, note, author = (
            catch[k] for k in ("lat", "lon", "lake", "status", "note", "author")
        )
        conn.execute("DELETE FROM scheduled_catches WHERE id = ?", (catch["id"],))
    elif uelgi_slot:
        _, lat, lon, lake = next(lake for lake in lakes if lake[0] == UELGI_LAKE_ID)
        note = random.choice([text for text in UELGI_NOTES if text != previous.get((lat, lon))])
    else:
        candidates = [lake for lake in lakes if lake[0] != UELGI_LAKE_ID]
        fresh = [lake for lake in candidates if lake[1:3] not in previous]
        _, lat, lon, lake = random.choice(fresh or candidates)

    marker_id = next(iter(allocate_marker_ids(conn, 1)))
    conn.execute("DELETE FROM markers WHERE author = 0 AND expires <= ?", (now,))
    conn.execute(
        "INSERT INTO markers (id, lat, lon, lake, status, note, author, expires) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (marker_id, lat, lon, lake, status, note, author, now + LIFETIME),
    )
    conn.execute(
        "INSERT INTO marker_rotation VALUES (1, ?, ?) "
        "ON CONFLICT(singleton) DO UPDATE SET last_slot = excluded.last_slot", (first_slot, slot),
    )
    return previous_questions


def discussion_name():
    return random.choice(DISCUSSION_NAMES) + DISCUSSION_LABEL


def refresh_marker_discussions(conn, now):
    previous_questions = ensure_rotating_markers(conn, now)
    missing = """
        SELECT m.id, m.lake, m.status, m.note FROM markers m
        LEFT JOIN marker_followups f ON f.marker_id = m.id
        WHERE m.author = 0 AND m.expires > ? AND f.marker_id IS NULL
        ORDER BY m.id
    """
    due = """
        SELECT f.marker_id, f.question FROM marker_followups f
        JOIN markers m ON m.id = f.marker_id
        WHERE f.due_at <= ? AND m.expires > ?
          AND NOT EXISTS (SELECT 1 FROM comments c WHERE c.marker_id = m.id AND c.author = 0)
        ORDER BY f.due_at, f.marker_id
    """
    legacy_comments = (
        "SELECT id, display_name FROM comments WHERE author = 0 "
        "AND (display_name = 'Клёв Урала' OR display_name LIKE ?)"
    )
    legacy_args = ("%" + LEGACY_DISCUSSION_LABEL,)
    if not conn.in_transaction:
        if not (conn.execute(missing, (now,)).fetchone() or conn.execute(due, (now, now)).fetchone()
                or conn.execute(legacy_comments, legacy_args).fetchone()):
            return
        conn.execute("BEGIN IMMEDIATE")
    rows = conn.execute(missing, (now,)).fetchall()
    captions = iter(random.sample(BITING_NOTES, len(BITING_NOTES)))
    used_questions = previous_questions | {row[0] for row in conn.execute("SELECT question FROM marker_followups")}
    questions = random.sample([q for q in FOLLOWUP_QUESTIONS if q not in used_questions], len(rows))
    for row, question in zip(rows, questions):
        if row["status"] == "biting" and not row["note"]:
            caption = (random.choice(UELGI_NOTES) if row["lake"] == "озеро Уелги"
                       else next(captions).format(lake=row["lake"]))
            conn.execute("UPDATE markers SET note = ? WHERE id = ?", (caption, row["id"]))
        conn.execute("INSERT INTO marker_followups VALUES (?, ?, ?)", (row["id"], now + DISCUSSION_DELAY, question))
    for row in conn.execute(legacy_comments, legacy_args).fetchall():
        name = row["display_name"]
        updated = (name.removesuffix(LEGACY_DISCUSSION_LABEL) + DISCUSSION_LABEL
                   if name.endswith(LEGACY_DISCUSSION_LABEL) else discussion_name())
        conn.execute("UPDATE comments SET display_name = ? WHERE id = ?", (updated, row["id"]))
    conn.executemany(
        "INSERT INTO comments (marker_id, author, display_name, text, created) VALUES (?, 0, ?, ?, ?)",
        ((row["marker_id"], discussion_name(), row["question"], now)
         for row in conn.execute(due, (now, now)).fetchall()),
    )


def run_marker_discussions():
    while True:
        try:
            with closing(database()) as conn, conn:
                refresh_marker_discussions(conn, int(time.time()))
        except sqlite3.Error as exc:
            print(f"Метки: {exc}", file=sys.stderr, flush=True)
        time.sleep(5)


def marker_fields(data):
    lat, lon = data.get("lat"), data.get("lon")
    lake, status, note = data.get("lake"), data.get("status"), data.get("note")
    if type(lat) not in (int, float) or type(lon) not in (int, float):
        raise ApiError("400 Bad Request", "Выберите точку на карте.")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ApiError("400 Bad Request", "Проверьте координаты.")
    if (not isinstance(lake, str) or not 1 <= len(lake.strip()) <= 60
            or not isinstance(status, str) or status not in STATUS
            or not isinstance(note, str) or len(note.strip()) > 280):
        raise ApiError("400 Bad Request", "Проверьте название озера, статус и комментарий.")
    lat, lon = round(lat, 6), round(lon, 6)
    region = data.get("region", DEFAULT_REGION)
    if not isinstance(region, str) or region not in MAP_FILES:
        raise ApiError("400 Bad Request", "Выберите область на карте.")
    water = lake_at(lat, lon, region)
    if water is None:
        raise ApiError("400 Bad Request", "Метки можно ставить только внутри озёр на карте выбранной области.")
    return lat, lon, water[1] or lake.strip(), status, note.strip()


def catch_note(data, note, scheduled, status):
    catch = data.get("catch")
    if catch is None and not scheduled:
        return note
    if not isinstance(catch, dict):
        raise ApiError("400 Bad Request", "Заполните данные об улове.")
    details = []
    for key, label, maximum in (
        ("fish", "Рыба", 60), ("weight", "Улов", 10),
        ("depth", "Глубина", 10), ("groundbait", "Прикормка", 100),
        ("bait", "Насадка", 80),
    ):
        value = catch.get(key, "")
        if not isinstance(value, str) or len(value.strip()) > maximum:
            raise ApiError("400 Bad Request", f"Проверьте поле «{label}».")
        value = value.strip()
        if key in ("weight", "depth") and value:
            unit = "кг" if key == "weight" else "м"
            number = value.replace(",", ".")
            if not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,3})?", number) or Decimal(number) <= 0:
                raise ApiError("400 Bad Request", f"Укажите положительное число в поле «{label}» ({unit}).")
            value = f"{format(Decimal(number).normalize(), 'f').replace('.', ',')} {unit}"
        if not value and scheduled and key != "bait":
            raise ApiError("400 Bad Request", f"Заполните поле «{label}» для публикации по расписанию.")
        if value:
            details.append(f"{label}: {value}")
    if details and status != "biting":
        raise ApiError("400 Bad Request", "Для отчёта об улове выберите «Клюёт».")
    summary = " · ".join(details)
    return ". ".join(filter(None, (summary, note)))


def json_result(start_response, status, value):
    body = json.dumps(value, ensure_ascii=False).encode()
    start_response(status, [
        ("Content-Type", "application/json; charset=utf-8"),
        ("Cache-Control", "no-store"),
        ("X-Content-Type-Options", "nosniff"),
        ("Content-Length", str(len(body))),
    ])
    return [body]


def webhook_secret():
    return hmac.new(BOT_TOKEN.encode(), b"klev-urala:max-webhook:v1", "sha256").hexdigest()


def valid_bot_contact(contact, user_id):
    if not isinstance(contact, dict):
        return False
    card, signature, profile = (contact.get(field) for field in ("vcf_info", "hash", "max_info"))
    if (not isinstance(profile, dict) or type(profile.get("user_id")) is not int or profile["user_id"] != user_id
            or not isinstance(card, str) or not re.search(r"^TEL(?:;[^:\r\n]+)?:\+?[0-9]{7,15}\r?$", card, re.M | re.I)
            or not isinstance(signature, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", signature)):
        return False
    expected = hmac.new(BOT_TOKEN.encode(), card.encode(), "sha256").hexdigest()
    return hmac.compare_digest(expected, signature.lower())


def select_chat_reply(user_id, value, event_key, timestamp, now):
    callback_id, marker_id, comment_id = value
    prompt = None
    with closing(database()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM welcome_deliveries WHERE event_key = ?", (event_key,)).fetchone():
            return
        parent = conn.execute(
            "SELECT c.display_name, c.text, m.lake FROM comments c JOIN markers m ON m.id = c.marker_id "
            "WHERE c.id = ? AND m.id = ? AND m.expires > ? AND EXISTS ("
            "SELECT 1 FROM comment_message_links l WHERE l.comment_id = c.id AND l.user_id = ?)",
            (comment_id, marker_id, now, user_id),
        ).fetchone()
        if parent:
            selected = conn.execute(
                "INSERT INTO comment_reply_drafts VALUES (?, ?, ?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET comment_id = excluded.comment_id, "
                "selected_at = excluded.selected_at, expires = excluded.expires "
                "WHERE excluded.selected_at >= comment_reply_drafts.selected_at",
                (user_id, comment_id, timestamp, now + 600),
            ).rowcount
            if selected:
                prompt = (f"Ответ на комментарий · {parent['lake']}\n"
                          f"{parent['display_name']}: {parent['text']}\n\n"
                          "Отправь текст следующим сообщением. Для отмены отправь /cancel.")
        conn.execute("INSERT INTO welcome_deliveries VALUES (?, ?)", (event_key, now))
    if prompt:
        try:
            max_chat.send_message(BOT_TOKEN, user_id, prompt)
        except max_chat.MAX_API_ERRORS:
            with closing(database()) as conn, conn:
                conn.execute(
                    "DELETE FROM comment_reply_drafts WHERE user_id = ? AND comment_id = ? AND selected_at = ?",
                    (user_id, comment_id, timestamp),
                )
            prompt = None
    try:
        max_chat.max_request(BOT_TOKEN, "POST", "/answers?" + urlencode({"callback_id": callback_id}),
                             {"notification": "Напиши ответ в чате." if prompt else "Комментарий недоступен."})
    except max_chat.MAX_API_ERRORS:
        print("MAX: нажатие кнопки ответа не подтверждено.", flush=True)


def publish_chat_reply(user_id, value, event_key, timestamp, now):
    quoted_id, message = value
    try:
        with closing(database()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM welcome_deliveries WHERE event_key = ?", (event_key,)).fetchone():
                return
            if quoted_id is None:
                parent = conn.execute(
                    "SELECT c.id, c.marker_id FROM comment_reply_drafts d "
                    "JOIN comments c ON c.id = d.comment_id "
                    "WHERE d.user_id = ? AND d.expires > ? AND d.selected_at <= ?",
                    (user_id, now, timestamp),
                ).fetchone()
            else:
                parent = conn.execute(
                    "SELECT c.id, c.marker_id FROM comment_message_links l "
                    "JOIN comments c ON c.id = l.comment_id WHERE l.message_id = ? AND l.user_id = ?",
                    (quoted_id, user_id),
                ).fetchone()
            if parent is None:
                return
            if legal.missing(conn, user_id) or not conn.execute(
                "SELECT 1 FROM verified_contacts WHERE author = ?", (user_id,),
            ).fetchone():
                raise ApiError("401 Unauthorized", "Сначала нажмите «Старт», примите документы и подтвердите номер.")
            marker = visible_marker(conn, parent["marker_id"], now)
            add_comment(conn, parent["marker_id"], marker, user_id, message, parent["id"], now)
            conn.execute("DELETE FROM comment_reply_drafts WHERE user_id = ? AND selected_at <= ?",
                         (user_id, timestamp))
            conn.execute("INSERT INTO welcome_deliveries VALUES (?, ?)", (event_key, now))
        reply = "Ответ опубликован под меткой на карте."
    except ApiError as exc:
        reply = exc.args[1]
    try:
        max_chat.send_message(BOT_TOKEN, user_id, reply)
    except max_chat.MAX_API_ERRORS:
        print("MAX: подтверждение ответа не отправлено.", flush=True)


def max_webhook(environ, now):
    supplied = environ.get("HTTP_X_MAX_BOT_API_SECRET", "")
    if not BOT_TOKEN or not hmac.compare_digest(supplied.encode(), webhook_secret().encode()):
        raise ApiError("403 Forbidden", "Запрос вебхука отклонён.")
    event = max_chat.chat_event(request_json(environ))
    if event is None:
        return
    user, action, value, timestamp, event_key = event
    user_id = user["user_id"]
    if action == "comment_reply":
        publish_chat_reply(user_id, value, event_key, timestamp, now)
        return
    if action == "select_reply":
        select_chat_reply(user_id, value, event_key, timestamp, now)
        return
    name = " ".join(filter(None, (profile_text(user.get("first_name")), profile_text(user.get("last_name")))))
    with WELCOME_LOCK:
        with closing(database()) as conn, conn:
            if conn.execute("SELECT 1 FROM welcome_deliveries WHERE event_key = ?", (event_key,)).fetchone():
                return
            verified = conn.execute("SELECT 1 FROM verified_contacts WHERE author = ?", (user_id,)).fetchone() is not None
            if action in ("start", "stop"):
                conn.execute(
                    "INSERT INTO bot_users (id, name, joined, event_at, active) VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(id) DO UPDATE SET name = excluded.name, event_at = excluded.event_at, "
                    "joined = CASE WHEN bot_users.joined = 0 THEN excluded.joined ELSE bot_users.joined END, "
                    "active = excluded.active WHERE excluded.event_at >= bot_users.event_at",
                    (user_id, name or "Пользователь MAX", now if action == "start" else 0, timestamp, action == "start"),
                )
                if action == "stop" or not conn.execute("SELECT active FROM bot_users WHERE id = ?", (user_id,)).fetchone()[0]:
                    return
            elif action == "legal":
                document, callback_id = value
                missing = legal.missing(conn, user_id)
                if missing and missing[0] == document:
                    legal.accept(conn, user_id, document, now, "max_chat")
            elif action == "cancel":
                conn.execute("DELETE FROM comment_reply_drafts WHERE user_id = ? AND selected_at <= ?",
                             (user_id, timestamp))
                reply = "Ответ отменён."
            elif action == "revoke":
                conn.execute("DELETE FROM comment_reply_drafts WHERE user_id = ?", (user_id,))
                conn.execute("UPDATE legal_acceptances SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL", (now, user_id))
                conn.execute("DELETE FROM sessions WHERE author = ?", (user_id,))
                conn.execute("UPDATE bot_users SET active = 0, event_at = MAX(event_at, ?) WHERE id = ?", (timestamp, user_id))
                reply = "Согласие отозвано. Вход и рассылка отключены. Карту можно смотреть без входа."
            elif action == "contact":
                if legal.missing(conn, user_id) or not valid_bot_contact(value, user_id):
                    return
                conn.execute("INSERT OR IGNORE INTO verified_contacts VALUES (?, ?)", (user_id, now))
                verified = True
            elif action == "profile":
                if value != "remove" and legal.missing(conn, user_id):
                    reply = "Сначала отправь /start и прими документы."
                elif re.fullmatch(r"https://max\.ru/u/[A-Za-z0-9_-]{1,256}", value) or value == "remove":
                    saved = conn.execute("UPDATE bot_users SET profile_url = ? WHERE id = ?",
                                         ("" if value == "remove" else value, user_id)).rowcount
                    reply = ("Ссылка удалена." if value == "remove" else "Ссылка сохранена для администратора.") if saved else "Сначала запусти бота кнопкой «Старт»."
                else:
                    reply = ("Пришли /profile и свою ссылку вида https://max.ru/u/… . "
                             "Чтобы удалить ссылку, отправь /profile remove.")
            missing = legal.missing(conn, user_id)
        if action == "legal":
            try:
                max_chat.max_request(BOT_TOKEN, "POST", "/answers?" + urlencode({"callback_id": callback_id}), {"notification":"Шаг сохранён."})
            except max_chat.MAX_API_ERRORS:
                pass  # The response below also shows the next step.
        try:
            if action in ("profile", "revoke", "cancel"):
                max_chat.send_message(BOT_TOKEN, user_id, reply)
            elif missing:
                max_chat.send_legal_prompt(BOT_TOKEN, user_id, missing[0])
            else:
                max_chat.send_welcome(BOT_TOKEN, user_id, verified, confirmed=action == "contact")
        except max_chat.MAX_API_ERRORS as exc:
            detail = str(exc) if isinstance(exc, max_chat.MaxApiError) else type(exc).__name__
            print(f"MAX: сообщение бота не отправлено ({detail}).", flush=True)
            raise ApiError("503 Service Unavailable", "MAX временно недоступен.") from None
        with closing(database()) as conn, conn:
            conn.execute("DELETE FROM welcome_deliveries WHERE sent_at < ?", (now - 86400,))
            conn.execute("INSERT OR IGNORE INTO welcome_deliveries VALUES (?, ?)", (event_key, now))


def require_admin(conn, environ, now):
    if str(session_author(conn, environ, now)) not in ADMIN_IDS:
        raise ApiError("403 Forbidden", "Этот раздел доступен администратору.")


def visible_marker(conn, marker_id, now):
    marker = conn.execute(
        "SELECT author, lat, lon, expires FROM markers WHERE id = ? AND expires > ?", (marker_id, now),
    ).fetchone()
    if marker is None or lake_at(marker["lat"], marker["lon"]) is None:
        raise ApiError("404 Not Found", "Метка уже недоступна.")
    return marker


def marker_comments(conn, environ, method, marker_id, now):
    marker = visible_marker(conn, marker_id, now)
    if method == "GET":
        raw_before = parse_qs(environ.get("QUERY_STRING", "")).get("before", [""])[0]
        if raw_before and not re.fullmatch(r"[1-9][0-9]{0,17}", raw_before):
            raise ApiError("400 Bad Request", "Некорректная страница комментариев.")
        before = int(raw_before) if raw_before else 2**63 - 1
        rows = conn.execute("""
            SELECT c.id, c.display_name, c.text, c.created, c.reply_to,
                   p.display_name AS reply_name, substr(p.text, 1, 100) AS reply_text
            FROM comments c LEFT JOIN comments p ON p.id = c.reply_to
            WHERE c.marker_id = ? AND c.id < ? ORDER BY c.id DESC LIMIT 51
        """, (marker_id, before)).fetchall()
        return "200 OK", {"comments": [dict(row) for row in reversed(rows[:50])],
                          "more": len(rows) > 50, "expires": marker["expires"]}
    author = session_author(conn, environ, now)
    data = request_json(environ)
    posted = add_comment(conn, marker_id, marker, author, data.get("text"), data.get("reply_to"), now)
    return "201 Created", {"comment": posted}


def add_comment(conn, marker_id, marker, author, message, reply, now):
    if not isinstance(message, str) or not 1 <= len(message.strip()) <= 500:
        raise ApiError("400 Bad Request", "Введите комментарий от 1 до 500 символов.")
    try:
        message = message.strip()
        message.encode("utf-8")
    except UnicodeError:
        raise ApiError("400 Bad Request", "В комментарии есть некорректные символы.") from None
    parent = None
    if reply is not None:
        if type(reply) is not int or not 0 < reply < 2**63:
            raise ApiError("400 Bad Request", "Комментарий для ответа не найден.")
        parent = conn.execute(
            "SELECT author, display_name, substr(text, 1, 100) AS text "
            "FROM comments WHERE marker_id = ? AND id = ?", (marker_id, reply),
        ).fetchone()
        if parent is None:
            raise ApiError("400 Bad Request", "Комментарий для ответа не найден.")
    record_presence(conn, author, now)
    recent = conn.execute("SELECT COUNT(*) FROM comments WHERE author = ? AND created > ?",
                          (author, now - 60)).fetchone()[0]
    if recent >= 8:
        raise ApiError("429 Too Many Requests", "Подождите немного, прежде чем отправить ещё один комментарий.")
    name = conn.execute("SELECT name FROM users WHERE id = ?", (author,)).fetchone()[0]
    display_name = name.split(maxsplit=1)[0] if name != "Пользователь MAX" else "Рыбак"
    cursor = conn.execute("INSERT INTO comments (marker_id, author, display_name, text, reply_to, created) "
                          "VALUES (?, ?, ?, ?, ?, ?)", (marker_id, author, display_name, message, reply, now))
    recipient = parent["author"] if parent else marker["author"]
    if recipient and recipient != author:
        conn.execute("INSERT INTO comment_notifications (comment_id, user_id) VALUES (?, ?)",
                     (cursor.lastrowid, recipient))
    return {
        "id": cursor.lastrowid, "display_name": display_name, "text": message, "created": now,
        "reply_to": reply, "reply_name": parent["display_name"] if parent else None,
        "reply_text": parent["text"] if parent else None,
    }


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
    if path[1:] in legal.TITLES and method == "GET":
        body = legal.page(path[1:])
        start_response("200 OK", [
            ("Content-Type", "text/html; charset=utf-8"),
            ("Cache-Control", "no-store"),
            ("Content-Length", str(len(body))),
            ("X-Content-Type-Options", "nosniff"),
        ])
        return [body]
    if path in ("/assets/klev-urala-icon.png", "/assets/fermer-uelgi.webp", "/assets/fermer-uelgi.png") and method == "GET":
        body = (ROOT / path[1:]).read_bytes()
        content_type = "image/webp" if path.endswith(".webp") else "image/png"
        start_response("200 OK", [
            ("Content-Type", content_type),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "public, max-age=86400"),
            ("X-Content-Type-Options", "nosniff"),
        ])
        return [body]
    map_asset = re.fullmatch(r"/map/([a-z]+)\.json", path)
    if method == "GET" and map_asset and map_asset[1] in MAP_FILES:
        body = MAP_FILES[map_asset[1]].read_bytes()
        headers = [("Content-Type", "application/json"), ("Cache-Control", "public, max-age=3600"),
                   ("Vary", "Accept-Encoding"), ("X-Content-Type-Options", "nosniff")]
        if "gzip" in environ.get("HTTP_ACCEPT_ENCODING", ""):
            headers.append(("Content-Encoding", "gzip"))
        else:
            body = gzip.decompress(body)
        start_response("200 OK", headers + [("Content-Length", str(len(body)))])
        return [body]

    try:
        now = int(time.time())
        if path == "/open-in-max" and method == "GET":
            target = max_chat.bot_link(BOT_TOKEN) + "?start=map"
            start_response("302 Found", [("Location", target), ("Cache-Control", "no-store")])
            return [b""]

        if path == max_chat.WEBHOOK_PATH and method == "POST":
            max_webhook(environ, now)
            return json_result(start_response, "200 OK", {"ok": True})

        if path == "/api/auth" and method == "POST":
            data = request_json(environ)
            raw = data.get("initData")
            if not isinstance(raw, str):
                raise ApiError("400 Bad Request", "Вход доступен через MAX.")
            author, name, username = validate_max(raw, now)
            token = secrets.token_urlsafe(32)
            with closing(database()) as conn, conn:
                missing = legal.missing(conn, author)
                decisions = data.get("legal")
                if isinstance(decisions, dict) and decisions.get("version") == legal.VERSION:
                    for document in missing:
                        if decisions.get(document) is True:
                            legal.accept(conn, author, document, now, "mini_app")
                    missing = legal.missing(conn, author)
                if missing:
                    return json_result(start_response, "200 OK", {"legalRequired": missing, "legalVersion": legal.VERSION})
                contact_verified = conn.execute("SELECT 1 FROM verified_contacts WHERE author = ?", (author,)).fetchone()
                if contact_verified is None:
                    if "contact" not in data:
                        return json_result(start_response, "200 OK", {"contactRequired": True})
                    verify_contact(data["contact"], author, now)
                    conn.execute("INSERT OR IGNORE INTO verified_contacts VALUES (?, ?)", (author, now))
                conn.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
                conn.execute("INSERT INTO sessions VALUES (?, ?, ?)",
                             (hashlib.sha256(token.encode()).hexdigest(), author, now + SESSION_LIFETIME))
                conn.execute(
                    "INSERT INTO users VALUES (?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                    "name = excluded.name, username = excluded.username, "
                    "last_seen = MAX(users.last_seen, excluded.last_seen)",
                    (author, name, username, now, now),
                )
            return json_result(start_response, "200 OK", {"token": token, "admin": str(author) in ADMIN_IDS})

        if path == "/api/presence" and method == "POST":
            with closing(database()) as conn, conn:
                record_presence(conn, session_author(conn, environ, now), now)
            return json_result(start_response, "200 OK", {"ok": True})

        if path == "/api/admin/stats" and method == "GET":
            with closing(database()) as conn, conn:
                require_admin(conn, environ, now)
                cutoff = now - ONLINE_WINDOW
                total = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
                online = conn.execute("SELECT COUNT(*) FROM users WHERE last_seen > ?", (cutoff,)).fetchone()[0]
                subscribers = conn.execute("SELECT COUNT(*) FROM bot_users WHERE active = 1").fetchone()[0]
                result = {"total": total, "online": online, "subscribers": subscribers, "news": news.latest(conn)}
            return json_result(start_response, "200 OK", result)

        if path == "/api/admin/users" and method == "GET":
            before = parse_qs(environ.get("QUERY_STRING", "")).get("before", [""])[0]
            if before and (not re.fullmatch(r"[1-9][0-9]{0,18}", before) or int(before) >= 2**63):
                raise ApiError("400 Bad Request", "Некорректная страница пользователей.")
            with closing(database()) as conn, conn:
                require_admin(conn, environ, now)
                rows = conn.execute(
                    "WITH members AS (SELECT id FROM bot_users WHERE joined > 0 UNION SELECT id FROM users) "
                    "SELECT CAST(m.id AS TEXT) AS id, COALESCE(b.name, u.name) AS name, "
                    "COALESCE(NULLIF(b.joined, 0), u.joined) AS joined, b.active, COALESCE(b.profile_url, '') AS profile_url, "
                    "v.author IS NOT NULL AS verified, COALESCE(u.last_seen > ?, 0) AS online "
                    "FROM members m LEFT JOIN bot_users b ON b.id = m.id "
                    "LEFT JOIN users u ON u.id = m.id LEFT JOIN verified_contacts v ON v.author = m.id "
                    "WHERE (? IS NULL OR m.id < ?) ORDER BY m.id DESC LIMIT 51",
                    (now - ONLINE_WINDOW, int(before) if before else None, int(before) if before else None),
                ).fetchall()
            return json_result(start_response, "200 OK", {
                "users": [dict(row) for row in rows[:50]], "next": rows[49]["id"] if len(rows) > 50 else None,
            })

        if path == "/api/admin/news" and method == "POST":
            with closing(database()) as conn, conn:
                require_admin(conn, environ, now)
                try:
                    result = news.enqueue(conn, request_json(environ, news.REQUEST_LIMIT), now)
                except ValueError as exc:
                    raise ApiError("400 Bad Request", str(exc)) from None
            return json_result(start_response, "202 Accepted", result)

        thread = re.fullmatch(r"/api/markers/([1-9][0-9]{0,17})/comments", path)
        if thread and method in ("GET", "POST"):
            with closing(database()) as conn, conn:
                if method == "POST":
                    conn.execute("BEGIN IMMEDIATE")
                else:
                    refresh_marker_discussions(conn, now)
                status, result = marker_comments(conn, environ, method, int(thread[1]), now)
            return json_result(start_response, status, result)

        if path == "/api/markers" and method in ("GET", "POST"):
            with closing(database()) as conn, conn:
                if method == "GET":
                    region = parse_qs(environ.get("QUERY_STRING", "")).get("region", [DEFAULT_REGION])[0]
                    if region not in MAP_FILES:
                        raise ApiError("400 Bad Request", "Выберите область на карте.")
                    refresh_marker_discussions(conn, now)
                    west, south, east, north = map_data(region)["bounds"]
                    rows = conn.execute(
                        "SELECT id, lat, lon, lake, status, note, expires, "
                        "(SELECT COUNT(*) FROM comments WHERE marker_id = markers.id) AS comment_count FROM markers "
                        "WHERE expires > ? AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ? "
                        "AND status IN ('biting', 'quiet') "
                        "AND (author <> 0 OR NOT EXISTS (SELECT 1 FROM markers newer "
                        "WHERE newer.author = 0 AND newer.lat = markers.lat AND newer.lon = markers.lon "
                        "AND newer.id > markers.id AND newer.expires > ?)) "
                        "ORDER BY expires DESC, id DESC",
                        (now, south, north, west, east, now),
                    ).fetchall()
                    result = {
                        "markers": [dict(row) for row in rows if lake_at(row["lat"], row["lon"], region)],
                        "now": now,
                    }
                else:
                    conn.execute("BEGIN IMMEDIATE")
                    author = session_author(conn, environ, now)
                    data = request_json(environ)
                    lat, lon, lake, status, note = marker_fields(data)
                    scheduled = data.get("scheduled") is True
                    if scheduled:
                        require_admin(conn, environ, now)
                    note = catch_note(data, note, scheduled, status)
                    fields = (lat, lon, lake, status, note)
                    record_presence(conn, author, now)
                    if scheduled:
                        region = data.get("region", DEFAULT_REGION)
                        water_id = lake_at(lat, lon, region)[0]
                        conn.execute(
                            "INSERT INTO scheduled_catches (author, region, water_id, lat, lon, lake, status, note) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (author, region, water_id, *fields),
                        )
                        result = {"scheduled": True}
                    else:
                        marker_id = next(iter(allocate_marker_ids(conn, 1)))
                        conn.execute("DELETE FROM markers WHERE expires <= ? AND author <> 0", (now,))
                        conn.execute(
                            "INSERT INTO markers (id, lat, lon, lake, status, note, author, expires) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (marker_id, *fields, author, now + LIFETIME),
                        )
                        result = {"id": marker_id, "expires": now + LIFETIME, "comment_count": 0, "note": note}
            return json_result(start_response, "200 OK" if method == "GET" else "201 Created", result)

        raise ApiError("404 Not Found", "Страница не найдена.")
    except ApiError as exc:
        status, message = exc.args
        return json_result(start_response, status, {"error": message})


if __name__ == "__main__":
    try:
        public_url = max_chat.app_url()
    except ValueError as exc:
        public_url = None
        print(f"MAX: {exc}", flush=True)
    if sys.argv[1:] == ["--register-max-webhook"]:
        if not (public_url and BOT_TOKEN):
            raise SystemExit("Задайте MAX_BOT_TOKEN и MAX_APP_URL или DOMAIN.")
        registered = max_chat.register_webhook(public_url, BOT_TOKEN, webhook_secret())
        raise SystemExit(0 if registered else 1)
    if sys.argv[1:] == ["--news-worker"]:
        if not BOT_TOKEN:
            raise SystemExit("Задайте MAX_BOT_TOKEN.")
        news.run(database, BOT_TOKEN)
    configured_port = os.environ.get("PORT")
    host = "0.0.0.0" if configured_port else "127.0.0.1"
    with make_server(host, int(configured_port or "8000"), application) as server:
        print(f"http://{host}:{server.server_port}", flush=True)
        if BOT_TOKEN:
            Thread(target=news.run, args=(database, BOT_TOKEN), daemon=True).start()
        if public_url and BOT_TOKEN:
            Thread(target=max_chat.register_webhook, args=(public_url, BOT_TOKEN, webhook_secret()), daemon=True).start()
        elif not BOT_TOKEN:
            print("MAX: для приветствия задайте токен бота в MAX_BOT_TOKEN.", flush=True)
        else:
            print("MAX: для приветствия задайте HTTPS-адрес приложения в MAX_APP_URL.", flush=True)
        Thread(target=run_marker_discussions, daemon=True).start()
        server.serve_forever()
