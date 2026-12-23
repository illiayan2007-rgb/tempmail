"""Самопроверка OAuth-части без сети: loopback-колбэк, PKCE, id_token, кэш токена."""
import base64
import hashlib
import json
import threading
import urllib.parse
import urllib.request

import google_oauth
import imap_source


def jwt(payload):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return enc({"alg": "none"}) + "." + enc(payload) + ".sig"


assert google_oauth._email_from_id_token(jwt({"email": "a@b.c"})) == "a@b.c"
assert google_oauth._email_from_id_token("") == ""
assert google_oauth._email_from_id_token("garbage") == ""
assert imap_source.xoauth2("a@b.c", "tok") == b"user=a@b.c\x01auth=Bearer tok\x01\x01"

# --- полный вход: браузер подменён, колбэк стучится в loopback-сервер ------
seen = {}


def fake_open(url):
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    seen["challenge"] = q["code_challenge"][0]
    target = q["redirect_uri"][0] + "?code=abc&state=" + q["state"][0]

    def hit():
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        op.open(target, timeout=5).read()

    threading.Thread(target=hit, daemon=True).start()
    return True


def fake_post(url, fields):
    assert fields["code"] == "abc" and fields["code_verifier"], fields
    got = base64.urlsafe_b64encode(
        hashlib.sha256(fields["code_verifier"].encode()).digest()).decode().rstrip("=")
    assert got == seen["challenge"], "PKCE не сходится"
    return {"access_token": "at", "refresh_token": "rt", "expires_in": 3600,
            "id_token": jwt({"email": "me@gmail.com"})}


google_oauth.webbrowser.open = fake_open
google_oauth._post = fake_post
got = google_oauth.login("cid.apps.googleusercontent.com", "sec")
assert got == {"email": "me@gmail.com", "refresh_token": "rt"}, got

# --- refresh кэшируется: второй вызов не должен идти в сеть ---------------
google_oauth._cache.clear()
calls = []


def post2(url, fields):
    calls.append(fields)
    return {"access_token": "at2", "expires_in": 3600}


google_oauth._post = post2
assert google_oauth.access_token("cid", "sec", "rt") == "at2"
assert google_oauth.access_token("cid", "sec", "rt") == "at2"
assert len(calls) == 1, calls

print("OK: loopback + PKCE + id_token + кэш refresh, строка XOAUTH2")
