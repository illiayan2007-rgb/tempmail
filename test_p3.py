"""P3: вложения, TTL, экспорт и разбор ответов сервисов — без сети и без окна."""
import json
import os
import tempfile
import time

import db as dbmod
import mailtm
import tempmailorg

path = os.path.join(tempfile.gettempdir(), "tempmail_p3.db")
if os.path.exists(path):
    os.remove(path)
d = dbmod.DB(path)

# --- вложения: IMAP кладёт содержимое сразу, mail.tm — только ссылку ---
a1 = d.add_address("mailtm", "attach@x.com", {"service": "mail.tm", "password": "p"})
d.add_message(a1["id"], {"id": "m1", "subject": "code", "html": "<p>hi</p>"},
              attachments=[{"filename": "code.pdf", "ctype": "application/pdf",
                            "content_id": "cid@x", "content": b"%PDF-1.4"}])
m = d.message(1)
att = m["attachments"][0]
assert att["filename"] == "code.pdf" and att["local"] == 1, att
assert att["size"] == 8 and att["content_id"] == "cid@x", att
assert d.attachment(att["id"])["content"] == b"%PDF-1.4"

atts = mailtm._atts({"attachments": [{"id": "9", "filename": "a.pdf",
                                      "contentType": "application/pdf", "size": 10,
                                      "contentId": "<cid1@mail>",
                                      "downloadUrl": "https://api.mail.tm/files/9"}]})
assert atts[0]["url"].endswith("/files/9") and atts[0]["content_id"] == "cid1@mail", atts

# --- temp-mail.org: html приходит списком, время — ISO ---
assert tempmailorg._html_of({"html": ["<p>a</p>", "<p>b</p>"]}) == "<p>a</p>\n<p>b</p>"
assert 1.7e9 < tempmailorg._ts("2024-06-01T10:00:00Z") < 1.9e9

# --- TTL: под автоудаление попадают только временные адреса постарше срока ---
a2 = d.add_address("mailtm", "new@x.com", {"service": "mail.tm"})
a3 = d.add_address("imap", "inbox@mydomain.ru", {"mode": "catchall"})
old = time.time() - 48 * 3600
d.run("UPDATE addresses SET created = ? WHERE id IN (?, ?)", (old, a1["id"], a3["id"]))
cutoff = time.time() - 24 * 3600
ids = {r["id"] for r in d.old_addresses(cutoff)}
assert ids == {a1["id"]}, ids            # старый mailtm — да; свежий и свой домен — нет

# --- закрепление: адрес едет наверх и не попадает под TTL ---
d.set_pinned(a2["id"], True)
assert d.addresses()[0]["id"] == a2["id"], d.addresses()
assert a2["id"] not in {r["id"] for r in d.old_addresses(time.time() + 1)}, "закреплённый под TTL"
d.set_pinned(a2["id"], False)
assert d.old_addresses(time.time() + 1), "после открепления TTL снова видит адрес"

# --- настройки живут в БД ---
d.set_pref("ttl_hours", 24)
assert d.prefs()["ttl_hours"] == "24"
d.set_pref("ttl_hours", 0)

# --- удаление адреса отдаёт settings/token, иначе mail.tm-аккаунт не снести ---
row = d.delete_address(a2["id"])
assert row and json.loads(row["settings"])["service"] == "mail.tm", row

# --- ссылка тоста: tempmail:open?addr=..&msg=.. ---
import notify
assert notify.parse_link(notify.link(5, 42)) == {"addr": 5, "msg": 42}
assert notify.parse_link("https://example.com") is None
assert notify.parse_link("") is None

# --- googlemail и gmail — один ящик: второй адрес не создаётся ---
box = d.add_address("imap", "me@gmail.com", {"mode": "plus", "domain": "gmail.com"})
acc_id = box["account_id"]
first = d.ensure_address(acc_id, "me+t1@googlemail.com")
again = d.ensure_address(acc_id, "me+t1@gmail.com")
assert again["id"] == first["id"], "googlemail/gmail раздвоились"
assert again["email"] == "me+t1@googlemail.com", again["email"]

# --- старые дубли схлопываются при старте, письма переносятся ---
d.run("INSERT INTO addresses(account_id,email,created) VALUES(?,?,?)",
      (acc_id, "me+t2@gmail.com", time.time()))
d.run("INSERT INTO addresses(account_id,email,created) VALUES(?,?,?)",
      (acc_id, "me+t2@googlemail.com", time.time()))
keep = d.row("SELECT id FROM addresses WHERE email = 'me+t2@gmail.com'")["id"]
d.run("INSERT INTO messages(address_id,remote_id,subject,ts) VALUES(?,?,?,?)",
      (keep, "x1", "дубль", time.time()))
d._merge_alias_dupes()
rows = d.rows("SELECT id,email FROM addresses WHERE email LIKE 'me+t2@%'")
assert len(rows) == 1 and rows[0]["id"] == keep, rows
mid = d.row("SELECT id FROM messages WHERE address_id = ?", (keep,))["id"]
assert d.message(mid)["subject"] == "дубль"

print("OK: вложения, TTL-отбор, prefs, удаление с settings, ссылка тоста, googlemail/gmail")
