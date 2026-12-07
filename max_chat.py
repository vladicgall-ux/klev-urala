"""Receive MAX chat events and send the fishing app's welcome message."""
import http.client
import json
import os
import re
import secrets
import ssl
import time
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import legal

API_HOST = "platform-api2.max.ru"
WEBHOOK_PATH = "/api/max/webhook"
DEFAULT_BOT_USERNAME = "se14080601_1_bot"
# Official Russian Trusted Root CA. Trust it only for this MAX API connection.
MAX_ROOT_CA = Path(__file__).with_name("certs") / "russian_trusted_root_ca.pem"
WELCOME = (
    "Привет! Это «Клёв Урала» 🎣\n\n"
    "Здесь рыбаки делятся свежими отметками с озёр Челябинской и Свердловской областей. "
    "Заходи посмотреть, где клюёт, и спросить, на что берёт.\n\n"
    "Бот присылает новости «Клёва Урала». Остановить их можно в меню чата MAX."
)


class MaxApiError(Exception):
    def __init__(self, message, status=None, code=None):
        super().__init__(message)
        self.status = status
        self.code = code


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


def tls_context():
    context = ssl.create_default_context()
    context.load_verify_locations(cafile=MAX_ROOT_CA)
    ca_file = os.environ.get("MAX_CA_CERT_FILE")
    if ca_file:
        context.load_verify_locations(cafile=ca_file)
    return context


def max_request(bot_token, method, path, payload=None):
    conn = http.client.HTTPSConnection(API_HOST, timeout=7, context=tls_context())
    try:
        headers = {"Authorization": bot_token, "Accept": "application/json"}
        body = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode()
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        raw = response.read(256 * 1024)
        if response.status >= 300:
            try:
                code = json.loads(raw).get("code")
            except (ValueError, AttributeError):
                code = None
            raise MaxApiError(f"MAX API HTTP {response.status}", response.status, code)
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("success") is False:
            raise MaxApiError("MAX API отклонил запрос.", code=data.get("code") if isinstance(data, dict) else None)
        return data
    finally:
        conn.close()


def register_webhook(app_url_value, bot_token, secret):
    for delay in (0, 10, 30, 60):
        time.sleep(delay)
        try:
            max_request(bot_token, "POST", "/subscriptions", {
                "url": app_url_value + WEBHOOK_PATH,
                "update_types": ["bot_started", "bot_stopped", "message_created", "message_callback"],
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


def bot_link(bot_token):
    username = os.environ.get("MAX_BOT_USERNAME", "").strip()
    if not username and bot_token:
        try:
            username = bot_profile(bot_token).get("username")
        except MAX_API_ERRORS:
            pass
    username = username.removeprefix("@") if isinstance(username, str) else ""
    if not re.fullmatch(r"[A-Za-z0-9_]{1,64}", username):
        username = DEFAULT_BOT_USERNAME
    return f"https://max.ru/{username}"



def chat_event(update):
    event = update.get("update_type")
    timestamp = update.get("timestamp")
    value = None
    if event in ("bot_started", "bot_stopped"):
        user = update.get("user")
        action = "start" if event == "bot_started" else "stop"
        message_id = None
    elif event == "message_callback":
        callback = update.get("callback")
        if not isinstance(callback, dict):
            return None
        user, payload, message_id = (callback.get(key) for key in ("user", "payload", "callback_id"))
        if not isinstance(payload, str) or not isinstance(message_id, str) or not message_id:
            return None
        if payload in {f"legal:{document}:{legal.VERSION}" for document in legal.DOCUMENTS}:
            action, value = "legal", (payload.split(":")[1], message_id)
        elif match := re.fullmatch(r"reply:([1-9][0-9]{0,17}):([1-9][0-9]{0,17})", payload):
            action, value = "select_reply", (message_id, int(match[1]), int(match[2]))
        else:
            return None
    elif event == "message_created":
        message = update.get("message")
        if not isinstance(message, dict):
            return None
        user, target, body = (message.get(k) for k in ("sender", "recipient", "body"))
        if not all(isinstance(item, dict) for item in (user, target, body)):
            return None
        if target.get("chat_type") != "dialog":
            return None
        message_id = body.get("mid")
        attachments = body.get("attachments")
        contact = next((item.get("payload") for item in attachments
                        if isinstance(item, dict) and item.get("type") == "contact"), None) if isinstance(attachments, list) else None
        command = body.get("text")
        link = message.get("link")
        linked_body = link.get("message") if isinstance(link, dict) and link.get("type") == "reply" else None
        quoted_id = linked_body.get("mid") if isinstance(linked_body, dict) else None
        if contact is not None:
            action, value = "contact", contact
        elif isinstance(command, str) and command.strip():
            args = command.strip().split(maxsplit=1)
            action = args[0].split("@", 1)[0].lower().removeprefix("/")
            if args[0].startswith("/") and action in ("start", "profile", "revoke", "cancel"):
                value = args[1] if len(args) == 2 else ""
            elif isinstance(quoted_id, str) and quoted_id and isinstance(message_id, str) and message_id:
                action, value = "comment_reply", (quoted_id, command)
            elif link is None and not args[0].startswith("/") and isinstance(message_id, str) and message_id:
                action, value = "comment_reply", (None, command)
            else:
                return None
        else:
            return None
    else:
        return None
    if not isinstance(user, dict) or user.get("is_bot"):
        return None
    identifier = user.get("user_id")
    if type(identifier) is not int or not 0 < identifier < 2**63 or type(timestamp) is not int or not 0 < timestamp < 2**63:
        return None
    key = f"{action}:{identifier}:{message_id or timestamp}"
    return user, action, value, timestamp, key


def send_message(bot_token, user_id, message, attachments=()):
    payload = {"text": message}
    if attachments:
        payload["attachments"] = list(attachments)
    return max_request(bot_token, "POST", "/messages?" + urlencode({"user_id": user_id}), payload)


def send_legal_prompt(bot_token, user_id, document):
    public_url = app_url()
    if not public_url:
        send_message(bot_token, user_id, f"Открой карту, чтобы прочитать и принять документы: {bot_link(bot_token)}?startapp")
        return
    if document == "terms":
        message = WELCOME + "\n\nПрочитай пользовательское соглашение и подтверди, что принимаешь его."
        links = [("Соглашение", "/terms")]
        label = "Принимаю условия"
    else:
        message = "Ознакомься с политикой обработки данных и отдельно прочитай согласие."
        links = [("Политика", "/privacy"), ("Текст согласия", "/consent")]
        label = "Даю согласие"
    rows = [[{"type": "link", "text": name, "url": public_url + path} for name, path in links]]
    rows.append([{"type": "callback", "text": label, "payload": f"legal:{document}:{legal.VERSION}"}])
    send_message(bot_token, user_id, message, [{"type": "inline_keyboard", "payload": {"buttons": rows}}])


def send_welcome(bot_token, user_id, verified, confirmed=False):
    if not verified:
        send_message(bot_token, user_id, WELCOME + (
            "\n\nНажми «Поделиться номером», чтобы подтвердить аккаунт и открыть карту."
        ), [{"type": "inline_keyboard", "payload": {"buttons": [[{
            "type": "request_contact", "text": "Поделиться номером",
        }]]}}])
        return
    message = "Номер подтверждён. Теперь можно ставить метки и писать комментарии." if confirmed else WELCOME
    message += "\n\nЧтобы администратор мог открыть твой профиль, можешь отправить /profile и ссылку на профиль MAX."
    link = bot_link(bot_token)
    keyboard = {"type": "inline_keyboard", "payload": {"buttons": [[{
        "type": "open_app", "text": "Открыть карту", "web_app": link,
    }]]}}
    try:
        send_message(bot_token, user_id, message, [keyboard])
    except MaxApiError as exc:
        if exc.status not in (400, 404, 422):
            raise
        send_message(bot_token, user_id, f"{message}\n\n{link}?startapp")


UPLOAD_HOSTS = {"fu.oneme.ru", "omu.okcdn.ru"}


def upload_file(bot_token, filename, content):
    upload = max_request(bot_token, "POST", "/uploads?type=file")
    target = upload.get("url")
    boundary = secrets.token_hex(24)
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="data"; filename="{filename}"\r\n'
            'Content-Type: application/octet-stream\r\n\r\n').encode() + content + f"\r\n--{boundary}--\r\n".encode()
    for _ in range(3):
        parts = urlsplit(target if isinstance(target, str) else "")
        if (parts.scheme != "https" or parts.hostname not in UPLOAD_HOSTS
                or parts.username is not None or parts.port not in (None, 443) or parts.fragment):
            raise MaxApiError("MAX вернул неподдерживаемый адрес загрузки.")
        conn = http.client.HTTPSConnection(parts.hostname, timeout=20, context=tls_context())
        try:
            path = parts.path + ("?" + parts.query if parts.query else "")
            conn.request("POST", path, body=body, headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
            response = conn.getresponse()
            if response.status in (307, 308):
                target = response.getheader("Location")
                continue
            if response.status != 200:
                raise MaxApiError(f"MAX: загрузка файла HTTP {response.status}.", response.status)
            data = json.loads(response.read(256 * 1024))
            token = data.get("token") if isinstance(data, dict) else None
            if isinstance(token, str) and token:
                return {"type": "file", "payload": {"token": token}}
            raise MaxApiError("MAX не вернул токен файла.")
        finally:
            conn.close()
    raise MaxApiError("MAX не завершил загрузку файла.")
