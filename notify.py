"""Windows-тосты и клик по ним.

Тост показывает `windows-toasts`. Клик по баннеру Windows отдаёт системе как
открытие протокола `tempmail:` — поэтому приложение регистрирует этот протокол
на себя, а второй экземпляр, получив ссылку, передаёт её уже запущенному окну.
"""
import os
import sys
import urllib.parse

try:
    from windows_toasts import WindowsToaster, Toast
except Exception:  # нет пакета/не Windows — приложение работает без тостов
    WindowsToaster = None

APP_DIR = os.path.dirname(os.path.abspath(__file__))
PROTO = "tempmail"
_toaster = None


def link(addr_id, msg_id):
    return f"{PROTO}:open?addr={int(addr_id or 0)}&msg={int(msg_id or 0)}"


def parse_link(url):
    """tempmail:open?addr=1&msg=2 -> {addr:1, msg:2} (или None)."""
    try:
        u = urllib.parse.urlparse(url or "")
        if u.scheme != PROTO:
            return None
        q = urllib.parse.parse_qs(u.query)
        msg = int((q.get("msg") or [0])[0])
        addr = int((q.get("addr") or [0])[0])
        return {"addr": addr, "msg": msg} if msg else None
    except Exception:
        return None


def register_protocol():
    """Ссылка tempmail: должна открывать это приложение (HKCU, без прав админа)."""
    if os.name != "nt":
        return False
    import winreg

    if getattr(sys, "frozen", False):
        cmd = f'"{sys.executable}" --open "%1"'
    else:
        cmd = f'"{sys.executable}" "{os.path.join(APP_DIR, "main.py")}" --open "%1"'
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{PROTO}") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "URL:TempMail")
            winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER,
                              rf"Software\Classes\{PROTO}\shell\open\command") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, cmd)
        return True
    except Exception:
        return False


def show(title, body, url=None):
    """Показать тост. False — если пакета нет или Windows его не принял."""
    global _toaster
    if WindowsToaster is None:
        return False
    try:
        if _toaster is None:
            _toaster = WindowsToaster("TempMail")
        t = Toast([title or "(без темы)", body or ""])
        if url:
            t.launch_action = url
        _toaster.show_toast(t)
        return True
    except Exception:
        return False
