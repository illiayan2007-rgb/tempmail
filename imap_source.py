"""IMAP-источник: свой домен (catch-all) и plus-alias на одном ящике.

Почта для любого адреса домена приходит в один реальный ящик (форвард от
Cloudflare Email Routing), а мы разбираем настоящего получателя из заголовков.
"""
import email
import email.utils
import imaplib
import json
import re
import time
from email import policy

ADDR_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
# порядок важен: сначала явные «кому доставлено», потом обычный To
RCPT_HEADERS = ("x-original-to", "delivered-to", "to", "cc")


def settings_of(acc):
    try:
        return json.loads(acc.get("settings") or "{}")
    except Exception:
        return {}


def xoauth2(user, token):
    """Строка SASL для AUTHENTICATE XOAUTH2 (Gmail/Workspace)."""
    return f"user={user}\x01auth=Bearer {token}\x01\x01".encode()


def connect(s):
    port = int(s.get("port") or 993)
    if s.get("ssl", True):
        conn = imaplib.IMAP4_SSL(s["host"], port)
    else:
        conn = imaplib.IMAP4(s["host"], port)
    if s.get("token"):  # OAuth: пароля нет вообще
        user = s.get("user") or s["email"]
        conn.authenticate("XOAUTH2", lambda _: xoauth2(user, s["token"]))
    else:
        conn.login(s.get("user") or s["email"], s["password"])
    conn.select(s.get("folder") or "INBOX", readonly=True)
    return conn


def pick_rcpt(msg, domain):
    """Настоящий получатель: адрес на своём домене, иначе первый адрес из To."""
    domain = (domain or "").lower()
    first = ""
    for header in RCPT_HEADERS:
        for raw in msg.get_all(header) or []:
            for addr in ADDR_RE.findall(str(raw)):
                addr = addr.lower()
                first = first or addr
                if domain and addr.endswith("@" + domain):
                    return addr
    if domain and "*" in domain:  # catch-all без фиксированного домена
        return first
    return first


def extract_parts(msg):
    """(text, html, attachments) с учётом multipart, вложений и кривых кодировок.

    Вложения кладём с содержимым: для IMAP оно уже в руках, отдельный запрос не нужен.
    """
    text, html, atts = "", "", []
    parts = msg.walk() if msg.is_multipart() else [msg]
    for part in parts:
        ctype = part.get_content_type()
        disp = part.get_content_disposition()
        name = part.get_filename()
        cid = (part.get("content-id") or "").strip().strip("<>") or None

        if ctype in ("text/plain", "text/html") and disp != "attachment":
            try:
                body = part.get_content()
            except Exception:
                try:
                    body = part.get_payload(decode=True).decode("utf-8", "replace")
                except Exception:
                    continue
            if not isinstance(body, str):
                continue
            if ctype == "text/html" and not html:
                html = body
            elif ctype == "text/plain" and not text:
                text = body
            continue

        # всё остальное — файл или inline-картинка (у неё есть content-id)
        if disp != "attachment" and not (cid or name):
            continue
        try:
            data = part.get_payload(decode=True) or b""
        except Exception:
            continue
        if not data:
            continue
        if not name:
            ext = (ctype.split("/")[-1] or "bin").split(";")[0]
            name = f"image.{ext}" if ctype.startswith("image/") else f"file.{ext}"
        atts.append({"filename": name, "ctype": ctype, "content_id": cid, "content": data})
    return text, html, atts


def extract_body(msg):
    """Совместимость: только (text, html)."""
    text, html, _ = extract_parts(msg)
    return text, html


def _fetch_raw(conn, uid):
    typ, data = conn.uid("fetch", str(uid), "(RFC822)")
    if typ != "OK" or not data:
        return None
    for item in data:
        if isinstance(item, tuple) and len(item) > 1:
            return item[1]
    return None


def sync(conn, acc, db, limit=60):
    """Догоняет новые письма по UID и раскладывает их по адресам получателей."""
    s = settings_of(acc)
    domain = (s.get("domain") or acc["email"].split("@")[-1]).lower()
    last = int(acc.get("last_uid") or 0)

    typ, data = conn.uid("search", None, f"UID {last + 1}:*")
    if typ != "OK":
        raise RuntimeError(f"IMAP search: {typ}")
    raw = (data[0] or b"") if data else b""
    uids = sorted({int(u) for u in raw.split() if u.isdigit()})

    if last == 0 and len(uids) > 20:
        # первый опрос почтового ящика с историей: не тащим годы писем,
        # берём только свежий хвост и дальше идём вперёд от него
        last = max(0, uids[-20] - 1)

    uids = [u for u in uids if u > last][:limit]

    added = 0
    for uid in uids:
        raw_msg = _fetch_raw(conn, uid)
        if raw_msg is None:
            continue
        msg = email.message_from_bytes(raw_msg, policy=policy.default)
        rcpt = pick_rcpt(msg, domain) or acc["email"]
        addr = db.ensure_address(acc["id"], rcpt)
        text, html, atts = extract_parts(msg)
        frm = str(msg.get("from") or "")
        name, sender = email.utils.parseaddr(frm) if frm else ("", "")
        db.add_message(addr["id"], {
            "id": str(uid),
            "msgid": str(msg.get("message-id") or ""),
            "sender": sender,
            "sender_name": name,
            "subject": str(msg.get("subject") or "(без темы)"),
            "ts": _ts(msg),
            "intro": text.strip()[:300],
            "html": html,
            "text": text,
            "rcpt": rcpt,
        }, attachments=atts)
        db.run("UPDATE accounts SET last_uid = ? WHERE id = ?", (uid, acc["id"]))
        added += 1
    return added


def _ts(msg):
    try:
        dt = email.utils.parsedate_to_datetime(str(msg.get("date")))
        return dt.timestamp()
    except Exception:
        return time.time()
