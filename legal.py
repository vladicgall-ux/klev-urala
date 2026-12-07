"""Public documents and versioned acceptance for the map and MAX bot."""
from html import escape
import os
from urllib.parse import urlsplit

VERSION = "2026-12-07"
DOCUMENTS = ("terms", "consent")
DEFAULT_OPERATOR = "ИП Галлямов Владислав Вадимович"
DEFAULT_CONTACT_URL = "mailto:vladicgall@gmail.com"
SCHEMA = """
CREATE TABLE IF NOT EXISTS legal_acceptances (
    user_id INTEGER NOT NULL, document TEXT NOT NULL, version TEXT NOT NULL,
    accepted_at INTEGER NOT NULL, source TEXT NOT NULL, revoked_at INTEGER,
    PRIMARY KEY (user_id, document, version)
);
"""

TITLES = {
    "terms": "Пользовательское соглашение",
    "privacy": "Политика обработки персональных данных",
    "consent": "Согласие на обработку персональных данных",
}
SECTIONS = {
    "terms": (
        ("О проекте", "«Клёв Урала» — карта рыбалки в Челябинской и Свердловской областях. Основатель — Галлямов Владислав Вадимович. Проект стоянки «Фермер», «Фермер Уелги»."),
        ("Доступ", "Карта доступна без входа. Для публикации меток и комментариев нужен аккаунт MAX, принятие соглашения и подтверждение номера."),
        ("Метки и комментарии", "Метки показываются на карте пять часов. Комментарии и координаты меток видны другим посетителям. Публикуйте сведения о рыбалке, соблюдайте права других людей. Не публикуйте чужие персональные данные, спам или оскорбления."),
        ("Информация на карте", "Отчёты добавляют сами рыбаки. По отметке о клёве нельзя судить о состоянии льда, безопасности маршрута или разрешении на рыбалку."),
        ("Новости", "Запустившие бота могут получать сообщения о работе проекта. Чтобы прекратить рассылку, остановите бота в MAX. Просмотр публичной карты остаётся доступным."),
    ),
    "privacy": (
        ("Какие данные обрабатываются", "Приложение получает идентификатор MAX и доступное имя. Оно хранит факт и время подтверждения номера, отметки о принятии документов, данные сессии, время активности, опубликованные метки и комментарии. Номер из MAX используется при проверке и не сохраняется в базе приложения. Ссылка на личный профиль отображается в админке, если пользователь отправил её боту сам."),
        ("Для чего", "Данные нужны для входа, проверки аккаунта, работы карты и комментариев, распределения прав доступа и доставки сообщений о проекте. Ссылка на профиль нужна, чтобы администратор мог связаться с пользователем в MAX."),
        ("Геолокация и публикации", "Приложение запрашивает геолокацию устройства, когда она нужна для выбранного действия. Публичными становятся только координаты опубликованной метки, её текст, статус и комментарии. В обсуждении может быть видно имя автора комментария."),
        ("Доступ и хранение", "Приложение работает на BotHost, сообщения и вход обслуживает MAX. Доступ к данным администрирования ограничен. Метка перестаёт быть доступной спустя пять часов. Факт принятия документов и записи аккаунта остаются для работы сервиса и учёта согласий."),
        ("Обработка и защита", "Сведения обрабатываются автоматически при работе приложения. Разграничение доступа проверяется на сервере. Токены сессий хранятся в виде хешей, а публичные ответы карты не содержат номера телефона или MAX ID авторов."),
        ("Права пользователя", "Можно запросить сведения о своих данных, их исправление, блокирование или удаление. Для подтверждения личности проект может запросить сведения, достаточные для проверки принадлежности аккаунта."),
        ("Отзыв и обращения", "Чтобы отозвать согласие в боте, отправьте /revoke. Это прекращает авторизованный доступ и рассылку на стороне приложения. Вопросы об обработке данных направляйте по контакту проекта ниже."),
    ),
    "consent": (
        ("На что даётся согласие", "Я разрешаю обрабатывать данные моего аккаунта MAX для регистрации и работы «Клёва Урала»: ID, имя, номер на время проверки, факт подтверждения и данные активности. Если я передаю ссылку на профиль или публикую метку или комментарий, согласие касается также этих сведений."),
        ("Цель и действия с данными", "Данные используются для проверки аккаунта, управления доступом, публикации моих меток и комментариев и доставки сообщений о проекте. Приложение получает, проверяет, использует и хранит необходимые сведения. Номер телефона в базу не записывается."),
        ("Действие согласия", "Согласие действует, пока используется аккаунт проекта или до отзыва. Отозвать его можно командой /revoke в боте MAX. Карту можно смотреть без согласия и входа."),
    ),
}


def missing(conn, user_id):
    rows = conn.execute(
        "SELECT document FROM legal_acceptances WHERE user_id = ? AND version = ? AND revoked_at IS NULL",
        (user_id, VERSION),
    )
    accepted = {row[0] for row in rows}
    return [document for document in DOCUMENTS if document not in accepted]


def accept(conn, user_id, document, timestamp, source):
    conn.execute(
        "INSERT INTO legal_acceptances VALUES (?, ?, ?, ?, ?, NULL) "
        "ON CONFLICT(user_id, document, version) DO UPDATE SET "
        "accepted_at = excluded.accepted_at, source = excluded.source, revoked_at = NULL "
        "WHERE legal_acceptances.revoked_at IS NOT NULL",
        (user_id, document, VERSION, timestamp, source),
    )


def page(document):
    contact = os.environ.get("PRIVACY_CONTACT_URL", "").strip() or DEFAULT_CONTACT_URL
    operator = os.environ.get("PRIVACY_OPERATOR", "").strip() or DEFAULT_OPERATOR
    paragraphs = "".join(f"<h2>{escape(title)}</h2><p>{escape(body)}</p>" for title, body in SECTIONS[document])
    if document in ("privacy", "consent"):
        operator_line = f"<p>Оператор персональных данных — {escape(operator)}.</p>"
        paragraphs = "<p>Основатель проекта «Клёв Урала» — Галлямов Владислав Вадимович.</p>" + operator_line + paragraphs
        try:
            url = urlsplit(contact)
            if (url.scheme == "https" and url.hostname and url.username is None) or (url.scheme == "mailto" and "@" in url.path):
                label = url.path if url.scheme == "mailto" else "Связаться с проектом по вопросам данных"
                paragraphs += f'<p>Контакт по вопросам данных: <a href="{escape(contact, quote=True)}">{escape(label)}</a></p>'
            else:
                paragraphs += "<p>Контакт для обращений пока не указан.</p>"
        except ValueError:
            paragraphs += "<p>Контакт для обращений пока не указан.</p>"
    title = TITLES[document]
    return (f'<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{title} — Клёв Урала</title><style>body{{margin:0;background:#f4f4eb;color:#172e31;font:16px/1.6 system-ui}}'
            'main{max-width:720px;margin:auto;padding:24px}h1{line-height:1.12}h2{font-size:1.16rem;margin-top:1.65rem;line-height:1.3}'
            'a{color:#224d43}img{border-radius:50%;display:block;margin-bottom:12px}</style>'
            '<main><img src="/assets/fermer-uelgi.webp" alt="Фермер Уелги" width="56" height="56">'
            f'<a href="/">К карте «Клёв Урала»</a><h1>{title}</h1><p>Редакция от 7 декабря 2026 г.</p>{paragraphs}'
            '<p><a href="/terms">Соглашение</a> · <a href="/privacy">Политика</a> · <a href="/consent">Согласие</a></p></main></html>').encode()
