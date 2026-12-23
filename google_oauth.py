"""Google OAuth2 для IMAP: вход в браузере вместо пароля приложения.

Схема installed app: loopback-редирект на 127.0.0.1 + PKCE. Пользователь один раз
вводит пароль и код 2FA в браузере, приложение получает refresh-токен и дальше
ходит в IMAP через AUTHENTICATE XOAUTH2, обновляя access-токен само.
"""
import base64
import hashlib
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
# именно этот scope нужен для IMAP (gmail.modify для XOAUTH2 не подходит)
SCOPE = "https://mail.google.com/ openid email"

_cache = {}  # refresh_token -> (access_token, expires_at)


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 — имя задано stdlib
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path or "/"
        q = urllib.parse.parse_qs(parsed.query)
        say = getattr(self.server, "progress", None)
        if say:
            say(f"запрос {path} [{','.join(sorted(q)) or 'пусто'}]")
        if path != "/":  # favicon и прочее — не колбэк
            self.send_response(204)
            self.end_headers()
            return
        self.server.result = {k: v[0] for k, v in q.items()}
        body = ("<html><meta charset='utf-8'><body style='background:#0f1216;"
                "color:#eef4fb;font:16px Segoe UI,sans-serif;padding:48px'>"
                "<h2 style='margin:0 0 12px'>TempMail</h2>"
                "<p>Готово. Можно закрыть вкладку и вернуться в приложение.</p>"
                "</body></html>").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def _post(url, fields):
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read().decode())
            msg = ": ".join(str(x) for x in (err.get("error"), err.get("error_description")) if x)
            msg = msg or str(e.reason)
        except Exception:
            msg = str(e.reason)
        raise RuntimeError(f"Google: {msg}")


def _email_from_id_token(id_token):
    """Адрес ящика из id_token (JWT от Google по HTTPS — подпись не проверяем)."""
    try:
        payload = (id_token or "").split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return str(json.loads(base64.urlsafe_b64decode(payload)).get("email") or "")
    except Exception:
        return ""


def login(client_id, client_secret="", login_hint="", timeout=180, progress=None):
    """Открыть браузер, дождаться кода, вернуть {email, refresh_token}.

    progress(str) — необязательный приёмник этапов для интерфейса/лога.
    """
    def say(msg):
        if progress:
            try:
                progress(msg)
            except Exception:
                pass

    if not client_id:
        raise RuntimeError("нужен client_id из Google Cloud Console")
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = secrets.token_urlsafe(16)

    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    srv.result = None
    srv.progress = say
    port = srv.server_address[1]
    redirect = f"http://127.0.0.1:{port}/"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        args = {
            "client_id": client_id,
            "redirect_uri": redirect,
            "response_type": "code",
            "scope": SCOPE,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "access_type": "offline",
            "prompt": "select_account consent",
            "include_granted_scopes": "true",
        }
        if login_hint:
            args["login_hint"] = login_hint
        webbrowser.open(AUTH_URL + "?" + urllib.parse.urlencode(args))
        say(f"жду подтверждения в браузере: открой вкладку 127.0.0.1:{port}")
        res = {}
        end = time.time() + timeout
        while time.time() < end:
            r = srv.result or {}
            if r.get("code") or r.get("error"):
                res = r
                break
            time.sleep(0.2)
    finally:
        srv.shutdown()

    if not res:
        raise RuntimeError(f"вход не завершён: подтверди доступ во вкладке "
                           f"127.0.0.1:{port} и попробуй снова")
    if res.get("error"):
        raise RuntimeError(f"Google: {res['error']}")
    if res.get("state") != state:
        raise RuntimeError("ответ Google не совпал с запросом (state)")
    if not res.get("code"):
        raise RuntimeError("Google не вернул код авторизации")

    say("код получен, меняю на токен…")
    fields = {
        "code": res["code"],
        "client_id": client_id,
        "redirect_uri": redirect,
        "grant_type": "authorization_code",
        "code_verifier": verifier,
    }
    if client_secret:
        fields["client_secret"] = client_secret
    tok = _post(TOKEN_URL, fields)
    email = _email_from_id_token(tok.get("id_token", ""))
    if not email:
        raise RuntimeError("Google не вернул адрес ящика (проверь scope openid email)")
    if not tok.get("refresh_token"):
        raise RuntimeError("Google не выдал refresh-токен — отзови доступ приложения "
                           "в myaccount.google.com/permissions и попробуй снова")
    _cache[tok["refresh_token"]] = (tok.get("access_token", ""),
                                    time.time() + int(tok.get("expires_in") or 3500))
    return {"email": email, "refresh_token": tok["refresh_token"]}


def access_token(client_id, client_secret, refresh_token):
    """Свежий access-токен (из кэша или через refresh)."""
    if not refresh_token:
        raise RuntimeError("нет refresh-токена: подключи Google заново")
    hit = _cache.get(refresh_token)
    if hit and hit[0] and hit[1] > time.time() + 60:
        return hit[0]
    fields = {
        "client_id": client_id,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }
    if client_secret:
        fields["client_secret"] = client_secret
    tok = _post(TOKEN_URL, fields)
    token = tok.get("access_token") or ""
    if not token:
        raise RuntimeError("Google не обновил токен")
    _cache[refresh_token] = (token, time.time() + int(tok.get("expires_in") or 3500))
    return token
