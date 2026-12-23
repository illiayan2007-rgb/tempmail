"""Живой смоук-тест: домен -> аккаунт -> логин -> fetch -> удаление. Нужен интернет."""
import os
import tempfile

import db as dbmod
import mailtm


def main():
    path = os.path.join(tempfile.gettempdir(), "tempmail_smoke.db")
    if os.path.exists(path):
        os.remove(path)
    d = dbmod.DB(path)

    doms = mailtm.domains()
    assert doms, "mail.tm не отдал ни одного домена"
    acc = mailtm.create_account(doms[0])
    assert "@" in acc["address"], acc

    row = d.add_address("mailtm", acc["address"], acc)
    assert row["email"] == acc["address"]
    assert d.addresses()[0]["total"] == 0

    tok = mailtm.login(acc["address"], acc["password"])
    assert tok and tok.count(".") == 2, "токен не похож на JWT"
    mailtm.fetch(tok, row["id"], d)

    # дедуп: второй прогон не должен размножить письма
    before = len(d.messages(row["id"]))
    mailtm.fetch(tok, row["id"], d)
    assert len(d.messages(row["id"])) == before, "дубли писем"

    mailtm.delete_account(tok, acc["id"])
    d.delete_address(row["id"])
    assert d.addresses() == [], "адрес не удалился"
    print("OK:", acc["address"], "писем:", before)


if __name__ == "__main__":
    main()
