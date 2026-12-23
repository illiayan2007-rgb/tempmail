"""SQLite-хранилище. Одно соединение + RLock: UI-поток и поллер не дерутся."""
import json
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL,
  email TEXT NOT NULL,
  settings TEXT NOT NULL DEFAULT '{}',
  token TEXT,
  created REAL
);
CREATE TABLE IF NOT EXISTS addresses(
  id INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  email TEXT NOT NULL UNIQUE,
  note TEXT NOT NULL DEFAULT '',
  created REAL,
  active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY,
  address_id INTEGER NOT NULL REFERENCES addresses(id) ON DELETE CASCADE,
  remote_id TEXT,
  msgid TEXT,
  sender TEXT,
  sender_name TEXT,
  subject TEXT,
  ts REAL,
  intro TEXT,
  html TEXT,
  text TEXT,
  seen INTEGER NOT NULL DEFAULT 0,
  UNIQUE(address_id, remote_id)
);
CREATE INDEX IF NOT EXISTS idx_msg_addr ON messages(address_id, ts DESC);
CREATE TABLE IF NOT EXISTS attachments(
  id INTEGER PRIMARY KEY,
  message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
  remote_id TEXT,
  content_id TEXT,
  filename TEXT,
  ctype TEXT,
  size INTEGER,
  url TEXT,
  content BLOB
);
CREATE INDEX IF NOT EXISTS idx_att_msg ON attachments(message_id);
CREATE TABLE IF NOT EXISTS prefs(
  key TEXT PRIMARY KEY,
  value TEXT
);
"""


class DB:
    # один и тот же ящик под другим доменом: письмо на googlemail должно
    # попадать в тот же адрес, а не плодить дубль
    ALIAS_DOMAINS = {"googlemail.com": "gmail.com"}
    def __init__(self, path):
        self.lock = threading.RLock()
        self.cx = sqlite3.connect(path, check_same_thread=False)
        self.cx.row_factory = sqlite3.Row
        with self.lock:
            self.cx.execute("PRAGMA journal_mode=WAL")
            self.cx.execute("PRAGMA foreign_keys=ON")
            self.cx.executescript(SCHEMA)
            self.cx.commit()
            self._migrate()

    def _migrate(self):
        """Догоняем схему для баз, созданных на P0."""
        cols = {r[1] for r in self.cx.execute("PRAGMA table_info(messages)")}
        if "rcpt" not in cols:
            self.cx.execute("ALTER TABLE messages ADD COLUMN rcpt TEXT")
        cols = {r[1] for r in self.cx.execute("PRAGMA table_info(accounts)")}
        if "last_uid" not in cols:
            self.cx.execute("ALTER TABLE accounts ADD COLUMN last_uid INTEGER DEFAULT 0")
        cols = {r[1] for r in self.cx.execute("PRAGMA table_info(addresses)")}
        if "pinned" not in cols:
            self.cx.execute("ALTER TABLE addresses ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")
        self._merge_alias_dupes()
        self.cx.commit()

    @classmethod
    def canon(cls, email):
        local, _, domain = (email or "").strip().lower().partition("@")
        return local + "@" + cls.ALIAS_DOMAINS.get(domain, domain)

    def _merge_alias_dupes(self):
        """Схлопнуть уже накопленные дубли googlemail/gmail в одну запись."""
        groups = {}
        for r in self.cx.execute("SELECT id, account_id, email, pinned FROM addresses"):
            groups.setdefault((r[1], self.canon(r[2])), []).append(r)
        for rows in groups.values():
            if len(rows) < 2:
                continue
            keep, extra = rows[0], rows[1:]
            for old in extra:
                self.cx.execute("UPDATE messages SET address_id = ? WHERE address_id = ?",
                                (keep[0], old[0]))
                self.cx.execute("DELETE FROM addresses WHERE id = ?", (old[0],))
                if old[3]:
                    self.cx.execute("UPDATE addresses SET pinned = 1 WHERE id = ?", (keep[0],))


    def rows(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.cx.execute(sql, args).fetchall()]

    def row(self, sql, args=()):
        r = self.rows(sql, args)
        return r[0] if r else None

    def run(self, sql, args=()):
        with self.lock:
            cur = self.cx.execute(sql, args)
            self.cx.commit()
            return cur.lastrowid

    # --- addresses -------------------------------------------------------
    def add_address(self, kind, email, settings, note=""):
        s = settings if isinstance(settings, str) else json.dumps(settings)
        with self.lock:
            aid = self.run("INSERT INTO accounts(kind,email,settings,created) VALUES(?,?,?,?)",
                           (kind, email, s, time.time()))
            self.run("INSERT INTO addresses(account_id,email,note,created) VALUES(?,?,?,?)",
                     (aid, email, note, time.time()))
        return self.address_by_email(email)

    def address_by_email(self, email):
        return self.row("""SELECT a.*, acc.kind, acc.settings, acc.token
                           FROM addresses a JOIN accounts acc ON acc.id = a.account_id
                           WHERE a.email = ?""", (email,))

    def addresses(self):
        return self.rows("""
            SELECT a.*, acc.kind, json_extract(acc.settings, '$.service') AS service,
                   (SELECT COUNT(*) FROM messages m WHERE m.address_id = a.id AND m.seen = 0) AS unread,
                   (SELECT COUNT(*) FROM messages m WHERE m.address_id = a.id) AS total
            FROM addresses a JOIN accounts acc ON acc.id = a.account_id
            WHERE a.active = 1 ORDER BY a.pinned DESC, a.id DESC""")

    def set_pinned(self, addr_id, pinned):
        self.run("UPDATE addresses SET pinned = ? WHERE id = ?",
                 (1 if pinned else 0, int(addr_id)))

    def ensure_address(self, account_id, email, note=""):
        """Адрес появляется сам, как только на него пришло письмо."""
        email = (email or "").strip().lower()
        row = self.address_by_email(email)
        if row:
            return row
        want = self.canon(email)
        for r in self.rows("SELECT * FROM addresses WHERE account_id = ?", (account_id,)):
            if self.canon(r["email"]) == want:  # +tag@googlemail.com == +tag@gmail.com
                return self.address_by_email(r["email"])
        self.run("INSERT OR IGNORE INTO addresses(account_id,email,note,created) VALUES(?,?,?,?)",
                 (account_id, email, note, time.time()))
        return self.address_by_email(email)

    def delete_account(self, account_id):
        self.run("DELETE FROM accounts WHERE id = ?", (account_id,))

    def delete_address(self, addr_id):
        a = self.row("""SELECT a.*, acc.kind, acc.settings, acc.token FROM addresses a
                        JOIN accounts acc ON acc.id = a.account_id WHERE a.id = ?""", (addr_id,))
        if not a:
            return None
        if a["kind"] == "imap":
            # ящик общий на все адреса: сносим только этот адрес, аккаунт живёт
            self.run("DELETE FROM addresses WHERE id = ?", (addr_id,))
        else:
            self.run("DELETE FROM accounts WHERE id = ?", (a["account_id"],))
        return a

    def old_addresses(self, before_ts):
        """Временные адреса (api-сервисы) старше срока — под автоудаление.

        Закреплённые не трогаем: их держат специально.
        """
        return self.rows("""SELECT a.id, a.account_id FROM addresses a
                            JOIN accounts acc ON acc.id = a.account_id
                            WHERE acc.kind = 'mailtm' AND a.created < ?
                              AND a.pinned = 0""", (before_ts,))

    def accounts(self, kind=None):
        sql = "SELECT * FROM accounts"
        if kind:
            sql += " WHERE kind = ?"
            return self.rows(sql + " ORDER BY id", (kind,))
        return self.rows(sql + " ORDER BY id")

    # --- messages --------------------------------------------------------
    def messages(self, addr_id, limit=300):
        return self.rows("""SELECT id, sender, sender_name, subject, ts, intro, seen
                            FROM messages WHERE address_id = ?
                            ORDER BY ts DESC LIMIT ?""", (addr_id, limit))

    def message(self, msg_id):
        m = self.row("SELECT * FROM messages WHERE id = ?", (msg_id,))
        if m:
            m["attachments"] = self.attachments(m["id"])
        return m

    def attachments(self, msg_id):
        """Только метаданные: содержимое не гоняем по мосту без нужды."""
        return self.rows("""SELECT id, content_id, filename, ctype, size,
                                   (content IS NOT NULL) AS local, url
                            FROM attachments WHERE message_id = ? ORDER BY id""", (msg_id,))

    def attachment(self, att_id):
        return self.row("SELECT * FROM attachments WHERE id = ?", (att_id,))

    def set_attachment_content(self, att_id, data):
        self.run("UPDATE attachments SET content = ? WHERE id = ?", (data, att_id))

    # --- настройки -------------------------------------------------------
    def prefs(self):
        return {r["key"]: r["value"] for r in self.rows("SELECT key, value FROM prefs")}

    def set_pref(self, key, value):
        self.run("INSERT INTO prefs(key, value) VALUES(?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, str(value)))

    def mark_seen(self, msg_id):
        self.run("UPDATE messages SET seen = 1 WHERE id = ?", (msg_id,))

    def has_remote(self, addr_id, remote_id):
        return bool(self.row("SELECT 1 AS x FROM messages WHERE address_id = ? AND remote_id = ?",
                             (addr_id, remote_id)))

    def add_message(self, addr_id, m, attachments=None):
        try:
            mid = self.run("""INSERT INTO messages(address_id, remote_id, msgid, sender, sender_name,
                                                   subject, ts, intro, html, text, rcpt)
                              VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                           (addr_id, m.get("id"), m.get("msgid"), m.get("sender"), m.get("sender_name"),
                            m.get("subject"), m.get("ts") or time.time(), m.get("intro"),
                            m.get("html"), m.get("text"), m.get("rcpt")))
        except sqlite3.IntegrityError:
            return None
        for a in attachments or []:
            data = a.get("content")
            self.run("""INSERT INTO attachments(message_id, remote_id, content_id, filename,
                                                 ctype, size, url, content)
                        VALUES(?,?,?,?,?,?,?,?)""",
                     (mid, a.get("remote_id"), a.get("content_id"), a.get("filename"),
                      a.get("ctype"), a.get("size") if a.get("size") is not None
                      else (len(data) if data else None), a.get("url"), data))
        return mid
