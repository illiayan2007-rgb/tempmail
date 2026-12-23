# TempMail Desktop

Десктопный клиент для временных email-адресов на Windows: один интерфейс поверх
трёх разных источников почты. Не сайт — обычное окно (pywebview), все данные лежат
локально в SQLite.

![Python](https://img.shields.io/badge/python-3.9%2B-blue)

## Что умеет

- **Адреса в один клик** через API-сервисы (mail.tm, temp-mail.org) — без регистрации.
- **Свой домен** через IMAP с catch-all: любой ящик `что-угодно@мойдомен.ru`
  приходит в один входящий, приложение раскладывает письма по адресу из `To:`.
- **Plus-alias** для Gmail / Outlook / Яндекс: `user+shop1@gmail.com`,
  `user+shop2@outlook.com` — письма падают в один ящик и группируются по адресу.
- **Вход через Google (OAuth2)** — без пароля приложения и без 2FA-паролей:
  loopback + PKCE, refresh-токен в Credential Manager, IMAP через XOAUTH2.
- Три панели: адреса → письма → письмо. Поиск, вложения (сохранение/просмотр),
  экспорт письма в `.eml`, закрепление адресов, системные уведомления Windows.
- Пароли IMAP-аккаунтов хранятся в **Windows Credential Manager** через `keyring`,
  а не в базе и не в конфигах.

## Как это работает

Три источника — три разных способа получить письмо:

| Источник | Как получаем почту | Настройка |
|---|---|---|
| API-сервисы (`mail.tm`, `temp-mail.org`) | `POST /accounts` создаёт ящик, `GET /messages` забирает письма по токену | не нужна |
| Свой домен (catch-all) | IMAP-логин в ящик, куда MX домена сваливает всю почту; адрес получателя берётся из `Delivered-To` / `To` | домен + ящик с catch-all |
| Gmail / Outlook / Яндекс (plus-alias) | IMAP-логин в свой обычный ящик; адрес с `+тегом` разбирается из заголовков | включить IMAP в почте + пароль приложения |
| Gmail через OAuth2 | Вход в Google в браузере (loopback + PKCE), refresh-токен → access-токен → `AUTHENTICATE XOAUTH2` | свой OAuth client типа Desktop (или кнопка «Войти через Google») |

Схема работы:

```
ui/index.html + app.js  ──(pywebview js_api)──>  main.py
                                                   │
                        ┌──────────────────────────┼──────────────────────────┐
                        │                          │                          │
                   mailtm.py                  imap_source.py            tempmailorg.py
                 (mail.tm API)              (IMAP catch-all/plus)      (temp-mail.org API)
                        │                          │                          │
                        │                    google_oauth.py                   │
                        │                  (XOAUTH2 для Gmail)                 │
                        └──────────────────────────┴──────────────────────────┘
                                                   │
                                              db.py (SQLite: data/data.db)
```

- `providers.py` собирает список доступных источников и группирует их для выпадающего меню.
- `secrets_store.py` — обёртка над `keyring`: пароли IMAP и refresh-токены OAuth не попадают в SQLite.
- `notify.py` — тосты Windows (`windows-toasts`) о новом письме.
- `main.py` — вся логика приложения и мост `js_api` для фронтенда.

**Почему нельзя «просто вписать любой домен»:** куда доедет письмо, решает MX-запись
домена. Если домен не твой, письмо отобьётся и ты его не увидишь. Поэтому «бесконечные»
адреса возможны только на своём домене (catch-all) или как алиасы своего ящика.
Подробнее — в [PLAN.md](PLAN.md) и [DOMAIN_SETUP.md](DOMAIN_SETUP.md).

## Запуск из исходников

Нужен Python 3.9+ (проверено на 3.14) и Windows.

```bat
cd D:\tempmail
py -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
run.bat
```

`run.bat` запускает `main.py` через `pythonw.exe` — без чёрного окна консоли.
Первый запуск создаст `data\data.db` (база с адресами и письмами).

## Сборка exe

```bat
build.bat
```

PyInstaller собирает `--onefile --windowed` в `TempMail.exe` рядом с проектом.
Папка `data\` остаётся снаружи exe — база не теряется при пересборке.

## Структура

```
tempmail/
├─ main.py            точка входа + js_api для UI
├─ db.py              SQLite: аккаунты, адреса, письма, вложения, настройки
├─ providers.py       список источников для меню
├─ mailtm.py          клиент API mail.tm
├─ tempmailorg.py     клиент API temp-mail.org
├─ imap_source.py     IMAP: catch-all и plus-alias, разбор MIME
├─ google_oauth.py    вход через Google: loopback + PKCE, XOAUTH2, refresh-токен
├─ secrets_store.py   пароли и OAuth-токены в Windows Credential Manager (keyring)
├─ notify.py          тосты Windows о новых письмах
├─ make_icon.py       генерация иконки (Pillow)
├─ make_shortcut.ps1  ярлык на рабочем столе
├─ run.bat            запуск из venv
├─ build.bat          сборка exe (PyInstaller)
├─ ui/                интерфейс: index.html, app.js, style.css, иконки
├─ data/              api_domains.json, mailtm_spec.json (data.db — локальная, не в git)
├─ test_p1.py         тесты источника mail.tm
├─ test_p3.py         тесты IMAP-разбора
├─ test_oauth.py      тесты OAuth без сети (PKCE, колбэк, id_token)
└─ smoke_test.py      быстрая проверка импортов и БД
```

## Тесты

```bat
.venv\Scripts\python.exe test_p1.py
.venv\Scripts\python.exe test_p3.py
.venv\Scripts\python.exe smoke_test.py
```

`test_p1.py` и `test_p3.py` ходят в сеть (mail.tm, IMAP), `smoke_test.py` — офлайн.

## Безопасность

- Пароли IMAP — только в Credential Manager, в git и в базе их нет.
- `data/data.db` содержит токены API и адреса — исключён из репозитория.
- Приложение не отправляет данные никуда, кроме самих почтовых сервисов.

## Ограничения

- Windows-only (уведомления, keyring, иконка).
- Сервисы `mail.tm` / `temp-mail.org` — чужие домены, многие сайты их блокируют.
- Адреса на API-сервисах живут, пока сервис их не удалит: это не постоянная почта.
