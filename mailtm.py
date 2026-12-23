"""mail.tm — источник адресов без настройки: регистрация на лету + чтение через REST."""
import json
import random
import string
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

BASE = "https://api.mail.tm"
_reset_at = 0.0


class Unauthorized(Exception):
    pass


def _req(method, path, token=None, body=None, params=None, timeout=25, base=BASE):
    global _reset_at
    # общий троттл: mail.tm даёт ~8 запросов/сек на IP
    if _reset_at > time.time():
        time.sleep(_reset_at - time.time())
    url = base + path + ("?" + urllib.parse.urlencode(params) if params else "")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", "TempMail/0.1")
    if data:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise Unauthorized()
        if e.code == 429:
            _reset_at = time.time() + 1.0
        raise RuntimeError(f"mail.tm {e.code}: {e.read()[:200].decode('utf-8', 'replace')}")
    return json.loads(raw) if raw else {}


def _members(obj):
    """API отдаёт то голый список, то hydra-коллекцию — принимаем оба вида."""
    if isinstance(obj, list):
        return obj
    return obj.get("hydra:member", []) if isinstance(obj, dict) else []


def domains(base=BASE):
    return [d["domain"] for d in _members(_req("GET", "/domains", base=base)) if d.get("isActive", True)]


def rand_login(n=10):
    alphabet = string.ascii_lowercase + string.digits
    return "".join(random.choices(alphabet, k=n))


def create_account(domain, base=BASE):
    address = f"{rand_login()}@{domain}"
    password = rand_login(18)
    acc = _req("POST", "/accounts", body={"address": address, "password": password}, base=base)
    return {"id": acc["id"], "address": address, "password": password, "base": base}


def login(address, password, base=BASE):
    return _req("POST", "/token", body={"address": address, "password": password}, base=base)["token"]


def _ts(s):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return time.time()


def _atts(full):
    """Вложения из ответа API: содержимое не тянем, только метаданные + ссылку."""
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


def fetch(token, addr_id, db, base=BASE):
    """Тянет первую страницу (30 последних) и складывает новые письма в БД."""
    items = _members(_req("GET", "/messages", token=token, base=base))
    for it in items:
        if db.has_remote(addr_id, it["id"]):
            continue
        full = _req("GET", "/messages/" + it["id"], token=token, base=base)
        html = full.get("html")
        if isinstance(html, list):
            html = "\n".join(html)
        frm = full.get("from") or {}
        db.add_message(addr_id, {
            "id": it["id"],
            "msgid": full.get("msgid"),
            "sender": frm.get("address"),
            "sender_name": frm.get("name"),
            "subject": full.get("subject") or "(без темы)",
            "ts": _ts(full.get("createdAt") or it.get("createdAt")),
            "intro": full.get("intro"),
            "html": html,
            "text": full.get("text"),
        }, attachments=_atts(full))
    return len(items)


def delete_account(token, account_id, base=BASE):
    _req("DELETE", "/accounts/" + account_id, token=token, base=base)
