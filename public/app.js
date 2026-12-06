'use strict';
// todo — one file, no framework. Server: server.py. Data: GET/POST/PATCH /api.

const LS = {get(k){try{return localStorage.getItem(k)}catch{return null}}, set(k,v){try{localStorage.setItem(k,v)}catch{}}, del(k){try{localStorage.removeItem(k)}catch{}}};
const S = {auth: null, board: null, rev: null, sel: null, editing: null, more: {}, filter: {project: null, quick: false, agent: false, overdue: false, q: ''}, undo: null, drag: null};
const mq = matchMedia('(max-width:759px)');
const DAY = 864e5;
const WD = ['sun','mon','tue','wed','thu','fri','sat'];
const MON = ['jan','feb','mar','apr','may','jun','jul','aug','sep','oct','nov','dec'];

// ---------- tiny DOM helper
function h(tag, a, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(a || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'text') el.textContent = v;
    else if (k === 'value') el.value = v;
    else if (k === 'style') Object.assign(el.style, v);
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k in el && typeof v !== 'string') el[k] = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const c of kids.flat(Infinity)) if (c != null && c !== false) el.append(c.nodeType ? c : String(c));
  return el;
}
const $ = (s, r = document) => r.querySelector(s);

// ---------- dates & formats
const pad = n => String(n).padStart(2, '0');
const ymd = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const today0 = () => { const d = new Date(); d.setHours(0, 0, 0, 0); return d; };
const parseYmd = s => { const [y, m, d] = s.split('-').map(Number); return new Date(y, m - 1, d); };
const daysUntil = s => Math.round((parseYmd(s) - today0()) / DAY);
const daysSince = iso => Math.max(0, Math.floor((today0() - new Date(new Date(iso).setHours(0, 0, 0, 0))) / DAY));
const effortTxt = m => m < 60 ? `${m}m` : `${Math.floor(m / 60)}h${m % 60 ? pad(m % 60) : ''}`;
function dueTxt(s) {
  const n = daysUntil(s), d = parseYmd(s);
  if (n < 0) return {t: `overdue ${-n}d`, k: 'red'};
  if (n === 0) return {t: 'today', k: 'amber'};
  if (n === 1) return {t: 'tomorrow', k: 'amber'};
  if (n <= 6) return {t: WD[d.getDay()], k: n <= 2 ? 'amber' : 'grey'};
  return {t: `${MON[d.getMonth()]} ${d.getDate()}`, k: 'grey'};
}
function parseDate(x) {
  x = x.toLowerCase();
  const t = today0();
  if (/^\d{4}-\d{2}-\d{2}$/.test(x)) return x;
  if (x === 'tod' || x === 'today') return ymd(t);
  if (x === 'tom' || x === 'tomorrow') return ymd(new Date(+t + DAY));
  let m = x.match(/^\+(\d+)([dw])$/);
  if (m) return ymd(new Date(+t + m[1] * (m[2] === 'w' ? 7 : 1) * DAY));
  m = x.match(/^(\d{1,2})\/(\d{1,2})$/);
  if (m) { let d = new Date(t.getFullYear(), m[2] - 1, +m[1]); if (d < t) d.setFullYear(d.getFullYear() + 1); return ymd(d); }
  const wd = WD.findIndex(w => x.startsWith(w));
  if (wd >= 0) { const n = ((wd - t.getDay() + 7) % 7) || 7; return ymd(new Date(+t + n * DAY)); }
  return null;
}
function parseEffort(x) {
  const m = x.toLowerCase().match(/^(?:(\d+)h)?(\d+)?m?$/);
  if (!m || (!m[1] && !m[2])) return null;
  const v = (+m[1] || 0) * 60 + (+m[2] || 0);
  return v > 0 && v <= 1440 ? v : null;
}

// ---------- command parsing: "email Gilles @today !mon #admin ~15m"
function parseCmd(text) {
  const out = {title: [], column: null, due: null, project: null, effort: null};
  for (const w of text.trim().split(/\s+/)) {
    if (w.length > 1 && w[0] === '@') { const c = findCol(w.slice(1)); if (c) { out.column = c.id; continue; } }
    if (w.length > 1 && w[0] === '!') { const d = parseDate(w.slice(1)); if (d) { out.due = d; continue; } }
    if (w.length > 1 && w[0] === '#') { out.project = w.slice(1).toLowerCase(); continue; }
    if (w.length > 1 && w[0] === '~') { const e = parseEffort(w.slice(1)); if (e) { out.effort = e; continue; } }
    out.title.push(w);
  }
  out.title = out.title.join(' ');
  return out;
}
function findCol(x) {
  x = x.toLowerCase();
  const cols = S.board?.columns || [];
  return cols.find(c => c.id === x) || cols.find(c => c.id.startsWith(x) || c.name.toLowerCase().startsWith(x)) || null;
}

// ---------- api
async function api(method, path, body) {
  const headers = {'X-Todo': '1'};
  if (body) headers['Content-Type'] = 'application/json';
  if (method === 'GET' && S.rev != null) headers['If-None-Match'] = `"${S.rev}"`;
  const r = await fetch(path, {method, headers, body: body ? JSON.stringify(body) : undefined, cache: 'no-store'});
  if (r.status === 401 && !path.startsWith('/api/auth')) { S.auth = {registered: true, signed_in: false}; S.board = null; render(); throw new Error('signed out'); }
  if (r.status === 304) return null;
  const data = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(data.error || r.statusText); e.status = r.status; throw e; }
  return data;
}
async function refresh() {
  if (!S.auth?.signed_in || S.drag || S.editing) return;
  try {
    const b = await api('GET', '/api/board');
    if (b) { S.board = b; S.rev = b.rev; render(); }
  } catch (e) { if (e.message !== 'signed out') console.warn(e); }
}
const byId = id => S.board.cards.find(c => c.id === id);

async function patch(id, fields, undoable = true) {
  const card = byId(id);
  if (!card) return;
  const before = Object.fromEntries(Object.keys(fields).map(k => [k, card[k] ?? null]));
  Object.assign(card, fields);
  if ('column' in fields && fields.column !== before.column) { card.moved = new Date().toISOString(); card.done_at = fields.column === 'done' ? card.moved : null; }
  render();
  try {
    const saved = await api('PATCH', `/api/cards/${id}`, fields);
    Object.assign(card, saved); S.rev = null;
    if (undoable && 'column' in fields && fields.column !== before.column) {
      S.undo = {kind: 'patch', id, fields: before};
      toast(`${fields.column === 'dropped' ? 'Dropped' : 'Moved to ' + colName(fields.column)}`, true);
    }
  } catch (e) {
    Object.assign(card, before); render();
    toast(e.status === 409 ? `${e.message}. Finish or move one first.` : `Not saved: ${e.message}`);
  }
}
async function addCard(text) {
  const p = parseCmd(text);
  if (!p.title) return false;
  const body = {title: p.title, column: p.column || 'inbox', due: p.due, project: p.project, effort: p.effort};
  try {
    const card = await api('POST', '/api/cards', body);
    S.board.cards.push(card); S.rev = null;
    if (card.project && !S.board.projects[card.project]) await refresh();
    S.undo = {kind: 'add', id: card.id};
    render();
    toast(`Added to ${colName(card.column)}`, true);
    return true;
  } catch (e) { toast(e.status === 409 ? `${e.message}. Finish or move one first.` : `Not added: ${e.message}`); return false; }
}
async function undo() {
  const u = S.undo; S.undo = null; closeToast();
  if (!u) return;
  if (u.kind === 'patch') await patch(u.id, u.fields, false);
  if (u.kind === 'add') { await api('DELETE', `/api/cards/${u.id}`).catch(() => {}); S.board.cards = S.board.cards.filter(c => c.id !== u.id); render(); }
}

// ---------- derived data
const colName = id => S.board.columns.find(c => c.id === id)?.name || id;
const projColor = p => S.board.projects?.[p] || '#8B8B93';
function shown(c) {
  if (c.column === 'dropped') return false;
  if (c.column === 'done' && (!c.done_at || daysSince(c.done_at) > 6)) return false;
  return true;
}
function passes(c) {
  const f = S.filter;
  if (f.project && c.project !== f.project) return false;
  if (f.quick && !(c.effort && c.effort <= 15)) return false;
  if (f.agent && c.source !== 'agent') return false;
  if (f.overdue && !(c.due && daysUntil(c.due) < 0 && c.column !== 'done')) return false;
  if (f.q) { const q = f.q.toLowerCase(); if (!(`${c.title} ${c.project || ''} ${c.note || ''}`.toLowerCase().includes(q))) return false; }
  return true;
}
function cardsIn(col) {
  const xs = S.board.cards.filter(c => c.column === col && shown(c) && passes(c));
  return col === 'done' ? xs.sort((a, b) => b.done_at.localeCompare(a.done_at)) : xs.sort((a, b) => (a.order ?? 0) - (b.order ?? 0));
}
const open = () => S.board.cards.filter(c => c.column !== 'done' && c.column !== 'dropped');
function stats() {
  const o = open();
  return {
    open: o.length,
    doneWeek: S.board.cards.filter(c => c.column === 'done' && c.done_at && daysSince(c.done_at) <= 6).length,
    overdue: o.filter(c => c.due && daysUntil(c.due) < 0).length,
  };
}
const doneToday = () => S.board.cards.filter(c => c.column === 'done' && c.done_at && daysSince(c.done_at) === 0).length;
const sumEffort = xs => xs.reduce((s, c) => s + (c.effort || 0), 0);
function suggestion() {
  const pool = [...cardsIn('week'), ...cardsIn('inbox')];
  return pool.find(c => c.due && daysUntil(c.due) <= 1) || pool.find(c => c.effort && c.effort <= 15) || null;
}

// ---------- pieces
function tag(text, color) { return h('span', {class: 'p', text, style: {color, background: color + '26'}}); }
function dueTag(c) {
  if (!c.due || c.column === 'done') return null;
  const d = dueTxt(c.due);
  const color = d.k === 'red' ? 'var(--red)' : d.k === 'amber' ? 'var(--amber)' : 'var(--mute2)';
  return h('span', {class: 'p', text: d.t, style: {color, background: d.k === 'red' ? 'var(--redbg)' : d.k === 'amber' ? 'var(--amberbg)' : '#2A2A30'}});
}
function metaRow(c, colId) {
  const kids = [];
  if (c.project) kids.push(tag(c.project, projColor(c.project)));
  if (c.source === 'agent') kids.push(h('span', {class: 'p', text: 'agent', style: {color: 'var(--mint)', background: 'var(--mintbg)'}}));
  kids.push(dueTag(c));
  if (c.effort && colId !== 'done') kids.push(h('span', {class: 'k', text: '~' + effortTxt(c.effort)}));
  const cl = c.checklist || [];
  if (cl.length) kids.push(h('span', {class: 'k', text: `${cl.filter(i => i.done).length}/${cl.length}`}));
  if (colId === 'waiting' && c.waiting_on) kids.push(h('span', {class: 'k', text: 'on: ' + c.waiting_on}));
  let right = null;
  if (colId === 'inbox') { const a = daysSince(c.created); if (a >= 3) right = h('span', {class: 'k r', text: `${a}d`, style: a >= 14 ? {color: 'var(--warm)'} : null}); }
  if (colId === 'today' && daysSince(c.moved) >= 1) right = h('span', {class: 'k r', text: `day ${daysSince(c.moved) + 1}`});
  if (colId === 'waiting' && daysSince(c.moved) >= 1) { const a = daysSince(c.moved); right = h('span', {class: 'k r', text: `${a}d`, style: a >= 10 ? {color: 'var(--red)'} : null}); }
  if (colId === 'done' && c.done_at) right = h('span', {class: 'k r', text: WD[new Date(c.done_at).getDay()]});
  kids.push(right);
  const real = kids.filter(Boolean);
  return real.length ? h('div', {class: 'mt'}, real) : null;
}
function cardEl(c, colId) {
  const cl = c.checklist || [];
  const overdue = c.due && daysUntil(c.due) < 0 && colId !== 'done';
  const el = h('button', {
    class: `c${colId === 'today' ? ' big' : ''}${colId === 'waiting' ? ' wait' : ''}${colId === 'done' ? ' done' : ''}${overdue ? ' overdue' : ''}${S.sel === c.id ? ' sel' : ''}`,
    'data-id': c.id, type: 'button',
    ondblclick: () => edit(c.id),
    onpointerdown: e => dragStart(e, c.id),
  }, h('span', {class: 't', text: c.title}), metaRow(c, colId));
  if (colId === 'today' && c.note) el.append(h('p', {class: 'note', text: c.note.split('\n')[0]}));
  if (colId === 'today' && cl.length) { const pct = 100 * cl.filter(i => i.done).length / cl.length; el.append(h('div', {class: 'bar'}, h('i', {style: {width: pct + '%'}}))); }
  return el;
}

// ---------- top bar & filters (shared)
function topBar() {
  const input = h('input', {id: 'cmd', placeholder: 'Add a card', autocomplete: 'off', spellcheck: false,
    oninput: e => { const v = e.target.value; if (v.startsWith('/')) { S.filter.q = v.slice(1); renderBody(); } else if (S.filter.q) { S.filter.q = ''; renderBody(); } renderParse(v); },
    onkeydown: async e => {
      if (e.key === 'Escape') { e.target.value = ''; S.filter.q = ''; renderParse(''); renderBody(); e.target.blur(); }
      if (e.key === 'Enter' && !e.target.value.startsWith('/')) { if (await addCard(e.target.value)) { e.target.value = ''; renderParse(''); } }
    }});
  return h('header', {class: 'top'},
    h('h1', {text: 'todo'}),
    h('div', {class: 'cmd'}, input),
    h('div', {class: 'parse k', id: 'parse'}),
    helpBtn());
}
const helpBtn = () => h('button', {class: 'help', type: 'button', 'aria-label': 'Keys and account', onclick: help}, h('span', {text: '?'}));
function renderParse(v) {
  const el = $('#parse'); if (!el) return;
  el.replaceChildren();
  if (!v || v.startsWith('/')) return;
  const p = parseCmd(v);
  el.append('→ ', h('span', {text: colName(p.column || 'inbox'), style: {color: 'var(--ink)'}}));
  if (p.due) el.append(' · ', dueTag({due: p.due}));
  if (p.project) el.append(' · ', tag(p.project, projColor(p.project)));
  if (p.effort) el.append(' · ~' + effortTxt(p.effort));
}
function filters() {
  const f = S.filter, o = open();
  const counts = {};
  for (const c of o) if (c.project) counts[c.project] = (counts[c.project] || 0) + 1;
  const chip = (label, on, fn, dot) => h('button', {class: `f${on ? ' on' : ''}`, type: 'button', onclick: () => { fn(); renderBody(); }}, dot ? h('span', {class: 'dot', style: {background: dot}}) : null, label);
  return h('nav', {class: 'filters', 'aria-label': 'Filters'},
    chip(`all ${o.length}`, !f.project && !f.quick && !f.agent && !f.overdue, () => Object.assign(f, {project: null, quick: false, agent: false, overdue: false})),
    stats().overdue ? chip(`overdue ${stats().overdue}`, f.overdue, () => { f.overdue = !f.overdue; }) : null,
    Object.entries(counts).sort((a, b) => b[1] - a[1]).map(([p, n]) => chip(`${p} ${n}`, f.project === p, () => { f.project = f.project === p ? null : p; }, projColor(p))),
    o.some(c => c.effort && c.effort <= 15) || f.quick ? chip(`quick ${o.filter(c => c.effort && c.effort <= 15).length}`, f.quick, () => { f.quick = !f.quick; }) : null,
    o.some(c => c.source === 'agent') ? chip(`agent ${o.filter(c => c.source === 'agent').length}`, f.agent, () => { f.agent = !f.agent; }) : null);
}

// ---------- desktop board
function boardView() {
  const cols = S.board.columns.map(col => {
    const xs = cardsIn(col.id);
    const isToday = col.id === 'today';
    const sec = h('section', {class: `col${isToday ? ' today' : ''}`, 'data-col': col.id, 'aria-label': col.name});
    const eff = sumEffort(xs.filter(c => c.column !== 'done'));
    sec.append(h('h2', {class: 'hd'}, col.name, h('span', {class: 'k', text: col.limit ? `${xs.length}/${col.limit}` : String(xs.length), style: isToday ? {color: 'var(--acc2)'} : null}),
      h('span', {class: 'k r', text: (eff ? '~' + effortTxt(eff) : '') + (isToday && doneToday() ? ` · ${doneToday()} done` : '')})));
    for (const c of xs) sec.append(cardEl(c, col.id));
    if (isToday && col.limit) {
      const sug = suggestion();
      for (let i = xs.length; i < col.limit; i++) sec.append(h('div', {class: 'slot', 'aria-hidden': 'true'}));
    }
    return sec;
  });
  const w = {inbox: 1.15, week: 1.15, today: 1.15, waiting: .8, done: .8};
  return h('main', {class: 'board', style: {gridTemplateColumns: S.board.columns.map(c => `minmax(180px, ${w[c.id] || 1}fr)`).join(' ')}}, cols);
}
function help() {
  const keys = [['⌘K or n', 'add'], ['/', 'search'], ['j k', 'select'], ['← →', 'other column'], ['h l', 'move card'], ['t w i z x', 'today, week, inbox, waiting, done'], ['e', 'edit'], ['⌫', 'drop'], ['u', 'undo']];
  const close = () => scrim.remove();
  const sheet = h('div', {class: 'sheet', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Keys and account'},
    mq.matches ? null : h('dl', {class: 'keys'}, keys.map(([k, v]) => [h('dt', {text: k}), h('dd', {text: v})])),
    h('div', {class: 'acts'},
      h('button', {class: 'btn', type: 'button', text: 'Add passkey', onclick: async () => { try { await registerPasskey(); toast('Passkey added'); close(); } catch (e) { toast(e.message); } }}),
      h('button', {class: 'btn', type: 'button', text: 'Sign out', onclick: async () => { await api('POST', '/api/auth/logout', {}).catch(() => {}); close(); S.auth = {registered: true, signed_in: false}; S.board = null; render(); }})));
  const scrim = h('div', {class: 'scrim', onclick: e => { if (e.target === scrim) close(); }, onkeydown: e => { if (e.key === 'Escape') close(); }}, sheet);
  document.body.append(scrim);
  sheet.tabIndex = -1; sheet.focus();
}

// ---------- phone list
function chevron(open) {
  const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  s.setAttribute('viewBox', '0 0 16 16'); s.setAttribute('aria-hidden', 'true'); s.setAttribute('class', 'chev' + (open ? ' open' : ''));
  const p = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  p.setAttribute('d', 'M6 4l4 4-4 4'); s.append(p);
  return s;
}
const PREVIEW = 5;
function listView() {
  const first = ['today', 'week', 'inbox'];
  const order = [...first, ...S.board.columns.map(c => c.id).filter(id => !first.includes(id))];
  const closedByDefault = {waiting: true, done: true};
  const groups = order.map(id => {
    const col = S.board.columns.find(c => c.id === id); if (!col) return null;
    const xs = cardsIn(id);
    const isToday = id === 'today';
    const open = isToday || (S.more[id] === undefined ? !closedByDefault[id] : S.more[id]);
    const eff = sumEffort(xs.filter(c => c.column !== 'done'));
    const count = h('span', {class: 'k', text: (col.limit ? `${xs.length}/${col.limit}` : String(xs.length)) + (eff ? ` · ~${effortTxt(eff)}` : '')});
    const head = isToday
      ? h('h2', {class: 'hd'}, col.name, count, doneToday() ? h('span', {class: 'k r', text: `${doneToday()} done`, style: {color: 'var(--green)'}}) : null)
      : h('h2', {class: 'hd'}, h('button', {class: 'hdb', type: 'button', 'aria-expanded': String(open), onclick: () => { S.more[id] = !open; renderBody(); }},
          chevron(open), col.name, count));
    const g = h('section', {class: `grp${isToday ? ' today' : ''}${!xs.length && !isToday ? ' empty' : ''}`, 'aria-label': col.name}, head);
    if (!open) return g;
    if (isToday && !xs.length) { g.append(h('div', {class: 'slot', 'aria-hidden': 'true'})); return g; }
    const all = S.more[id + ':all'];
    const shown = all || xs.length <= PREVIEW + 1 ? xs : xs.slice(0, PREVIEW);
    shown.forEach(c => g.append(rowEl(c, id)));
    if (shown.length < xs.length) g.append(h('button', {class: 'more', type: 'button', onclick: () => { S.more[id + ':all'] = true; renderBody(); }}, `Show ${xs.length - shown.length} more`));
    else if (all && xs.length > PREVIEW + 1) g.append(h('button', {class: 'more', type: 'button', onclick: () => { S.more[id + ':all'] = false; renderBody(); $(`.list section[aria-label="${CSS.escape(col.name)}"]`)?.scrollIntoView({block: 'start'}); }}, 'Show less'));
    return g;
  });
  return h('main', {class: 'list'}, groups);
}
function rowEl(c, colId) {
  const overdue = c.due && daysUntil(c.due) < 0 && colId !== 'done';
  let right = dueTag(c);
  if (!right && c.source === 'agent') right = h('span', {class: 'p', text: 'agent', style: {color: 'var(--mint)', background: 'var(--mintbg)'}});
  if (!right && colId === 'waiting') { const a = daysSince(c.moved); if (a >= 1) right = h('span', {class: 'k', text: `${a}d`, style: a >= 10 ? {color: 'var(--red)'} : null}); }
  if (!right && colId === 'inbox') { const a = daysSince(c.created); if (a >= 3) right = h('span', {class: 'k', text: `${a}d`, style: a >= 14 ? {color: 'var(--warm)'} : null}); }
  if (!right && c.effort) right = h('span', {class: 'k', text: '~' + effortTxt(c.effort)});
  return h('button', {class: `row${colId === 'waiting' ? ' wait' : ''}${colId === 'done' ? ' done' : ''}${overdue ? ' overdue' : ''}`, type: 'button', onclick: () => edit(c.id)},
    h('span', {class: 'dot', style: {background: c.project ? projColor(c.project) : 'transparent'}}), h('span', {class: 't', text: c.title}), right);
}
function dock() {
  const recent = [...new Set(S.board.cards.slice().sort((a, b) => b.updated.localeCompare(a.updated)).map(c => c.project).filter(Boolean))].slice(0, 2);
  const tokens = ['@today', '@week', '!tom', ...recent.map(p => '#' + p), '~15m'];
  const words = () => input.value.trim().split(/\s+/).filter(Boolean);
  const sync = () => { const ws = words(); chips.querySelectorAll('.ch').forEach(b => b.classList.toggle('on', ws.includes(b.textContent))); };
  const toggle = tok => {
    let ws = words();
    if (ws.includes(tok)) ws = ws.filter(w => w !== tok);
    else { ws = ws.filter(w => w[0] !== tok[0]); ws.push(tok); }  // one column, one date, one project, one effort
    input.value = ws.length ? ws.join(' ') + ' ' : '';
    sync(); input.focus();
  };
  const input = h('input', {id: 'cmdm', placeholder: 'Add a card', autocomplete: 'off', enterkeyhint: 'done', oninput: () => sync(),
    onkeydown: async e => { if (e.key === 'Enter' && await addCard(e.target.value)) { e.target.value = ''; sync(); chips.scrollLeft = 0; } }});
  const chips = h('div', {class: 'chips'}, tokens.map(t => h('button', {class: 'ch', type: 'button', text: t, onpointerdown: e => e.preventDefault(), onclick: () => toggle(t)})));
  return h('div', {class: 'dock'}, chips, h('label', {for: 'cmdm', class: 'hide', text: 'New card'}), input);
}

// ---------- editor
function edit(id) {
  const c = byId(id); if (!c) return;
  S.editing = id; S.sel = id;
  const save = fields => patch(id, fields, false);
  const field = (label, el) => h('label', {}, h('span', {class: 'k', text: label}), el);
  const colOrder = ['today', 'week', 'inbox', 'waiting', 'done'];
  const cols = [...S.board.columns].sort((a, b) => (colOrder.indexOf(a.id) + 1 || 99) - (colOrder.indexOf(b.id) + 1 || 99));
  const seg = h('div', {class: 'seg', role: 'group', 'aria-label': 'Column'}, cols.map(col =>
    h('button', {type: 'button', class: c.column === col.id ? 'on' : '', text: mq.matches && col.id === 'week' ? 'Week' : col.name, onclick: async () => { await patch(id, {column: col.id}); close(); }})));
  const cl = h('div', {class: 'grp'});
  const drawList = () => {
    cl.replaceChildren(...(c.checklist || []).map((it, i) => h('div', {class: 'cl'},
      h('input', {type: 'checkbox', checked: it.done, 'aria-label': it.text, onchange: e => { c.checklist[i].done = e.target.checked; save({checklist: c.checklist}); }}),
      h('span', {text: it.text, style: it.done ? {textDecoration: 'line-through', color: 'var(--mute)'} : null}))),
      h('input', {placeholder: '+ checklist item', onkeydown: e => { if (e.key === 'Enter' && e.target.value.trim()) { c.checklist = [...(c.checklist || []), {text: e.target.value.trim(), done: false}]; save({checklist: c.checklist}); drawList(); } }}));
  };
  drawList();
  const close = () => { S.editing = null; scrim.remove(); render(); };
  const sheet = h('div', {class: 'sheet', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Edit card'},
    h('input', {class: 'ttl', value: c.title, 'aria-label': 'Title', onchange: e => e.target.value.trim() && save({title: e.target.value})}),
    seg,
    h('div', {class: 'grid2'},
      field('Project', h('input', {value: c.project || '', list: 'projects', placeholder: 'none', onchange: e => save({project: e.target.value.trim().toLowerCase() || null})})),
      field('Effort', h('input', {value: c.effort ? effortTxt(c.effort) : '', placeholder: '15m, 2h', onchange: e => save({effort: parseEffort(e.target.value) || null})})),
      field('Due', h('input', {type: 'date', value: c.due || '', onchange: e => save({due: e.target.value || null})})),
      c.column === 'waiting' ? field('Waiting on', h('input', {value: c.waiting_on || '', placeholder: 'who', onchange: e => save({waiting_on: e.target.value || null})})) : null),
    field('Note', h('textarea', {value: c.note || '', onchange: e => save({note: e.target.value || null})})),
    field('Checklist', cl),
    h('datalist', {id: 'projects'}, Object.keys(S.board.projects || {}).map(p => h('option', {value: p}))),
    h('div', {class: 'acts'},
      h('div', {style: {display: 'flex', gap: '8px'}},
        h('button', {class: 'btn', type: 'button', text: 'Drop', title: 'Hide without deleting', onclick: async () => { await patch(id, {column: 'dropped'}); close(); }}),
        h('button', {class: 'btn danger', type: 'button', text: 'Delete', onclick: async () => { if (confirm('Delete this card for good?')) { await api('DELETE', `/api/cards/${id}`); S.board.cards = S.board.cards.filter(x => x.id !== id); close(); } }})),
      h('button', {class: 'btn pri', type: 'button', text: 'Close', onclick: close})));
  const scrim = h('div', {class: 'scrim', onclick: e => { if (e.target === scrim) close(); }, onkeydown: e => { if (e.key === 'Escape') { e.stopPropagation(); close(); } }}, sheet);
  document.body.append(scrim);
  if (!mq.matches) sheet.querySelector('.ttl').focus();
}

// ---------- drag & drop (pointer events: mouse, pen, touch on the board)
function dragStart(e, id) {
  if (e.button !== 0 || mq.matches) return;
  const src = e.currentTarget, x0 = e.clientX, y0 = e.clientY;
  let started = false, ghost, ph, target = null;
  const move = ev => {
    if (!started) {
      if (Math.hypot(ev.clientX - x0, ev.clientY - y0) < 5) return;
      started = true; S.drag = id;
      const r = src.getBoundingClientRect();
      ghost = src.cloneNode(true); ghost.classList.add('drag'); ghost.style.width = r.width + 'px';
      document.body.append(ghost); src.classList.add('ghost');
      ph = h('div', {class: 'ph'});
    }
    ghost.style.left = ev.clientX - 20 + 'px'; ghost.style.top = ev.clientY - 14 + 'px';
    const col = document.elementFromPoint(ev.clientX, ev.clientY)?.closest('.col');
    document.querySelectorAll('.col.over').forEach(x => x !== col && x.classList.remove('over'));
    if (!col) { ph.remove(); target = null; return; }
    col.classList.add('over');
    const cards = [...col.querySelectorAll(':scope > .c[data-id]')].filter(x => x.dataset.id !== id);
    const before = cards.find(x => { const r = x.getBoundingClientRect(); return ev.clientY < r.top + r.height / 2; });
    before ? col.insertBefore(ph, before) : col.insertBefore(ph, col.querySelector(':scope > .slot, :scope > .sub') || null);
    const bi = before ? cards.indexOf(before) : cards.length;
    target = {col: col.dataset.col, before: before?.dataset.id || null, after: cards[bi - 1]?.dataset.id || null};
  };
  const up = () => {
    removeEventListener('pointermove', move); removeEventListener('pointerup', up); removeEventListener('pointercancel', up);
    if (!started) { S.sel = id; render(); return; }
    ghost.remove(); ph.remove(); src.classList.remove('ghost');
    document.querySelectorAll('.col.over').forEach(x => x.classList.remove('over'));
    S.drag = null;
    if (!target) return render();
    const a = target.after ? byId(target.after)?.order : null, b = target.before ? byId(target.before)?.order : null;
    const order = a != null && b != null ? (a + b) / 2 : a != null ? a + 1 : b != null ? b - 1 : 0;
    const card = byId(id);
    const fields = {order};
    if (card.column !== target.col) fields.column = target.col;
    S.sel = id; patch(id, fields);
  };
  addEventListener('pointermove', move); addEventListener('pointerup', up); addEventListener('pointercancel', up);
}

// ---------- keyboard
function visibleGrid() { return S.board.columns.map(c => cardsIn(c.id).map(x => x.id)); }
function selPos() { const g = visibleGrid(); for (let i = 0; i < g.length; i++) { const j = g[i].indexOf(S.sel); if (j >= 0) return [g, i, j]; } return [g, -1, -1]; }
addEventListener('keydown', e => {
  if (!S.board || S.editing) return;
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); ($('#cmd') || $('#cmdm'))?.focus(); return; }
  if (e.target.closest('input,textarea') || e.metaKey || e.ctrlKey || e.altKey) return;
  const [g, i, j] = selPos();
  const pick = (ci, cj) => { const col = g[ci]; if (col && col.length) { S.sel = col[Math.max(0, Math.min(cj, col.length - 1))]; render(); $(`.c[data-id="${S.sel}"]`)?.scrollIntoView({block: 'nearest'}); } };
  const moveTo = col => S.sel && patch(S.sel, {column: col});
  const k = e.key;
  if (k === 'n') { e.preventDefault(); $('#cmd')?.focus(); }
  else if (k === '/') { e.preventDefault(); const c = $('#cmd'); if (c) { c.value = '/'; c.focus(); } }
  else if (k === 'j' || k === 'ArrowDown') { e.preventDefault(); i < 0 ? pick(g.findIndex(x => x.length), 0) : pick(i, j + 1); }
  else if (k === 'k' || k === 'ArrowUp') { e.preventDefault(); i < 0 ? pick(g.findIndex(x => x.length), 0) : pick(i, j - 1); }
  else if (k === 'ArrowRight' || k === 'ArrowLeft') { e.preventDefault(); const d = k === 'ArrowRight' ? 1 : -1; let n = i + d; while (g[n] && !g[n].length) n += d; if (g[n]) pick(n, j); }
  else if ((k === 'h' || k === 'l') && S.sel) { const cols = S.board.columns; const ci = cols.findIndex(c => c.id === byId(S.sel)?.column); const n = cols[ci + (k === 'l' ? 1 : -1)]; if (n) moveTo(n.id); }
  else if (k === 't') moveTo('today');
  else if (k === 'w') moveTo('week');
  else if (k === 'i') moveTo('inbox');
  else if (k === 'z') moveTo('waiting');
  else if (k === 'x') moveTo('done');
  else if ((k === 'e' || k === 'Enter') && S.sel) { e.preventDefault(); edit(S.sel); }
  else if ((k === 'Backspace' || k === 'Delete') && S.sel) moveTo('dropped');
  else if (k === 'u') undo();
  else if (k === '?') help();
  else if (k === 'Escape') { S.sel = null; Object.assign(S.filter, {project: null, quick: false, agent: false, overdue: false, q: ''}); render(); }
});

// ---------- toast
let toastTimer;
function toast(msg, withUndo) {
  closeToast();
  const t = h('div', {class: 'toast', role: 'status'}, h('span', {text: msg}), withUndo && S.undo ? h('button', {type: 'button', text: 'Undo', onclick: undo}) : null);
  t.id = 'toast'; document.body.append(t);
  toastTimer = setTimeout(closeToast, 5000);
}
function closeToast() { clearTimeout(toastTimer); $('#toast')?.remove(); }

// ---------- login & render
const buf = s => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((s.length + 3) % 4)), c => c.charCodeAt(0));
const b64 = b => btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
async function registerPasskey() {
  const o = await api('POST', '/api/auth/register/begin', {});
  const cred = await navigator.credentials.create({publicKey: {...o, challenge: buf(o.challenge), user: {...o.user, id: buf(o.user.id)},
    excludeCredentials: o.excludeCredentials.map(c => ({...c, id: buf(c.id)}))}});
  await api('POST', '/api/auth/register/finish', {credential: {id: cred.id, clientDataJSON: b64(cred.response.clientDataJSON), attestationObject: b64(cred.response.attestationObject)}});
}
async function loginPasskey() {
  const o = await api('POST', '/api/auth/login/begin', {});
  const cred = await navigator.credentials.get({publicKey: {...o, challenge: buf(o.challenge)}});
  await api('POST', '/api/auth/login/finish', {credential: {id: cred.id, clientDataJSON: b64(cred.response.clientDataJSON),
    authenticatorData: b64(cred.response.authenticatorData), signature: b64(cred.response.signature)}});
}
function loginView() {
  const first = !S.auth.registered;
  const msg = h('p', {class: 'k', role: 'alert', style: {color: 'var(--red)', margin: 0, minHeight: '14px'}});
  const go = async () => {
    msg.textContent = '';
    try {
      if (first) await registerPasskey(); else await loginPasskey();
      S.auth = {registered: true, signed_in: true}; S.rev = null; await refresh();
    } catch (e) { msg.textContent = e.name === 'NotAllowedError' ? 'Cancelled' : e.message; }
  };
  return h('form', {class: 'login', onsubmit: e => { e.preventDefault(); go(); }},
    h('h1', {text: 'todo'}),
    h('button', {class: 'btn pri', type: 'submit', text: first ? 'Create passkey' : 'Sign in with passkey'}), msg);
}
function renderBody() {
  const app = $('#app');
  const old = app.querySelector('main'), oldF = app.querySelector('.filters');
  if (!old) return render();
  const scroll = [...old.querySelectorAll('.col')].map(c => c.scrollTop).concat(old.scrollTop);
  oldF.replaceWith(filters());
  const nu = mq.matches ? listView() : boardView();
  old.replaceWith(nu);
  [...nu.querySelectorAll('.col')].forEach((c, i) => { c.scrollTop = scroll[i] || 0; });
  if (!mq.matches) nu.scrollTop = scroll[scroll.length - 1] || 0;
}
function render() {
  const app = $('#app');
  if (!S.auth) { app.replaceChildren(); return; }
  if (!S.auth.signed_in) { if (!app.querySelector('.login')) app.replaceChildren(loginView()); return; }
  if (!S.board) { app.replaceChildren(h('div')); return; }
  if (app.querySelector('main') && app.dataset.mode === (mq.matches ? 'm' : 'd')) {
    // keep the input (and its focus/text) alive; refresh the rest
    return renderBody();
  }
  app.dataset.mode = mq.matches ? 'm' : 'd';
  requestAnimationFrame(() => { const m = $('.mhead'); if (m) document.documentElement.style.setProperty('--mh', m.offsetHeight + 'px'); });
  app.replaceChildren(...(mq.matches ? [h('div', {class: 'mhead'}, filters(), helpBtn()), listView(), dock()] : [topBar(), filters(), boardView()]));
}
mq.addEventListener('change', () => { $('#app').dataset.mode = ''; render(); });
addEventListener('focus', refresh);
document.addEventListener('visibilitychange', () => document.visibilityState === 'visible' && refresh());
setInterval(refresh, 20000);
(async () => {
  try { S.auth = await api('GET', '/api/auth'); } catch { S.auth = {registered: true, signed_in: false}; }
  render(); refresh();
})();
