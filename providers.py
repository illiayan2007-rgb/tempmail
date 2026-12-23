"""Каталог источников адресов: api-сервисы и семейства доменов одного аккаунта."""

# сервисы с API «аккаунт на лету»
API_SERVICES = [
    {"name": "mail.tm", "base": "https://api.mail.tm", "domains": True},
    {"name": "temp-mail.org", "base": "https://web2.temp-mail.org", "domains": False},
]
API_BASE = {s["name"]: s["base"] for s in API_SERVICES}

# семейства для группировки в меню
FAMILIES = {
    "gmail": ("Gmail", ["gmail.com", "googlemail.com"]),
    "outlook": ("Outlook", ["outlook.com", "hotmail.com", "live.com", "msn.com"]),
    "yandex": ("Яндекс", ["yandex.ru", "ya.ru", "yandex.com"]),
}

# домены, которые ГАРАНТИРОВАННО ведут в тот же ящик, что и указанный.
# outlook/hotmail/live/msn — НЕ взаимозаменяемы: там нужен явный alias в аккаунте.
ALIAS_PAIRS = {
    "gmail.com": ["gmail.com", "googlemail.com"],
    "googlemail.com": ["gmail.com", "googlemail.com"],
    "yandex.ru": ["yandex.ru", "ya.ru"],
    "ya.ru": ["yandex.ru", "ya.ru"],
}

ORDER = [s["name"] for s in API_SERVICES] + ["Свой домен"] + [v[0] for v in FAMILIES.values()] + ["Подключить"]


def family_of(domain):
    domain = (domain or "").lower()
    for key, (_, domains) in FAMILIES.items():
        if domain in domains:
            return key
    return None


def alias_domains(domain, mode):
    """Домены, на которых можно сделать адрес этому аккаунту."""
    domain = (domain or "").lower()
    if mode != "plus":
        return [domain]
    return list(ALIAS_PAIRS.get(domain, [domain]))


def sources(api_domains, imap_accounts):
    """Один пункт на сервис/аккаунт — домен выбирается случайно при создании."""
    out = []

    for svc in API_SERVICES:
        name = svc["name"]
        doms = api_domains.get(name) or []
        if svc["domains"] and not doms:
            continue
        label = ", ".join("@" + d for d in doms[:3]) if doms else "домен выдаётся случайно"
        out.append({"key": f"api|{name}|", "group": name, "kind": "api",
                    "domain": "", "label": label})

    covered = set()
    for acc in imap_accounts:
        domain = (acc["domain"] or "").lower()
        fam = family_of(domain)
        plus = acc["mode"] == "plus"
        group = FAMILIES[fam][0] if (plus and fam) else "Свой домен"
        if plus and fam:
            covered.add(fam)
        aliases = alias_domains(domain, acc["mode"])
        label = "@" + domain
        if len(aliases) > 1:
            label += " или " + ", ".join("@" + d for d in aliases if d != domain)
        out.append({"key": f"imap|{acc['id']}|{domain}", "group": group, "kind": "imap",
                    "domain": domain, "label": label})

    for fam, (title, doms) in FAMILIES.items():
        if fam in covered:
            continue
        # не подключён — одна строка на семейство, а не по строке на каждый домен
        out.append({"key": f"pending|{fam}|", "group": "Подключить", "kind": "pending",
                    "domain": doms[0], "label": f"{title} — подключить"})

    rank = {name: i for i, name in enumerate(ORDER)}
    out.sort(key=lambda s: rank.get(s["group"], 99))
    return out
