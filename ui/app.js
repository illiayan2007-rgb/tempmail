const $ = (s) => document.querySelector(s);
const S = { sources: [], accounts: [], addresses: [], addrId: null, msgs: [], msg: null, prefs: { ttl_hours: 0 } };
let booted = false;
let busy = false;
let firstTick = true;

const esc = (s) => String(s == null ? '' : s)
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;');

/* Иконки — инлайн SVG (Feather, MIT): тянутся цветом текста, не зависят от шрифтов */
const ICONS = {
  mail: '<rect x="2" y="4" width="20" height="16" rx="2"/><path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>',
  copy: '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
  pin: '<path d="m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5"/><path d="M12 15V3"/>',
  clip: '<path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
};
const ico = (n, cls = '') =>
  `<svg class="ico${cls ? ' ' + cls : ''}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[n] || ''}</svg>`;

function paintIcons() {
  document.querySelectorAll('[data-ico]').forEach((el) => { el.innerHTML = ico(el.dataset.ico); });
}

const when = (ts) => ts ? new Date(ts * 1000).toLocaleString('ru-RU',
  { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '';

function api() { return window.pywebview.api; }

function copyText(text, el) {
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.style.position = 'fixed';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  ta.select();
  try { document.execCommand('copy'); } catch (e) {}
  ta.remove();
  if (el) {
    const old = el.innerHTML;
    el.innerHTML = ico('check');
    setTimeout(() => { el.innerHTML = old; }, 900);
  }
}

/* ---------------- boot ---------------- */
async function boot() {
  if (booted) return;
  booted = true;
  const b = await api().bootstrap();
  S.sources = b.sources || [];
  S.accounts = b.accounts || [];
  S.addresses = b.addresses || [];
  S.prefs = b.prefs || S.prefs;
  $('#f-ttl').value = S.prefs.ttl_hours || 0;
  fillSources();
  renderAccounts();
  renderAddresses();
  if (S.addresses.length) selectAddress(S.addresses[0].id);
  setStatus(b.error);
  setInterval(tick, 3000);
  const pending = await api().pending_open();
  if (pending && pending.msg) window.__openMsg(pending.addr, pending.msg);
}

function setStatus(err) {
  $('#status').textContent = err ? '⚠ ' + err : '';
}

/* ---------------- sources ---------------- */
function fillSources(list) {
  if (list) S.sources = list;
  const sel = $('#source');
  const cur = sel.value;
  const order = [];
  const byGroup = new Map();
  for (const s of S.sources) {
    if (!byGroup.has(s.group)) { byGroup.set(s.group, []); order.push(s.group); }
    byGroup.get(s.group).push(s);
  }
  sel.innerHTML = order.map((g) => `<optgroup label="${esc(g)}">${
    byGroup.get(g).map((s) => `<option value="${esc(s.key)}">${esc(s.label)}</option>`).join('')
  }</optgroup>`).join('') || '<option value="">нет источников</option>';
  if ([...sel.options].some((o) => o.value === cur)) sel.value = cur;
  updatePrefixHint();
}

function currentSource() {
  return S.sources.find((s) => s.key === $('#source').value) || { kind: 'api', key: '' };
}

function updatePrefixHint() {
  const imap = currentSource().kind === 'imap';
  $('#prefix').disabled = !imap;
  $('#prefix').placeholder = imap ? 'имя (пусто = авто)' : 'сервис сгенерит сам';
}

$('#source').addEventListener('change', updatePrefixHint);

/* ---------------- addresses ---------------- */
function renderAddresses() {
  $('#addr-count').textContent = S.addresses.length ? `(${S.addresses.length})` : '';
  $('#addr-list').innerHTML = S.addresses.map((a) => `
    <li data-id="${a.id}" class="${a.id === S.addrId ? 'sel' : ''}${a.pinned ? ' pinned' : ''}">
      <div class="addr-email" title="${esc(a.email)}">${esc(a.email)}</div>
      <div class="addr-sub">${esc(a.service || a.kind)} · ${a.total || 0} писем${
        a.unread ? `<span class="badge">${a.unread}</span>` : ''}</div>
      <button class="copy pin" data-pin="${a.id}" title="${a.pinned ? 'Открепить' : 'Закрепить'}">${ico('pin')}</button>
      <button class="copy" data-copy="${esc(a.email)}" title="Копировать">${ico('copy')}</button>
      <button class="copy del" data-del="${a.id}" title="Удалить адрес">${ico('x')}</button>
    </li>`).join('') || `<li class="empty-hint">
      <div>Адресов пока нет</div>
      <button class="primary" data-open-acc>⚙ Подключить свою почту</button>
      <div class="dim">или жми «+ Новый адрес» — сервис выбирается в меню сверху</div>
    </li>`;
}

$('#addr-list').addEventListener('click', async (e) => {
  if (e.target.closest('[data-open-acc]')) { openModal(); return; }
  const del = e.target.closest('[data-del]');
  if (del) { e.stopPropagation(); deleteAddress(+del.dataset.del); return; }
  const pin = e.target.closest('[data-pin]');
  if (pin) {
    e.stopPropagation();
    const id = +pin.dataset.pin;
    const cur = S.addresses.find((x) => x.id === id);
    const r = await api().pin_address(id, !(cur && cur.pinned));
    if (r && r.addresses) { S.addresses = r.addresses; renderAddresses(); }
    return;
  }
  const cp = e.target.closest('[data-copy]');
  if (cp) { e.stopPropagation(); copyText(cp.dataset.copy, cp); return; }
  const li = e.target.closest('li[data-id]');
  if (li) selectAddress(+li.dataset.id);
});

async function deleteAddress(id) {
  const r = await api().delete_address(id);
  fillSources(r.sources);
  S.addresses = S.addresses.filter((a) => a.id !== id);
  if (S.addrId === id) {
    S.addrId = null; S.msgs = []; S.msg = null;
    renderMessages(); showReader(null);
    if (S.addresses.length) selectAddress(S.addresses[0].id);
  }
  renderAddresses();
}

async function selectAddress(id) {
  S.addrId = id;
  S.msg = null;
  showReader(null);
  renderAddresses();
  S.msgs = await api().messages(id);
  renderMessages();
  const first = S.msgs.find((m) => !m.seen) || S.msgs[0];
  if (first) openMessage(first.id);
}

/* ---------------- messages ---------------- */
function visibleMsgs() {
  const q = ($('#q').value || '').trim().toLowerCase();
  if (!q) return S.msgs;
  return S.msgs.filter((m) => [m.subject, m.sender, m.sender_name, m.intro]
    .some((v) => (v || '').toLowerCase().includes(q)));
}

function renderMessages() {
  const addr = S.addresses.find((a) => a.id === S.addrId);
  $('#inbox-title').textContent = addr ? `Письма · ${addr.email}` : 'Письма';
  const rows = visibleMsgs();
  const empty = $('#q').value.trim() ? 'ничего не найдено' : 'пусто — ждём письмо';
  $('#msg-list').innerHTML = rows.map((m) => `
    <li data-mid="${m.id}" class="${m.seen ? '' : 'unread'} ${S.msg && S.msg.id === m.id ? 'sel' : ''}">
      <div class="msg-top">
        <div class="msg-from">${esc(m.sender_name || m.sender || '—')}</div>
        <div class="msg-time">${when(m.ts)}</div>
      </div>
      <div class="msg-sub">${esc(m.subject || '(без темы)')}</div>
    </li>`).join('') || `<li class="dim" style="cursor:default">${empty}</li>`;
}

$('#q').addEventListener('input', renderMessages);

$('#msg-list').addEventListener('click', (e) => {
  const li = e.target.closest('li[data-mid]');
  if (li) openMessage(+li.dataset.mid);
});

async function openMessage(id) {
  const m = await api().message(id);
  if (!m) return;
  S.msg = m;
  const row = S.msgs.find((x) => x.id === id);
  if (row) row.seen = 1;
  renderMessages();
  showReader(m);
}

/* клик по тосту Windows: tempmail:open?addr=..&msg=.. */
window.__openMsg = async (addrId, msgId) => {
  try {
    await api().focus();
    if (addrId && S.addresses.some((a) => a.id === addrId)) await selectAddress(addrId);
    if (msgId) await openMessage(msgId);
  } catch (e) {}
};

/* ---------------- reader ---------------- */
const sizeStr = (n) => !n ? '' : n < 1024 ? `${n} Б`
  : n < 1048576 ? `${Math.round(n / 1024)} КБ` : `${(n / 1048576).toFixed(1)} МБ`;

function showReader(m) {
  const empty = $('#empty'), reader = $('#reader');
  if (!m) { empty.hidden = false; reader.hidden = true; return; }
  empty.hidden = true;
  reader.hidden = false;

  const rawHtml = m.html || '';
  const text = m.text || stripTags(rawHtml);
  const codes = [...new Set((text.match(/(?<!\d)\d{4,8}(?!\d)/g) || []))].slice(0, 4);
  const links = [...new Set((text.match(/https?:\/\/[^\s"'<>)\]]+/g) || []))].slice(0, 4);

  const chips = [
    ...codes.map((c) => `<span class="chip"><b>${esc(c)}</b><button data-copy="${esc(c)}" title="Копировать">${ico('copy')}</button></span>`),
    ...links.map((u) => `<span class="chip"><a href="#" data-url="${esc(u)}">${esc(u)}</a>
        <button data-copy="${esc(u)}" title="Копировать">${ico('copy')}</button></span>`),
  ].join('');

  // inline-картинки: cid: -> data:, чтобы не было битых иконок
  const BLANK = 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7';
  const usedCid = new Set();
  const pending = [];
  let body = rawHtml ? sanitize(rawHtml) : '';
  for (const a of m.attachments || []) {
    if (!a.content_id) continue;
    const ref = 'cid:' + a.content_id;
    if (a.data_uri) {
      if (rawHtml.includes(ref)) usedCid.add(a.content_id);
      body = body.split(ref).join(a.data_uri);
    } else if (rawHtml.includes(ref) && (a.local || a.url)) {
      usedCid.add(a.content_id);       // подтянем по ссылке и не дублируем в списке файлов
      pending.push(a);
    }
  }
  // неразрешённый cid — прозрачный пиксель вместо битой картинки
  body = body.replace(/src\s*=\s*["']cid:[^"']*["']/gi, `src="${BLANK}"`);

  const atts = (m.attachments || []).filter((a) => !usedCid.has(a.content_id));
  const attsHtml = atts.length ? `<div class="atts">${atts.map((a) => `
      <span class="att">${ico('clip')} <b>${esc(a.filename)}</b>
        <span class="dim">${esc(sizeStr(a.size))}</span>
        ${(a.local || a.url) ? `<button data-att="${a.id}" title="Сохранить в Загрузки">${ico('download')}</button>` : ''}</span>`).join('')}</div>` : '';

  reader.innerHTML = `
    <div class="reader-head">
      <div class="reader-top">
        <h1 class="reader-subj">${esc(m.subject || '(без темы)')}</h1>
        <button class="ghost" data-export="${m.id}" title="Сохранить письмо в Загрузки">${ico('download')}</button>
      </div>
      <div class="reader-meta">
        <span>от <b>${esc(m.sender_name ? `${m.sender_name} <${m.sender}>` : m.sender || '—')}</b></span>
        <span>${when(m.ts)}</span>
        ${m.rcpt ? `<span>кому <b>${esc(m.rcpt)}</b></span>` : ''}
      </div>
    </div>
    ${chips ? `<div class="chips">${chips}</div>` : ''}
    ${attsHtml}
    <div class="body">${body || `<pre>${esc(m.text || m.intro || '')}</pre>`}</div>`;

  // картинки по cid есть только ссылкой (mail.tm): дотягиваем и подставляем
  if (pending.length) {
    const box = reader.querySelector('.body');
    (async () => {
      for (const a of pending) {
        try {
          const r = await api().inline_attachment(a.id);
          if (r && r.ok) box.innerHTML = box.innerHTML.split('cid:' + a.content_id).join(r.uri);
        } catch (e) {}
      }
    })();
  }
}

function stripTags(h) {
  return (h || '').replace(/<style[\s\S]*?<\/style>/gi, ' ').replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&').replace(/\s+/g, ' ');
}

function sanitize(html) {
  return html
    // <style> из письма перекрасил бы всё окно: инлайн-стили остаются, теги уходят
    .replace(/<(script|style|iframe|object|embed|link|meta|form)[\s\S]*?<\/\1>/gi, '')
    .replace(/<(script|style|iframe|object|embed|link|meta)[^>]*>/gi, '')
    .replace(/\son\w+\s*=\s*"[^"]*"/gi, '')
    .replace(/\son\w+\s*=\s*'[^']*'/gi, '')
    .replace(/\son\w+\s*=\s*[^\s>]+/gi, '');
}

$('#reader').addEventListener('click', async (e) => {
  const cp = e.target.closest('[data-copy]');
  if (cp) { e.preventDefault(); copyText(cp.dataset.copy, cp); return; }

  const att = e.target.closest('[data-att]');
  if (att) {
    e.preventDefault();
    const r = await api().save_attachment(+att.dataset.att);
    if (r.ok) showToast('Сохранено: ' + r.path); else setStatus(r.error);
    return;
  }

  const ex = e.target.closest('[data-export]');
  if (ex) {
    e.preventDefault();
    const r = await api().export_message(+ex.dataset.export);
    if (r.ok) showToast('Письмо: ' + r.path); else setStatus(r.error);
    return;
  }

  const a = e.target.closest('a[href]');
  if (a) {
    const url = a.dataset.url || a.getAttribute('href');
    if (url && url !== '#') { e.preventDefault(); api().open_url(url); }
  }
});

/* ---------------- тост ---------------- */
let toastTimer = null;
function showToast(text) {
  const el = $('#toast');
  el.textContent = text;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 6000);
}

/* ---------------- toolbar ---------------- */
$('#new').addEventListener('click', async () => {
  const btn = $('#new');
  btn.disabled = true;
  btn.textContent = '… создаю';
  const r = await api().new_address($('#source').value, $('#prefix').value);
  btn.disabled = false;
  btn.textContent = '+ Новый адрес';
  if (r.ok) {
    $('#prefix').value = '';
    fillSources(r.sources);
    S.addresses = (await api().addresses()).addresses;
    renderAddresses();
    selectAddress(r.address.id);
    setStatus('');
  } else {
    setStatus(r.error);
    if ((r.error || '').includes('не подключён')) {
      openModal();
      formMsg(r.error, 'err');
    }
  }
});

async function tick() {
  if (busy) return;
  busy = true;
  try {
    const before = new Map(S.addresses.map((x) => [x.id, x.unread || 0]));
    const a = await api().addresses();
    if (JSON.stringify(a.addresses) !== JSON.stringify(S.addresses)) {
      S.addresses = a.addresses;
      if (S.addrId && !S.addresses.some((x) => x.id === S.addrId)) {
        S.addrId = null; S.msgs = []; renderMessages(); showReader(null);
      }
      renderAddresses();
    }
    if (a.sources && a.sources.length !== S.sources.length) fillSources(a.sources);
    if (S.addrId) {
      const msgs = await api().messages(S.addrId);
      if (JSON.stringify(msgs) !== JSON.stringify(S.msgs)) {
        S.msgs = msgs;
        renderMessages();
      }
    }
    if (!firstTick) {
      for (const addr of a.addresses) {
        if ((addr.unread || 0) <= (before.get(addr.id) || 0)) continue;
        const list = await api().messages(addr.id);
        const fresh = list.find((m) => !m.seen) || list[0];
        if (!fresh) continue;
        // тост Windows; клик по нему откроет именно это письмо
        const r = await api().notify(fresh.subject || '(без темы)',
          fresh.sender_name || fresh.sender || '', addr.id, fresh.id);
        if (!r.ok) {
          showToast('Новое письмо: ' + (fresh.subject || '(без темы)'));
          api().flash();
        }
      }
    }
    firstTick = false;
    const st = await api().status();
    setStatus(st.error);
  } finally {
    busy = false;
  }
}

/* ---------------- аккаунты (модалка) ---------------- */
function openModal() {
  $('#modal').hidden = false;
  $('#f-ttl').value = S.prefs.ttl_hours || 0;
  $('#g-id').value = $('#g-id').value || S.prefs.google_client_id || '';
  $('#g-secret').value = $('#g-secret').value || S.prefs.google_client_secret || '';
  refreshAccounts();
}

function closeModal() { $('#modal').hidden = true; }

function renderAccounts() {
  if ($('#acc-box').hidden) {
    $('#acc-toggle').textContent = S.accounts.length
      ? `Подключённые ящики (${S.accounts.length})`
      : 'Подключённые ящики';
  }
  $('#acc-list').innerHTML = S.accounts.map((a) => `
    <div class="acc-row">
      <div class="who">${esc(a.email)}<div class="meta">${esc(a.host)} · ${esc(a.domain)} · ${esc(
        a.mode === 'plus' ? 'plus-alias' : 'catch-all')}</div></div>
      <button class="x" data-acc="${a.id}" title="Удалить аккаунт">${ico('x')}</button>
    </div>`).join('') || '<div class="dim" style="font-size:12px">пока пусто — временные адреса работают без настройки</div>';
}

/* Технические блоки модалки — свёрнуты, открываются ссылкой */
function bindToggle(btnId, boxId, openText, closeText) {
  const btn = $(btnId);
  btn.addEventListener('click', () => {
    const box = $(boxId);
    box.hidden = !box.hidden;
    btn.textContent = box.hidden ? openText : closeText;
  });
}
bindToggle('#acc-toggle', '#acc-box', 'Подключённые ящики', 'Скрыть ящики');
bindToggle('#g-adv-toggle', '#g-adv', 'Дополнительно: Client ID и secret',
           'Скрыть Client ID и secret');

async function refreshAccounts() {
  const r = await api().accounts();
  S.accounts = r.accounts || [];
  renderAccounts();
}

$('#acc-list').addEventListener('click', async (e) => {
  const x = e.target.closest('[data-acc]');
  if (!x) return;
  const r = await api().delete_account(+x.dataset.acc);
  S.accounts = r.accounts || [];
  renderAccounts();
  fillSources(r.sources);
  S.addresses = (await api().addresses()).addresses;
  renderAddresses();
});

$('#settings').addEventListener('click', openModal);
$('#f-cancel').addEventListener('click', closeModal);
$('#modal').addEventListener('click', (e) => { if (e.target.id === 'modal') closeModal(); });

function formCfg() {
  return {
    email: $('#f-email').value.trim(),
    password: $('#f-pass').value,
    host: $('#f-host').value.trim(),
    port: $('#f-port').value.trim(),
    folder: $('#f-folder').value.trim(),
    domain: $('#f-domain').value.trim(),
    mode: $('#f-mode').value,
  };
}

function formMsg(text, cls) {
  const el = $('#f-msg');
  el.textContent = text || '';
  el.className = 'form-msg ' + (cls || '');
}

// пресеты почт: хост и режим подставляются сами
const PRESETS = {
  'gmail.com': { host: 'imap.gmail.com', mode: 'plus', domain: 'gmail.com',
    note: 'Gmail: нужен app password (аккаунт Google → Безопасность → Пароли приложений).' },
  'googlemail.com': { host: 'imap.gmail.com', mode: 'plus', domain: 'gmail.com',
    note: 'googlemail.com — тот же ящик, что gmail.com. Нужен app password.' },
  'yandex.ru': { host: 'imap.yandex.ru', mode: 'plus', domain: 'yandex.ru',
    note: 'Яндекс: включи «Пароли приложений» в настройках почты и возьми оттуда пароль.' },
  'ya.ru': { host: 'imap.yandex.ru', mode: 'plus', domain: 'yandex.ru',
    note: 'ya.ru — тот же ящик, что yandex.ru. Нужен пароль приложения.' },
  'yandex.com': { host: 'imap.yandex.com', mode: 'plus', domain: 'yandex.com',
    note: 'Яндекс: включи «Пароли приложений» в настройках почты.' },
  'outlook.com': { host: 'outlook.office365.com', mode: 'plus', domain: 'outlook.com',
    note: 'Outlook: обычный пароль не подойдёт — нужен вход через OAuth (P2).' },
  'hotmail.com': { host: 'outlook.office365.com', mode: 'plus', domain: 'hotmail.com',
    note: 'Outlook: обычный пароль не подойдёт — нужен вход через OAuth (P2).' },
  'live.com': { host: 'outlook.office365.com', mode: 'plus', domain: 'live.com',
    note: 'Outlook: обычный пароль не подойдёт — нужен вход через OAuth (P2).' },
  'msn.com': { host: 'outlook.office365.com', mode: 'plus', domain: 'msn.com',
    note: 'Outlook: обычный пароль не подойдёт — нужен вход через OAuth (P2).' },
};

$('#f-email').addEventListener('blur', () => {
  const addr = $('#f-email').value.trim().toLowerCase();
  if (!addr.includes('@')) return;
  const p = PRESETS[addr.split('@').pop()];
  if (!p) return;
  if (!$('#f-host').value) $('#f-host').value = p.host;
  $('#f-mode').value = p.mode;
  if (!$('#f-domain').value) $('#f-domain').value = p.domain;
  formMsg(p.note, '');
});

$('#g-login').addEventListener('click', async () => {
  let id = $('#g-id').value.trim();
  const msg = $('#g-msg');
  const say = (text, cls) => { msg.textContent = text || ''; msg.className = 'form-msg ' + (cls || ''); };

  if (!id && S.prefs.google_client_id) {
    id = S.prefs.google_client_id;
    $('#g-id').value = id;
  }
  if (!id) {  // ключей ещё нет — показываем поля, иначе кнопка «мертва» без объяснений
    $('#g-adv').hidden = false;
    $('#g-adv-toggle').textContent = 'Скрыть Client ID и secret';
    say('один раз вставь Client ID из Google Cloud Console (тип Desktop)', 'err');
    $('#g-id').focus();
    return;
  }
  say('открываю браузер…');
  try {
    const r = await api().google_start(id, $('#g-secret').value.trim(),
      $('#f-email').value.trim());
    if (!r.ok) {
      say(r.error, 'err');
      return;
    }
  } catch (e) {
    say('ошибка вызова: ' + e, 'err');
    return;
  }
  const started = Date.now();
  const poll = async () => {
    let st;
    try {
      st = await api().google_status();
    } catch (e) {
      say('ошибка опроса: ' + e, 'err');
      return;
    }
    if (st.error) {
      say(st.error, 'err');
      return;
    }
    if (st.done) {
      say('Google подключён: ' + st.email + ' — источник уже в меню', 'ok');
      S.prefs.google_client_id = id;
      S.prefs.google_client_secret = $('#g-secret').value.trim();
      S.accounts = st.accounts || [];
      renderAccounts();
      fillSources(st.sources || []);
      S.addresses = (await api().addresses()).addresses;
      renderAddresses();
      return;
    }
    say(st.stage || 'жду…');
    if (Date.now() - started > 300000) {
      say('вход не завершён — нажми кнопку и попробуй снова', 'err');
      return;
    }
    setTimeout(poll, 800);
  };
  setTimeout(poll, 700);
});

$('#f-ttl').addEventListener('change', async () => {
  const r = await api().set_prefs({ ttl_hours: +$('#f-ttl').value || 0 });
  if (r.ok) {
    S.prefs = r.prefs;
    formMsg(r.prefs.ttl_hours ? `автоудаление: через ${r.prefs.ttl_hours} ч` : 'автоудаление выключено', 'ok');
  } else {
    formMsg(r.error, 'err');
  }
});

$('#f-test').addEventListener('click', async () => {
  formMsg('проверяю…');
  const r = await api().test_imap(formCfg());
  formMsg(r.ok ? r.message : r.error, r.ok ? 'ok' : 'err');
});

$('#f-save').addEventListener('click', async () => {
  formMsg('сохраняю…');
  const r = await api().add_imap_account(formCfg());
  if (r.ok) {
    formMsg(r.keyring ? 'готово, пароль в Credential Manager' : 'готово, пароль сохранён в файле настроек', 'ok');
    $('#f-pass').value = '';
    S.accounts = r.accounts || [];
    renderAccounts();
    fillSources(r.sources);
    S.addresses = (await api().addresses()).addresses;
    renderAddresses();
  } else {
    formMsg(r.error, 'err');
  }
});

window.addEventListener('pywebviewready', boot);
if (window.pywebview && window.pywebview.api) boot();
paintIcons();
