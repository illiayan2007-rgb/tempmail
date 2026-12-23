"""Проверка IMAP-источника без сети: фейковый ящик -> разбор -> раскладка по адресам."""
import os
import tempfile

import db as dbmod
import imap_source


def raw(to, sender="Steam <no-reply@steam.example>", subject="Код 884213", code="884213"):
    return (
        "From: " + sender + "\r\n"
        "To: " + to + "\r\n"
        "Subject: " + subject + "\r\n"
        "Date: Tue, 11 Nov 2025 10:00:00 +0000\r\n"
        "Message-ID: <" + to + "@example>\r\n"
        "MIME-Version: 1.0\r\n"
        "Content-Type: text/html; charset=utf-8\r\n"
        "\r\n"
        "<html><body><p>Твой код: <b>" + code + "</b></p>"
        "<p><a href=\"https://example.com/confirm\">подтвердить</a></p></body></html>\r\n"
    ).encode()


def raw_with_delivered(delivered, to):
    return (
        "Delivered-To: " + delivered + "\r\n"
        "From: GitHub <noreply@github.example>\r\n"
        "To: " + to + "\r\n"
        "Subject: Verify\r\n"
        "Date: Tue, 11 Nov 2025 10:05:00 +0000\r\n"
        "Message-ID: <x@example>\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        "\r\n"
        "code 123456\r\n"
    ).encode()


def raw_with_file(to):
    """multipart/mixed: html с cid-картинкой + pdf-вложение."""
    return (
        "From: Bank <no-reply@bank.example>\r\n"
        "To: " + to + "\r\n"
        "Subject: Счёт за ноябрь\r\n"
        "Date: Tue, 11 Nov 2025 10:10:00 +0000\r\n"
        "Message-ID: <f@example>\r\n"
        "MIME-Version: 1.0\r\n"
        'Content-Type: multipart/mixed; boundary="B1"\r\n'
        "\r\n"
        "--B1\r\n"
        'Content-Type: multipart/related; boundary="B2"\r\n'
        "\r\n"
        "--B2\r\n"
        'Content-Type: text/html; charset=utf-8\r\n'
        "\r\n"
        '<p>Счёт во вложении</p><img src="cid:logo123">\r\n'
        "--B2\r\n"
        'Content-Type: image/png\r\n'
        "Content-ID: <logo123>\r\n"
        "Content-Transfer-Encoding: base64\r\n"
        'Content-Disposition: inline; filename="logo.png"\r\n'
        "\r\n"
        "iVBORw0KGgo=\r\n"
        "--B2--\r\n"
        "--B1\r\n"
        'Content-Type: application/pdf; name="invoice.pdf"\r\n'
        "Content-Transfer-Encoding: base64\r\n"
        'Content-Disposition: attachment; filename="invoice.pdf"\r\n'
        "\r\n"
        "JVBERi0xLjQK\r\n"
        "--B1--\r\n"
    ).encode()


class FakeIMAP:
    """Минимальный двойник imaplib: только то, что зовёт imap_source."""

    def __init__(self, box):
        self.box = box

    def uid(self, cmd, *args):
        if cmd == "search":
            uids = sorted(self.box)
            return "OK", [b" ".join(str(u).encode() for u in uids)]
        if cmd == "fetch":
            uid = int(args[0])
            return "OK", [(b"meta", self.box[uid]), b")"]
        raise AssertionError(cmd)


def main():
    path = os.path.join(tempfile.gettempdir(), "tempmail_p1.db")
    if os.path.exists(path):
        os.remove(path)
    d = dbmod.DB(path)

    box = {
        1: raw("shop-1a2b@mydomain.ru"),
        2: raw_with_delivered("alias2@mydomain.ru", "inbox@mydomain.ru"),
        3: raw("user+netflix@gmail.com"),
    }
    acc_id = d.run("INSERT INTO accounts(kind,email,settings,created) VALUES('imap',?,?,?)",
                   ("inbox@mydomain.ru",
                    '{"domain":"mydomain.ru","mode":"catchall"}', 0))
    acc = d.row("SELECT * FROM accounts WHERE id = ?", (acc_id,))

    conn = FakeIMAP(box)
    added = imap_source.sync(conn, acc, d)
    assert added == 3, added

    got = {a["email"] for a in d.addresses()}
    assert "shop-1a2b@mydomain.ru" in got, got
    assert "alias2@mydomain.ru" in got, "Delivered-To должен побеждать To"
    assert "user+netflix@gmail.com" in got, got
    assert "inbox@mydomain.ru" not in got, "письмо ушло не в тот адрес"

    acc = d.row("SELECT * FROM accounts WHERE id = ?", (acc_id,))
    assert acc["last_uid"] == 3, acc["last_uid"]

    # повторный опрос — без дублей
    assert imap_source.sync(conn, acc, d) == 0, "дубли при повторном опросе"

    # тело письма разобрано и код на месте
    a = d.address_by_email("shop-1a2b@mydomain.ru")
    msgs = d.messages(a["id"])
    assert len(msgs) == 1
    full = d.message(msgs[0]["id"])
    assert "884213" in (full["html"] or ""), full["html"][:120]
    assert full["rcpt"] == "shop-1a2b@mydomain.ru"

    # plus-alias: база отдельно, тег отдельно
    assert imap_source.pick_rcpt(
        __import__("email").message_from_bytes(box[3]), "gmail.com") == "user+netflix@gmail.com"

    # ящик с историей: первый опрос берёт только свежий хвост, а не весь архив
    hist = {u: raw(f"old{u}@mydomain.ru") for u in range(101, 141)}
    acc2 = d.run("INSERT INTO accounts(kind,email,settings,created) VALUES('imap',?,?,?)",
                 ("inbox2@mydomain.ru", '{"domain":"mydomain.ru"}', 0))
    acc2 = d.row("SELECT * FROM accounts WHERE id = ?", (acc2,))
    got2 = imap_source.sync(FakeIMAP(hist), acc2, d)
    assert got2 == 20, f"первый опрос взял {got2} писем вместо 20"
    acc2 = d.row("SELECT * FROM accounts WHERE id = ?", (acc2["id"],))
    assert acc2["last_uid"] == 140, acc2["last_uid"]
    assert d.address_by_email("old101@mydomain.ru") is None, "старьё не должно импортироваться"
    assert d.address_by_email("old140@mydomain.ru") is not None

    print("OK: 3 письма разложены, дублей нет, first-sync берёт 20 из 40, last_uid =", acc["last_uid"])

    # вложения: pdf + inline-картинка с content-id
    acc3 = d.run("INSERT INTO accounts(kind,email,settings,created) VALUES('imap',?,?,?)",
                 ("billing@mydomain.ru", '{"domain":"mydomain.ru","mode":"catchall"}', 0))
    acc3 = d.row("SELECT * FROM accounts WHERE id = ?", (acc3,))
    assert imap_source.sync(FakeIMAP({1: raw_with_file("billing@mydomain.ru")}), acc3, d) == 1
    a = d.address_by_email("billing@mydomain.ru")
    full = d.message(d.messages(a["id"])[0]["id"])
    atts = {x["filename"]: x for x in full["attachments"]}
    assert set(atts) == {"invoice.pdf", "logo.png"}, atts
    assert atts["logo.png"]["content_id"] == "logo123", atts["logo.png"]
    assert atts["invoice.pdf"]["content_id"] is None
    assert d.attachment(atts["invoice.pdf"]["id"])["content"].startswith(b"%PDF")
    assert d.attachment(atts["logo.png"]["id"])["content"].startswith(b"\x89PNG")
    assert "cid:logo123" in (full["html"] or "")
    print("OK: вложения", ", ".join(f'{k} ({v["size"] if v["size"] else "?"} б)' for k, v in atts.items()))

    # удаление одного адреса не убивает общий IMAP-аккаунт (баг P1)
    d.ensure_address(acc3["id"], "extra@mydomain.ru")
    extra = d.address_by_email("extra@mydomain.ru")
    d.delete_address(extra["id"])
    assert d.address_by_email("extra@mydomain.ru") is None
    assert d.address_by_email("billing@mydomain.ru") is not None, "соседний адрес пропал"
    assert d.row("SELECT 1 AS x FROM accounts WHERE id = ?", (acc3["id"],)), "IMAP-аккаунт снесён"

    # автоудаление: только временные адреса, только старше срока
    import time
    old = d.add_address("mailtm", "old-temp@fldubai.com", {"service": "mail.tm", "id": "x"})
    d.run("UPDATE addresses SET created = 0 WHERE id = ?", (old["id"],))
    billing = d.address_by_email("billing@mydomain.ru")
    d.run("UPDATE addresses SET created = 0 WHERE id = ?", (billing["id"],))
    d.set_pref("ttl_hours", 12)
    assert d.prefs()["ttl_hours"] == "12"
    old_ids = {r["id"] for r in d.old_addresses(time.time() - 3600)}
    assert old["id"] in old_ids, "старый temp-адрес не попал под TTL"
    assert billing["id"] not in old_ids, "свой домен под TTL попасть не должен"
    d.delete_address(old["id"])
    assert d.address_by_email("old-temp@fldubai.com") is None

    # сохранение вложения и экспорт письма — через тот же API, что зовёт UI
    import main as app
    app.DB = d
    api = app.Api()
    saved = api.save_attachment(atts["invoice.pdf"]["id"])
    assert saved["ok"], saved
    assert open(saved["path"], "rb").read().startswith(b"%PDF")
    os.remove(saved["path"])
    exported = api.export_message(full["id"])
    assert exported["ok"], exported
    assert os.path.exists(exported["path"])
    os.remove(exported["path"])
    print("OK: вложение и письмо сохраняются на диск")

    # каталог источников: один пункт на сервис/аккаунт, домен — случайный
    import providers
    src = providers.sources(
        {"mail.tm": ["fldubai.com", "mail.tm"]},
        [{"id": 1, "email": "me@gmail.com", "domain": "gmail.com", "mode": "plus"},
         {"id": 2, "email": "inbox@mydomain.ru", "domain": "mydomain.ru", "mode": "catchall"}],
    )
    keys = [s["key"] for s in src]
    assert "api|mail.tm|" in keys, keys
    assert "imap|1|gmail.com" in keys and "imap|2|mydomain.ru" in keys, keys
    assert not any(k.startswith("pending|gmail") for k in keys), "Gmail подключён — заглушка лишняя"
    assert len([k for k in keys if k.startswith("pending|")]) == 2, "по одной заглушке на семейство"

    # googlemail.com — тот же ящик, outlook-домены — нет
    assert providers.alias_domains("gmail.com", "plus") == ["gmail.com", "googlemail.com"]
    assert providers.alias_domains("ya.ru", "plus") == ["yandex.ru", "ya.ru"]
    assert providers.alias_domains("outlook.com", "plus") == ["outlook.com"]
    assert providers.alias_domains("mydomain.ru", "catchall") == ["mydomain.ru"]
    print("OK: источников", len(src), "->", ", ".join(s["group"] for s in src))


if __name__ == "__main__":
    main()
