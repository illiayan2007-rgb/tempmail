"""TempMail — десктоп-клиент временных адресов.

Источники: сервисы с API (mail.tm — адрес в один клик) и IMAP (свой домен
через catch-all или plus-alias на одном ящике).
"""
import base64
import json
import os
import random
import re
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from ctypes import wintypes

import webview

import db as dbmod
import google_oauth
import imap_source
import mailtm
import notify
import providers
import secrets_store
import tempmailorg

APP_DIR = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
           else os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(APP_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)
BUNDLE = getattr(sys, "_MEIPASS", APP_DIR)  # в exe интерфейс лежит внутри бандла
UI = os.path.join(BUNDLE, "ui", "index.html")
ICON = os.path.join(BUNDLE, "ui", "icon.ico")

DB = dbmod.DB(os.path.join(DATA_DIR, "data.db"))

_api_domains = None
_api_try = 0.0
_last_error = ""
_imap_last = {}
_mailtm_pause = 0.0
_dead = set()  # ящики temp-mail.org с истёкшим токеном — больше не дёргаем
_window = None
_initial_open = None
API_CACHE = os.path.join(DATA_DIR, "api_domains.json")


# --- общее ----------------------------------------------------------------

def _load_api_domains():
    try:
        with open(API_CACHE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_api_domains():
    try:
        with open(API_CACHE, "w", encoding="utf-8") as f:
            json.dump(_api_domains or {}, f)
    except Exception:
        pass


def _get_api_domains():
    """Домены api-сервисов. Кэш на диск: меню не должно пустеть при 429/оффлайне."""
    global _api_domains, _api_try
    if _api_domains is None:
        _api_domains = _load_api_domains()
    if (_api_domains and time.time() - _api_try < 300) or time.time() - _api_try < 20:
        return _api_domains
    _api_try = time.time()
    for svc in providers.API_SERVICES:
        if not svc.get("domains"):
            continue
        try:
            doms = mailtm.domains(base=svc["base"])
            if doms:
                _api_domains[svc["name"]] = doms
        except Exception:
            pass
    _save_api_domains()
    return _api_domains


def _settings(acc):
    try:
        return json.loads(acc.get("settings") or "{}")
    except Exception:
        return {}


def _api_base(acc):
    s = _settings(acc)
    return s.get("base") or providers.API_BASE.get(s.get("service") or "", mailtm.BASE)


# --- Google OAuth ---------------------------------------------------------
_oauth_job = {"running": False, "done": False, "stage": "", "email": "",
              "error": "", "started": 0.0}


def _oauth_run(cid, csec, hint):
    """Фоновый вход через Google: браузер → токен → IMAP-аккаунт."""
    def stage(msg):
        _oauth_job["stage"] = msg
        _log_oauth(msg)

    try:
        got = google_oauth.login(cid, csec, hint, progress=stage)
        email_ = (got.get("email") or "").strip().lower()
        if not email_:
            raise RuntimeError("Google не вернул адрес ящика")
        stage("сохраняю токен…")
        domain = email_.split("@")[-1]
        settings = {"host": "imap.gmail.com", "port": 993, "ssl": True,
                    "user": email_, "folder": "INBOX", "domain": domain,
                    "mode": "plus", "oauth": "google"}
        if not secrets_store.put_oauth(email_, got["refresh_token"]):
            settings["refresh_token"] = got["refresh_token"]  # keyring недоступен
            stage("Credential Manager недоступен: токен в настройках")
        acc = DB.row("SELECT * FROM accounts WHERE email = ? AND kind = 'imap'", (email_,))
        if acc:
            DB.run("UPDATE accounts SET settings = ? WHERE id = ?",
                   (json.dumps(settings), acc["id"]))
            acc_id = acc["id"]
        else:
            acc_id = DB.run("INSERT INTO accounts(kind,email,settings,created) VALUES('imap',?,?,?)",
                            (email_, json.dumps(settings), time.time()))
        DB.ensure_address(acc_id, email_, note="ящик-приёмник")
        _oauth_job.update(running=False, done=True, email=email_, error="", stage="готово")
    except Exception as e:
        _log_oauth(traceback.format_exc())
        _oauth_job.update(running=False, done=True, email="", stage="ошибка",
                          error=f"{type(e).__name__}: {e}")


def _log_oauth(text):
    """Диагностика входа: exe запущен без консоли, ошибке некуда деться."""
    try:
        with open(os.path.join(DATA_DIR, "oauth.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(text).strip() + "\n")
    except Exception:
        pass


def _google_creds():
    p = DB.prefs()
    return (p.get("google_client_id") or "").strip(), (p.get("google_client_secret") or "").strip()


def _oauth_token(acc, s):
    """Access-токен для IMAP-аккаунта, подключённого через Google."""
    cid, csec = _google_creds()
    if not cid:
        raise RuntimeError("client_id Google потерян — подключи ящик заново")
    refresh = secrets_store.get_oauth(acc["email"]) or s.get("refresh_token") or ""
    return google_oauth.access_token(cid, csec, refresh)


def _att_token(att):
    """Токен сервиса для скачивания вложения (оба API требуют авторизацию)."""
    acc = DB.row("""SELECT acc.* FROM attachments at
                    JOIN messages m ON m.id = at.message_id
                    JOIN addresses a ON a.id = m.address_id
                    JOIN accounts acc ON acc.id = a.account_id
                    WHERE at.id = ?""", (att["id"],))
    if not acc or acc["kind"] != "mailtm":
        return None
    if (_settings(acc).get("service") or "mail.tm") == "temp-mail.org":
        return acc.get("token")
    try:
        return _ensure_token(acc)
    except Exception:
        return None


def _ensure_token(acc):
    if acc.get("token"):
        return acc["token"]
    token = mailtm.login(acc["email"], _settings(acc).get("password", ""), base=_api_base(acc))
    DB.run("UPDATE accounts SET token = ? WHERE id = ?", (token, acc["id"]))
    return token


def _imap_accounts():
    out = []
    for acc in DB.accounts("imap"):
        s = _settings(acc)
        out.append({
            "id": acc["id"],
            "email": acc["email"],
            "host": s.get("host", ""),
            "folder": s.get("folder") or "INBOX",
            "domain": s.get("domain", ""),
            "mode": s.get("mode", "catchall"),
            "oauth": s.get("oauth", ""),
        })
    return out


def _source_list():
    accounts = []
    for acc in DB.accounts("imap"):
        s = _settings(acc)
        accounts.append({
            "id": acc["id"],
            "email": acc["email"],
            "domain": (s.get("domain") or acc["email"].split("@")[-1]).lower(),
            "mode": s.get("mode") or "catchall",
        })
    return providers.sources(_get_api_domains(), accounts)


# --- файлы, автоудаление ------------------------------------------------

def _downloads_dir():
    base = os.path.join(os.path.expanduser("~"), "Downloads", "TempMail")
    os.makedirs(base, exist_ok=True)
    return base


def _save_file(name, data):
    """Кладёт файл в Downloads\\TempMail, не перетирая одноимённые."""
    safe = re.sub(r'[\\/:*?"<>|\r\n]+', "_", name or "file").strip(" .")[:120] or "file"
    path = os.path.join(_downloads_dir(), safe)
    root, ext = os.path.splitext(path)
    i = 2
    while os.path.exists(path):
        path = f"{root} ({i}){ext}"
        i += 1
    with open(path, "wb") as f:
        f.write(data)
    return path


def _download(url, token=None):
    req = urllib.request.Request(url)
    req.add_header("User-Agent", "TempMail/0.1")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


_last_ttl_check = 0.0


def _cleanup_ttl():
    """Удаляет временные адреса старше настроенного срока (0 — не удалять)."""
    global _last_ttl_check
    if time.time() - _last_ttl_check < 300:
        return
    _last_ttl_check = time.time()
    try:
        ttl = float(DB.prefs().get("ttl_hours") or 0)
    except Exception:
        return
    if ttl <= 0:
        return
    for row in DB.old_addresses(time.time() - ttl * 3600):
        DB.delete_address(row["id"])


# --- опрос источников -----------------------------------------------------

def _poll_mailtm():
    global _last_error, _mailtm_pause
    if time.time() < _mailtm_pause:
        return
    for acc in DB.accounts("mailtm"):
        if acc["id"] in _dead:
            continue
        addr = DB.row("SELECT id FROM addresses WHERE account_id = ?", (acc["id"],))
        if not addr:
            continue
        service = _settings(acc).get("service") or "mail.tm"
        try:
            if service == "temp-mail.org":
                # токен не восстанавливается: сервис выдаёт ящик и JWT, больше ничего
                tempmailorg.fetch(acc.get("token") or "", addr["id"], DB)
            else:
                base = _api_base(acc)
                token = _ensure_token(acc)
                try:
                    mailtm.fetch(token, addr["id"], DB, base=base)
                except mailtm.Unauthorized:
                    DB.run("UPDATE accounts SET token = NULL WHERE id = ?", (acc["id"],))
                    mailtm.fetch(_ensure_token(acc), addr["id"], DB, base=base)
            _last_error = ""
        except Exception as e:
            if "429" in str(e):
                # лимит сервиса: замолкаем на минуту вместо долбёжки каждые 6 с
                _mailtm_pause = time.time() + 60
                _last_error = ("temp-mail.org: не больше 10 новых ящиков в час"
                               if service == "temp-mail.org"
                               else f"{service}: лимит запросов, пауза 60 с")
            elif service == "temp-mail.org" and ("401" in str(e) or "403" in str(e)):
                # токен вечный только пока жив ящик на их стороне
                _dead.add(acc["id"])
                _last_error = "temp-mail.org: ящик истёк — создай новый адрес"
            else:
                _last_error = f"{acc['email']}: {e}"


def _poll_imap():
    global _last_error
    for acc in DB.accounts("imap"):
        # IMAP дороже по соединениям — раз в 25 с на аккаунт
        if time.time() - _imap_last.get(acc["id"], 0) < 25:
            continue
        _imap_last[acc["id"]] = time.time()
        conn = None
        try:
            cfg = _settings(acc)
            if cfg.get("oauth") == "google":
                cfg["token"] = _oauth_token(acc, cfg)
            else:
                cfg["password"] = secrets_store.get(acc)
            conn = imap_source.connect(cfg)
            imap_source.sync(conn, acc, DB)
            _last_error = ""
        except Exception as e:
            _last_error = f"{acc['email']}: {e}"
        finally:
            if conn is not None:
                try:
                    conn.logout()
                except Exception:
                    pass


def _poll_once():
    _poll_mailtm()
    _poll_imap()


def poll_loop():
    while True:
        try:
            _poll_once()
            _cleanup_ttl()
        except Exception:
            traceback.print_exc()
        time.sleep(6)


# --- адреса ---------------------------------------------------------------

def _clean_prefix(p):
    p = re.sub(r"[^a-z0-9._-]", "", (p or "").lower())
    return p[:40]


class Api:
    def bootstrap(self):
        return {
            "addresses": DB.addresses(),
            "sources": _source_list(),
            "accounts": self.accounts()["accounts"],
            "prefs": self.prefs()["prefs"],
            "error": _last_error,
        }

    # --- создание адресов ---------------------------------------------
    def new_address(self, source_key="", prefix=""):
        global _last_error
        try:
            kind, _, rest = (source_key or "").partition("|")
            name, _, domain = rest.partition("|")
            prefix = _clean_prefix(prefix)

            if kind == "api":
                base = providers.API_BASE.get(name, mailtm.BASE)
                if name == "temp-mail.org":
                    acc = tempmailorg.create()
                else:
                    doms = (_get_api_domains().get(name) or [])
                    dom = domain or (random.choice(doms) if doms else "")
                    if not dom:
                        raise RuntimeError("не удалось получить домены сервиса")
                    acc = mailtm.create_account(dom, base=base)
                acc["service"] = name
                row = DB.add_address("mailtm", acc["address"], acc)

            elif kind == "imap":
                acc = DB.row("SELECT * FROM accounts WHERE id = ?", (int(name),))
                if not acc:
                    raise RuntimeError("аккаунт не найден")
                s = _settings(acc)
                acc_domain = (s.get("domain") or acc["email"].split("@")[-1]).lower()
                local = prefix or mailtm.rand_login(8)
                if s.get("mode") == "plus":
                    dom = random.choice(providers.alias_domains(acc_domain, "plus"))
                    base_local = acc["email"].split("@")[0].split("+")[0]
                    email_ = f"{base_local}+{local.replace('+', '-')}@{dom}"
                else:
                    email_ = f"{local}@{acc_domain}"
                row = DB.ensure_address(acc["id"], email_, note="создан вручную")

            elif kind == "pending":
                fam = providers.FAMILIES.get(name)
                title = fam[0] if fam else name
                raise RuntimeError(
                    f"{title} не подключён: ⚙ Почты → добавь ящик и пароль приложения")

            else:
                raise RuntimeError(f"неизвестный источник: {source_key!r}")

            _last_error = ""
            return {"ok": True, "address": row, "sources": _source_list()}
        except Exception as e:
            _last_error = f"создание адреса: {e}"
            return {"ok": False, "error": _last_error}

    def delete_address(self, addr_id):
        row = DB.delete_address(addr_id)
        if row and row.get("kind") == "mailtm":
            settings = _settings(dict(row))
            if (settings.get("service") or "mail.tm") == "mail.tm":
                def kill():
                    try:
                        mailtm.delete_account(
                            _ensure_token(dict(row)),
                            settings.get("id"),
                            base=_api_base(dict(row)),
                        )
                    except Exception:
                        pass
                threading.Thread(target=kill, daemon=True).start()
        return {"ok": True, "sources": _source_list()}

    # --- аккаунты IMAP -------------------------------------------------
    def accounts(self):
        return {"accounts": _imap_accounts()}

    def _imap_cfg(self, cfg):
        email_ = (cfg.get("email") or "").strip().lower()
        host = (cfg.get("host") or "").strip()
        if "@" not in email_:
            raise RuntimeError("нужен полный адрес ящика, например inbox@мойдомен.ru")
        if not host:
            raise RuntimeError("нужен IMAP-хост, например imap.мойдомен.ru")
        domain = (cfg.get("domain") or email_.split("@")[-1]).strip().lower().lstrip("@")
        return {
            "email": email_,
            "host": host,
            "port": int(cfg.get("port") or 993),
            "ssl": True,
            "user": email_,
            "folder": (cfg.get("folder") or "INBOX").strip() or "INBOX",
            "domain": domain,
            "mode": cfg.get("mode") or "catchall",
            "password": cfg.get("password") or "",
        }

    def test_imap(self, cfg):
        try:
            c = self._imap_cfg(cfg)
            if not c["password"]:
                # OAuth-ящик: пароля нет, берём токен уже подключённого аккаунта
                acc = DB.row("SELECT * FROM accounts WHERE email = ? AND kind = 'imap'",
                             (c["email"],))
                if not (acc and _settings(acc).get("oauth") == "google"):
                    raise RuntimeError("нужен пароль приложения")
                c["token"] = _oauth_token(acc, _settings(acc))
            conn = imap_source.connect(c)
            try:
                typ, data = conn.select(c["folder"], readonly=True)
                count = (data[0] or b"0").decode() if data else "0"
            finally:
                try:
                    conn.logout()
                except Exception:
                    pass
            return {"ok": True, "message": f"подключились, писем в папке: {count}"}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def add_imap_account(self, cfg):
        try:
            c = self._imap_cfg(cfg)
            if not c["password"]:
                raise RuntimeError("нужен пароль приложения (или подключи через Google)")
            if DB.row("SELECT 1 AS x FROM accounts WHERE email = ? AND kind = 'imap'", (c["email"],)):
                raise RuntimeError("такой ящик уже добавлен")
            stored = secrets_store.put(c["email"], c["password"])
            settings = {
                "host": c["host"], "port": c["port"], "ssl": True, "user": c["user"],
                "folder": c["folder"], "domain": c["domain"], "mode": c["mode"],
            }
            if not stored:  # keyring недоступен — пароль уйдёт в settings
                settings["password"] = c["password"]
            acc_id = DB.run("INSERT INTO accounts(kind,email,settings,created) VALUES('imap',?,?,?)",
                            (c["email"], json.dumps(settings), time.time()))
            # базовый адрес ящика сразу в списке, чтобы было что копировать
            DB.ensure_address(acc_id, c["email"], note="ящик-приёмник")
            return {"ok": True, "id": acc_id, "keyring": stored, "sources": _source_list(),
                    "accounts": self.accounts()["accounts"]}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def google_start(self, client_id="", client_secret="", login_hint=""):
        """Запустить вход через Google в фоне; прогресс — в google_status()."""
        try:
            if _oauth_job.get("running"):
                return {"ok": False, "error": "вход уже идёт — подтверди доступ в браузере"}
            cid = (client_id or "").strip() or _google_creds()[0]
            csec = (client_secret or "").strip() or _google_creds()[1]
            if not cid:
                raise RuntimeError("нужен client_id из Google Cloud Console (Desktop app)")
            DB.set_pref("google_client_id", cid)
            DB.set_pref("google_client_secret", csec)
            _oauth_job.update(running=True, done=False, error="", email="",
                              stage="открываю браузер…", started=time.time())
            threading.Thread(target=_oauth_run, args=(cid, csec, (login_hint or "").strip()),
                             daemon=True).start()
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def google_status(self):
        j = dict(_oauth_job)
        out = {"running": j["running"], "done": j["done"], "stage": j["stage"],
               "email": j["email"], "error": j["error"]}
        if j["done"] and not j["error"]:
            _log_oauth(f"аккаунт добавлен: {j['email']}")
            out["sources"] = _source_list()
            out["accounts"] = _imap_accounts()
        return out

    def delete_account(self, account_id):
        acc = DB.row("SELECT * FROM accounts WHERE id = ?", (account_id,))
        if acc:
            secrets_store.forget(acc["email"])
            secrets_store.forget_oauth(acc["email"])
            DB.delete_account(account_id)
        return {"ok": True, "sources": _source_list(), "accounts": self.accounts()["accounts"]}

    # --- чтение --------------------------------------------------------
    def pin_address(self, addr_id, pinned=True):
        DB.set_pinned(int(addr_id), bool(pinned))
        return {"ok": True, "addresses": DB.addresses()}

    def addresses(self):
        return {"addresses": DB.addresses(), "error": _last_error, "sources": _source_list()}

    def messages(self, addr_id):
        return DB.messages(int(addr_id))

    def message(self, msg_id):
        m = DB.message(int(msg_id))
        if m:
            DB.mark_seen(m["id"])
            m["seen"] = 1
            # inline-картинки: подставляем data:, чтобы cid: не оставался битым
            for a in m.get("attachments") or []:
                if not (a.get("content_id") and a.get("local")):
                    continue
                if (a.get("size") or 0) > 1024 * 1024:
                    continue
                row = DB.attachment(a["id"])
                if row and row.get("content"):
                    a["data_uri"] = "data:%s;base64,%s" % (
                        row.get("ctype") or "application/octet-stream",
                        base64.b64encode(row["content"]).decode())
        return m

    def inline_attachment(self, att_id):
        """Дотянуть картинку из письма по ссылке (mail.tm) и отдать data:."""
        try:
            a = DB.attachment(int(att_id))
            if not a or not a.get("url"):
                return {"ok": False}
            data = a.get("content")
            if not data:
                data = _download(a["url"], _att_token(a))
                if len(data) > 1024 * 1024:
                    return {"ok": False, "error": "слишком большая картинка"}
                DB.set_attachment_content(a["id"], data)
            return {"ok": True, "uri": "data:%s;base64,%s" % (
                a.get("ctype") or "image/png", base64.b64encode(data).decode())}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def save_attachment(self, att_id):
        try:
            a = DB.attachment(int(att_id))
            if not a:
                raise RuntimeError("вложение не найдено")
            data = a.get("content")
            if not data:
                if not a.get("url"):
                    raise RuntimeError("сервис не отдаёт файл — только имя")
                data = _download(a["url"], _att_token(a))
                DB.set_attachment_content(a["id"], data)
            return {"ok": True, "path": _save_file(a.get("filename") or "file", data)}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def export_message(self, msg_id):
        try:
            m = DB.message(int(msg_id))
            if not m:
                raise RuntimeError("письмо не найдено")
            if m.get("html"):
                body = m["html"]
                if "<meta" not in body[:2000].lower():
                    body = '<meta charset="utf-8">' + body
                ext = ".html"
            else:
                body = m.get("text") or m.get("intro") or ""
                ext = ".txt"
            name = re.sub(r"[^\w\-. ]+", "_", m.get("subject") or "message").strip()[:60]
            return {"ok": True, "path": _save_file((name or "message") + ext, body.encode("utf-8"))}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def flash(self):
        """Подмигнуть кнопкой на панели задач — нативно, без зависимостей."""
        if os.name == "nt":
            try:
                import ctypes
                from ctypes import wintypes

                class FLASHWINFO(ctypes.Structure):
                    _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND),
                                ("dwFlags", wintypes.DWORD), ("uCount", wintypes.UINT),
                                ("dwTimeout", wintypes.DWORD)]

                u = ctypes.WinDLL("user32")
                u.FindWindowW.restype = wintypes.HWND
                hwnd = u.FindWindowW(None, "TempMail")
                if hwnd:
                    fw = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 0x3 | 0xC, 3, 0)
                    u.FlashWindowEx(ctypes.byref(fw))
            except Exception:
                pass
        return {"ok": True}

    def prefs(self):
        p = DB.prefs()
        try:
            ttl = float(p.get("ttl_hours") or 0)
        except Exception:
            ttl = 0.0
        return {"prefs": {"ttl_hours": ttl,
                          "google_client_id": p.get("google_client_id", ""),
                          "google_client_secret": p.get("google_client_secret", "")}}

    def set_prefs(self, p):
        try:
            ttl = max(0.0, min(24 * 30.0, float((p or {}).get("ttl_hours") or 0)))
            DB.set_pref("ttl_hours", ttl)
            return {"ok": True, "prefs": self.prefs()["prefs"]}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    # --- уведомления ----------------------------------------------------
    def notify(self, subject, sender, addr_id, msg_id):
        """Тост Windows; клик по нему откроет это письмо (через протокол tempmail:)."""
        ok = notify.show(subject, sender, notify.link(addr_id, msg_id))
        return {"ok": ok}

    def pending_open(self):
        """Письмо, с которого приложение запустили кликом по тосту."""
        global _initial_open
        req, _initial_open = _initial_open, None
        return req or {}

    def focus(self):
        if os.name == "nt":
            try:
                import ctypes
                u = ctypes.WinDLL("user32")
                u.FindWindowW.restype = wintypes.HWND
                hwnd = u.FindWindowW(None, "TempMail")
                if hwnd:
                    u.ShowWindow(hwnd, 9)  # SW_RESTORE
                    u.SetForegroundWindow(hwnd)
            except Exception:
                pass
        return {"ok": True}

    def open_url(self, url):
        if isinstance(url, str) and url.startswith(("http://", "https://")):
            webbrowser.open(url)
        return {"ok": True}

    def status(self):
        return {"error": _last_error, "sources": _source_list()}


# --- окно -----------------------------------------------------------------

def _forward_open(req):
    """Клик по тосту при уже открытом окне: отдаём id письма живому экземпляру."""
    if os.name != "nt" or not req:
        return False
    import ctypes

    u = ctypes.WinDLL("user32", use_last_error=True)
    u.FindWindowW.restype = wintypes.HWND
    hwnd = u.FindWindowW(None, "TempMail")
    if not hwnd:
        return False
    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value == os.getpid():
        return False
    try:
        with open(os.path.join(DATA_DIR, "open.json"), "w", encoding="utf-8") as f:
            json.dump(req, f)
    except Exception:
        return False
    u.ShowWindow(hwnd, 9)
    u.SetForegroundWindow(hwnd)
    return True


def _open_requests():
    """Открытый экземпляр подхватывает запросы второго процесса."""
    path = os.path.join(DATA_DIR, "open.json")
    while True:
        if os.path.exists(path) and _window is not None:
            try:
                with open(path, encoding="utf-8") as f:
                    req = json.load(f)
                _window.evaluate_js("window.__openMsg && window.__openMsg(%d, %d)"
                                    % (int(req.get("addr") or 0), int(req.get("msg") or 0)))
                os.remove(path)
            except Exception:
                pass  # окно ещё не готово — попробуем через полсекунды
        time.sleep(0.5)


def _apply_window_style():
    """Своя иконка и тёмная полоса заголовка — pywebview не умеет ни то, ни другое."""
    if os.name != "nt":
        return
    import ctypes

    u = ctypes.WinDLL("user32", use_last_error=True)
    u.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                             ctypes.c_int, ctypes.c_int, wintypes.UINT]
    u.LoadImageW.restype = wintypes.HANDLE
    u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    u.FindWindowW.restype = wintypes.HWND
    u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.SendMessageW.restype = wintypes.LPARAM
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]

    IMAGE_ICON, LR_LOADFROMFILE, WM_SETICON = 1, 0x0010, 0x0080
    big = u.LoadImageW(None, ICON, IMAGE_ICON, 0, 0, LR_LOADFROMFILE) if os.path.exists(ICON) else None
    small = u.LoadImageW(None, ICON, IMAGE_ICON, 16, 16, LR_LOADFROMFILE) if big else None

    hwnd = 0
    for _ in range(120):  # окно появляется не мгновенно
        hwnd = u.FindWindowW(None, "TempMail")
        if hwnd:
            pid = wintypes.DWORD()
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == os.getpid():
                break
        hwnd = 0
        time.sleep(0.1)
    if not hwnd:
        return

    if big:
        u.SendMessageW(hwnd, WM_SETICON, 1, big)
        u.SendMessageW(hwnd, WM_SETICON, 0, small or big)

    # Тёмная полоса заголовка: атрибут 20 включает тёмную тему (Win10 1903+),
    # 34…36 задают точные цвета на Win11 под палитру приложения.
    try:
        dwm = ctypes.WinDLL("dwmapi")
        dwm.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD,
                                              ctypes.c_void_p, wintypes.DWORD]
        for attr, color in ((20, 1),             # DWMWA_USE_IMMERSIVE_DARK_MODE
                            (34, 0x00362B23),    # DWMWA_BORDER_COLOR  #232b36
                            (35, 0x0016120F),    # DWMWA_CAPTION_COLOR #0f1216
                            (36, 0x00F3EDE6)):   # DWMWA_TEXT_COLOR    #e6edf3
            v = ctypes.c_int(color)
            dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))
    except Exception:
        pass


def main():
    global _window, _initial_open
    args = sys.argv[1:]
    if "--open" in args:
        i = args.index("--open")
        req = notify.parse_link(args[i + 1] if i + 1 < len(args) else "")
        if req and _forward_open(req):
            return  # окно уже открыто — письмо покажет оно
        _initial_open = req

    notify.register_protocol()  # клик по тосту = запуск tempmail:open?...
    api = Api()
    if os.name == "nt":
        try:
            import ctypes
            # отдельная запись на панели задач вместо группировки с python.exe
            ctypes.WinDLL("shell32").SetCurrentProcessExplicitAppUserModelID(
                ctypes.c_wchar_p("TempMail.SingleInstance"))
        except Exception:
            pass
    threading.Thread(target=_apply_window_style, daemon=True).start()
    _window = webview.create_window(
        "TempMail",
        url=UI,
        js_api=api,
        width=1240,
        height=800,
        min_size=(900, 600),
        background_color="#0f1216",
    )
    threading.Thread(target=_open_requests, daemon=True).start()
    threading.Thread(target=poll_loop, daemon=True).start()
    webview.start()


if __name__ == "__main__":
    main()
