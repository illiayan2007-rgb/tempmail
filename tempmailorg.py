"""temp-mail.org — их внутренний API (неофициальный). Домен выдаётся случайным.

Эндпоинты: POST /mailbox -> {token, mailbox}; GET /messages; GET /messages/<id>.
Cloudflare пропускает только с браузерными заголовками — их и отправляем.
"""
import json
import urllib.error
import urllib.request

BASE = "https://web2.temp-mail.org"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
    "Origin": "https://temp-mail.org",
    "Referer": "https://temp-mail.org/ru/",
}


def _req(method, path, token=None, body=None, timeout=25):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    for k, v in HEADERS.items():
        req.add_header(k, v)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"temp-mail.org {e.code}: {e.read()[:200].decode('utf-8', 'replace')}")
    return json.loads(raw) if raw else {}


def create():
    r = _req("POST", "/mailbox", body={})
    return {"address": r["mailbox"], "token": r["token"], "service": "temp-mail.org", "base": BASE}


def _html_of(full):
    html = full.get("html")
    if isinstance(html, list):
        html = "\n".join(html)
    return html or ""


def _atts(full):
    """Вложения temp-mail.org: метаданные + ссылка, файл тянем по клику."""
    out = []
    for a in full.get("attachments") or []:
        if not isinstance(a, dict):
            continue
        cid = a.get("contentId") or a.get("content_id") or a.get("cid") or ""
        out.append({
            "remote_id": a.get("id"),
            "filename": a.get("filename") or a.get("name") or "file",
            "ctype": a.get("contentType") or a.get("content_type") or "application/octet-stream",
            "size": a.get("size"),
            "content_id": str(cid).strip("<>") or None,
            "url": a.get("downloadUrl") or a.get("url"),
        })
    return out


def fetch(token, addr_id, db):
    data = _req("GET", "/messages", token=token)
    items = data.get("messages", []) if isinstance(data, dict) else (data or [])
    added = 0
    for it in items:
        mid = it.get("_id") or it.get("id")
        if not mid or db.has_remote(addr_id, mid):
            continue
        try:
            full = _req("GET", "/messages/" + mid, token=token)
        except Exception:
            full = {}
        src = full or it
        db.add_message(addr_id, {
            "id": mid,
            "msgid": src.get("mailboxHash") or mid,
            "sender": src.get("from") or "",
            "sender_name": src.get("fromName") or "",
            "subject": src.get("subject") or "(без темы)",
            "ts": _ts(src.get("createdAt") or src.get("receivedAt") or it.get("createdAt")),
            "intro": src.get("bodyPreview") or it.get("bodyPreview") or "",
            "html": _html_of(src),
            "text": src.get("text") or "",
            "rcpt": src.get("mailbox") or it.get("mailbox") or "",
        }, attachments=_atts(src))
        added += 1
    return added


def _ts(s):
    from datetime import datetime
    import time
    if not s:
        return time.time()
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception:
        return time.time()
