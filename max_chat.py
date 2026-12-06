"""Receive MAX chat events and send the fishing app's welcome message."""
import http.client
import json
import os
import re
import ssl
import time
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlencode, urlsplit

API_HOST = "platform-api2.max.ru"
WEBHOOK_PATH = "/api/max/webhook"
DEFAULT_BOT_USERNAME = "se14080601_1_bot"
# Official Russian Trusted Root CA. Trust it only for this MAX API connection.
MAX_ROOT_CA = Path(__file__).with_name("certs") / "russian_trusted_root_ca.pem"
WELCOME = (
    "Привет! Это «Клёв Урала» 🎣\n\n"
    "Здесь рыбаки делятся свежими отметками с озёр Челябинской области. "
    "Заходи посмотреть, где клюёт, и спросить, на что берёт.\n\n"
    "Нажми «Открыть карту». Смотреть можно сразу. "
    "Чтобы ставить метки и писать комментарии, при первом входе нажми "
    "«Поделиться номером» и подтверди передачу в MAX."
)


class MaxApiError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


MAX_API_ERRORS = (MaxApiError, OSError, ValueError, http.client.HTTPException)


def app_url():
    url = os.environ.get("MAX_APP_URL", "").strip()
    if not url:
        domain = os.environ.get("DOMAIN", "").strip()
        url = domain if domain.startswith("https://") else f"https://{domain}" if domain else ""
    if not url:
        return None
    parts = urlsplit(url)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.query or parts.fragment or parts.path not in ("", "/")):
        raise ValueError("MAX_APP_URL должен быть HTTPS-адресом приложения без пути.")
    return url.rstrip("/")


def max_request(bot_token, method, path, payload=None):
    context = ssl.create_default_context()
    context.load_verify_locations(cafile=MAX_ROOT_CA)
    ca_file = os.environ.get("MAX_CA_CERT_FILE")
    if ca_file:
        context.load_verify_locations(cafile=ca_file)
    conn = http.client.HTTPSConnection(API_HOST, timeout=7, context=context)
    try:
        headers = {"Authorization": bot_token, "Accept": "application/json"}
        body = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode()
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        if response.status >= 300:
            raise MaxApiError(f"MAX API HTTP {response.status}", response.status)
        data = json.loads(response.read(256 * 1024))
        if not isinstance(data, dict) or data.get("success") is False:
            raise MaxApiError("MAX API отклонил запрос.")
        return data
    finally:
        conn.close()


def register_webhook(app_url_value, bot_token, secret):
    for delay in (0, 10, 30, 60):
        time.sleep(delay)
        try:
            max_request(bot_token, "POST", "/subscriptions", {
                "url": app_url_value + WEBHOOK_PATH,
                "update_types": ["bot_started", "message_created"],
                "secret": secret,
            })
            print("MAX: вебхук приветствия подключён.", flush=True)
            return True
        except MAX_API_ERRORS as exc:
            detail = str(exc) if isinstance(exc, MaxApiError) else type(exc).__name__
            print(f"MAX: не удалось подключить вебхук ({detail}).", flush=True)
            if isinstance(exc, MaxApiError) and exc.status in (401, 403):
                break
    return False


@lru_cache(maxsize=1)
def bot_profile(bot_token):
    return max_request(bot_token, "GET", "/me")


def mini_app_link(bot_token):
    username = os.environ.get("MAX_BOT_USERNAME", "").strip()
    if not username and bot_token:
        try:
            username = bot_profile(bot_token).get("username")
        except MAX_API_ERRORS:
            pass
    username = username.removeprefix("@") if isinstance(username, str) else ""
    if not re.fullmatch(r"[A-Za-z0-9_]{1,64}", username):
        username = DEFAULT_BOT_USERNAME
    return f"https://max.ru/{username}?startapp"


def welcome_event(update):
    event = update.get("update_type")
    timestamp = update.get("timestamp")
    if event == "bot_started":
        user = update.get("user")
        identifier = user.get("user_id") if isinstance(user, dict) else None
        key = f"start:{identifier}:{timestamp}"
    elif event == "message_created":
        message = update.get("message")
        if not isinstance(message, dict):
            return None
        sender, target, body = (message.get(k) for k in ("sender", "recipient", "body"))
        if not all(isinstance(item, dict) for item in (sender, target, body)):
            return None
        if sender.get("is_bot") or target.get("chat_type") != "dialog":
            return None
        command = body.get("text")
        if not isinstance(command, str) or not command.strip():
            return None
        if command.strip().split()[0].split("@", 1)[0].lower() != "/start":
            return None
        identifier = sender.get("user_id")
        key = f"message:{body.get('mid') or str(identifier) + ':' + str(timestamp)}"
    else:
        return None
    if type(identifier) is not int or identifier <= 0 or type(timestamp) is not int:
        return None
    return identifier, key


def send_welcome(bot_token, user_id):
    query = urlencode({"user_id": user_id})
    path = "/messages?" + query
    try:
        identifier = bot_profile(bot_token).get("user_id")
        if type(identifier) is not int or identifier <= 0:
            raise MaxApiError("MAX не вернул ID бота.")
    except MAX_API_ERRORS:
        identifier = None
    if identifier is not None:
        keyboard = {"type": "inline_keyboard", "payload": {"buttons": [[{
            "type": "open_app", "text": "Открыть карту", "contact_id": identifier,
        }]]}}
        try:
            max_request(bot_token, "POST", path, {"text": WELCOME, "attachments": [keyboard]})
            return
        except MaxApiError as exc:
            if exc.status not in (400, 404, 422):
                raise
    message = WELCOME.replace("«Открыть карту»", "ссылку на карту ниже")
    link = mini_app_link(bot_token)
    max_request(bot_token, "POST", path, {"text": f"{message}\n\n{link}"})
