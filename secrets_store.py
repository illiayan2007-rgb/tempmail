"""Пароли приложений: Windows Credential Manager через keyring, с фолбэком в settings."""
import json

try:
    import keyring
except Exception:  # keyring не обязателен, приложение должно жить и без него
    keyring = None

SERVICE = "TempMail"


def _set(user, value):
    if keyring:
        try:
            keyring.set_password(SERVICE, user, value)
            return True
        except Exception:
            pass
    return False


def _get(user):
    if keyring:
        try:
            return keyring.get_password(SERVICE, user) or ""
        except Exception:
            pass
    return ""


def put(email, password):
    return _set(email, password)


def get(acc):
    try:
        settings = json.loads(acc.get("settings") or "{}")
    except Exception:
        settings = {}
    p = _get(acc["email"])
    if p:
        return p
    return settings.get("password", "")


def forget(email):
    if keyring:
        try:
            keyring.delete_password(SERVICE, email)
        except Exception:
            pass


# refresh-токен OAuth живёт в той же записи Credential Manager, под своим именем
def put_oauth(email, token):
    return _set(email + "#oauth", token)


def get_oauth(email):
    return _get(email + "#oauth")


def forget_oauth(email):
    if keyring:
        try:
            keyring.delete_password(SERVICE, email + "#oauth")
        except Exception:
            pass
