'use strict';
// The page only collects answers and shows results. Flags, reference numbers,
// privacy checks and dates all come from the server. Rules are in rules.toml.
const $ = id => document.getElementById(id);
const show = (el, on) => el.classList.toggle('hidden', !on);
let cfg = null, rows = [], today = '', lastData = '', current = null, chosen = [], dialogSave = null, dirty = false;
const DIVERT = ['ADR', 'CIVIL'];

// Text is always set as text, never as HTML.
function el(tag, props, ...kids) {
  const e = Object.assign(document.createElement(tag), props || {});
  e.append(...kids);
  return e;
}
const fill = (parent, kids) => parent.replaceChildren(...kids);
const list = (parent, items) => fill(parent, items.map(t => el('li', {textContent: t})));
const options = (items, first) => (first == null ? [] : [el('option', {value: '', textContent: first})])
  .concat(items.map(i => el('option', {value: i.id, textContent: i.label})));
const localDay = () => today || new Date().toLocaleDateString('en-CA');
const obText = r => r.ob_number + ' of ' + r.ob_date;
const flagLabel = id => (cfg.flags.find(f => f.id === id) || {label: id}).label;

function message(box, text) { box.textContent = text || ''; show(box, !!text); }

async function api(url, method, data) {
  let res;
  try {
    res = await fetch(url, {method: method || 'GET', headers: data ? {'Content-Type': 'application/json'} : {},
      body: data ? JSON.stringify(data) : undefined});
  } catch (e) { throw new Error('PDTS is not responding. Check that it is still running.'); }
  const out = await res.json().catch(() => ({}));
  if (out.signed_out && typeof signedOut === 'function') signedOut(out.message);      // station.js
  if (!res.ok) throw Object.assign(new Error(out.message || 'Something went wrong (' + res.status + ').'), out);
  return out;
}

// Sends free text. If the server thinks it saw a name, the officer must check it.
async function send(url, method, data) {
  try { return await api(url, method, data); } catch (e) {
    if (!e.confirm_names || !confirm(e.message + '\n\nPress OK only if this is NOT a person\'s name.')) throw e;
    return api(url, method, {...data, names_checked: true});
  }
}

// ------------------------------------------------------------------ set-up
async function start() {
  // Earlier versions kept drafts and officer names in the browser. Remove them.
  try { localStorage.removeItem('pdts_draft_v2'); localStorage.removeItem('pdts_officer_v1'); } catch (e) { /* not available */ }
  try { cfg = await api('/api/config'); } catch (e) { message($('page-error'), e.message); return; }
  if (cfg.rules_error) message($('rules-error'), 'The rules file could not be used, so every case will be marked "Officer to review". Cases can still be recorded. Tell your administrator: ' + cfg.rules_error);
  $('ob-source').textContent = cfg.ob_source;
  $('versions').textContent = 'v' + cfg.app_version + ' · schema ' + cfg.schema_version + ' · rules ' + cfg.rules_version;
  $('station').append(...cfg.stations.map(s => el('option', {value: s.id, textContent: s.name})));
  try { $('station').value = localStorage.getItem('pdts_station') || ''; } catch (e) { /* not available */ }
  if (!cfg.demo) $('station').value = cfg.stations[0].id;
  if (!$('station').value) $('station').value = '';
  fill($('category'), options(cfg.categories, '— select category —'));
  fill($('gender'), cfg.genders.map(g => el('option', {value: g, textContent: g})));
  $('gender').value = cfg.genders[cfg.genders.length - 1];
  fill($('questions'), cfg.questions.map(q => {
    const id = 'q-' + q.id;
    const answers = el('div', {className: 'answers'}, ...[['yes', 'Yes'], ['no', 'No'], ['unknown', 'Not known']].map(([v, t]) =>
      el('label', {}, el('input', {type: 'radio', name: q.id, value: v}), t)));
    answers.setAttribute('role', 'radiogroup'); answers.setAttribute('aria-labelledby', id);
    return el('div', {className: 'question', id: 'row-' + q.id}, el('span', {id, textContent: q.text}), answers);
  }));
  fill($('vulnerabilities'), cfg.vulnerabilities.map(v =>
    el('label', {}, el('input', {type: 'checkbox', name: 'vuln', value: v.id}), v.label)));
  show($('vuln-set'), cfg.vulnerabilities.length > 0);
  fill($('adr'), cfg.adr.map(c => {
    const label = el('label', {textContent: c.label}); label.htmlFor = 'adr-' + c.id;
    return el('div', {className: 'fld', id: 'fld-adr-' + c.id}, label, el('select', {id: 'adr-' + c.id}, ...options(c.options, '— select —')));
  }));
  fill($('dlg-progress'), cfg.progress.map(c => {
    const label = el('label', {textContent: c.label}); label.htmlFor = 'pr-' + c.id;
    return el('div', {className: 'fld', id: 'fld-pr-' + c.id}, label,
      el('select', {id: 'pr-' + c.id}, ...options(c.options, '— not recorded yet —')), el('div', {className: 'hint', textContent: c.hint}));
  }));
  if ($('pr-custody')) $('pr-custody').addEventListener('change', drawHeld);
  clearForm();
  await refresh();
  setInterval(() => { if (!$('v-dash').classList.contains('hidden')) refresh(true); }, 5000);
}

// -------------------------------------------------------------- intake form
function offenceById(id) { return cfg.categories.flatMap(c => c.offences).find(o => o.id === id); }

const plain = t => t.toLowerCase().replace(/['’]/g, '');
// Every word typed must start a word in the label, category or search words.
function findOffences() {
  const typed = plain($('find').value).split(/[^a-z0-9]+/).filter(Boolean);
  if (!typed.length) { fill($('found'), []); $('found-note').textContent = ''; return; }
  const found = [];
  for (const c of cfg.categories) for (const o of c.offences) {
    const name = plain(o.label).split(/[^a-z0-9]+/), all = name.concat(plain(o.words + ' ' + c.label).split(/[^a-z0-9]+/));
    const hits = typed.filter(t => all.some(w => w.startsWith(t))).length;
    if (hits) found.push({o, c, hits, first: typed.some(t => name.some(w => w.startsWith(t)))});
  }
  const most = Math.max(0, ...found.map(f => f.hits));
  const best = found.filter(f => f.hits === most && !chosen.includes(f.o.id)).sort((a, b) => b.first - a.first).slice(0, 8);
  fill($('found'), best.map(f => el('button', {type: 'button', onclick: () => {
    addOffence(f.o.id); $('find').value = ''; findOffences(); $('find').focus(); }}, f.o.label, el('small', {textContent: f.c.label}))));
  $('found-note').textContent = best.length ? 'Pick the closest match, or press Enter for the first one.'
    : found.length ? 'Already added.' : 'No match. Try another word, choose from the full list below, or search for “other”.';
}

function pickCategory() {
  const c = cfg.categories.find(x => x.id === $('category').value);
  fill($('offence'), options(c ? c.offences : [], c ? '— select offence or matter —' : '— select category first —'));
  if (c && c.offences.length === 1) { $('offence').value = c.offences[0].id; addOffence($('offence').value); }
}

function addOffence(id) {
  if (id && !chosen.includes(id)) {
    if (chosen.length >= 5) { message($('form-error'), 'A case can have up to five offences. Remove one first.'); $('form-error').scrollIntoView({block: 'center'}); return; }
    chosen.push(id); dirty = true;
  }
  drawForm();
}

// Shows only the questions this case needs.
const answerTo = id => (document.querySelector('input[name="' + id + '"]:checked') || {}).value;
const atRisk = () => cfg.questions.some(q => answerTo(q.id) === 'yes') || ($('age').value !== '' && Number($('age').value) < 18);
const asksAdr = c => chosen.some(id => offenceById(id).adr) && !(c.skip_if_safeguard && atRisk());
const asksValue = () => chosen.some(id => offenceById(id).value);

function drawForm() {
  fill($('chosen'), chosen.map(id => {
    const o = offenceById(id);
    const x = el('button', {type: 'button', textContent: '×', onclick: () => {
      chosen = chosen.filter(c => c !== id); $('offence').value = ''; drawForm(); $('find').focus(); }});
    x.setAttribute('aria-label', 'Remove ' + o.label);
    return el('li', {}, o.label, x);
  }));
  show($('fld-other'), chosen.includes('other'));
  show($('fld-value'), asksValue());
  show($('ob-fields'), $('ob_made').checked);
  if ($('ob_made').checked && !$('ob_date').value) $('ob_date').value = localDay();
  show($('adr-set'), cfg.adr.some(asksAdr));
  cfg.adr.forEach(c => show($('fld-adr-' + c.id), asksAdr(c)));
  $('adr-hint').textContent = cfg.adr.every(asksAdr) ? 'Either side may refuse. ADR is only flagged when every condition is met.'
    : 'A safety concern or a child is recorded, so do not ask about willingness to try ADR.';
}

function clearForm() {
  $('intake').reset();
  chosen = [];
  $('gender').value = cfg.genders[cfg.genders.length - 1];
  $('browse').open = false;
  pickCategory(); findOffences(); drawForm(); clearMissing();
  message($('form-error'), '');
  dirty = false;
}

const okToLose = () => !dirty || confirm('This form has not been saved. Clear it?');
const clearMissing = () => document.querySelectorAll('.missing').forEach(x => x.classList.remove('missing'));

const numberOrNull = id => $(id).value.trim() === '' ? null : Number($(id).value);

async function saveCase(ev) {
  ev.preventDefault();
  const wrong = (text, field) => { message($('form-error'), text); $('form-error').scrollIntoView({block: 'center'}); if (field) field.focus(); };
  // List everything that is missing at once, and mark each place.
  clearMissing();
  const missing = [], need = (bad, text, field, mark) => { if (bad) { missing.push([text, field]); (mark || field).classList.add('missing'); } };
  need(!$('station').value, 'the station (top of the page)', $('station'));
  need(!$('officer').value.trim(), 'your name or badge number (top of the page)', $('officer'));
  need(!chosen.length, 'what is alleged', $('find'));
  need(chosen.includes('other') && !$('other_specify').value.trim(), 'a description of the offence', $('other_specify'));
  need(!$('age').value, 'an age (estimate it if not known)', $('age'));
  const safeguards = {};
  for (const q of cfg.questions) {
    safeguards[q.id] = answerTo(q.id);
    need(!safeguards[q.id], 'an answer to “' + q.text + '”', document.querySelector('input[name="' + q.id + '"]'), $('row-' + q.id));
  }
  need($('ob_made').checked && !$('ob_number').value, 'the OB number', $('ob_number'));
  if (missing.length) return wrong('Still needed: ' + missing.map(m => m[0]).join('; ') + '.', missing[0][1]);
  const adr = {};
  for (const c of cfg.adr) if (asksAdr(c) && $('adr-' + c.id).value) adr[c.id] = $('adr-' + c.id).value;
  $('save').disabled = true;
  try {
    const out = await send('/api/records', 'POST', {
      station_id: $('station').value, officer: $('officer').value, offences: chosen,
      other_specify: $('other_specify').value, value: asksValue() ? numberOrNull('value') : null, age: numberOrNull('age'),
      gender: $('gender').value, vulnerabilities: [...document.querySelectorAll('input[name="vuln"]:checked')].map(i => i.value),
      safeguards, adr, third_party: $('third_party').checked, ob_made: $('ob_made').checked,
      ob_number: numberOrNull('ob_number'), ob_date: $('ob_date').value, description: $('description').value});
    showResult(out, '✓ Record saved: ' + out.record.ref);
    clearForm();
    refresh();
  } catch (e) { wrong('NOT SAVED. ' + e.message); } finally { $('save').disabled = false; }
}

function showResult(out, title) {
  const r = current = out.record;
  $('saved').textContent = title;
  $('ob-text').textContent = cfg.ob_notice;
  drawOb();
  $('outcome').className = 'outcome f-' + r.flag;
  $('oc-title').textContent = out.flag_label;
  $('oc-text').textContent = out.flag_text;
  list($('oc-reasons'), r.reasons);
  list($('oc-safeguards'), r.safeguards.map(s => cfg.safeguards[s]));
  show($('oc-sg-box'), r.safeguards.length > 0);
  list($('oc-notes'), out.notes);
  show($('oc-notes-box'), out.notes.length > 0);
  $('oc-rule').textContent = 'Rule ' + r.rule + ', rules version ' + r.rules_version;
  drawDocs(out);
  show($('intake'), false); show($('result'), true);
  $('saved').focus(); window.scrollTo(0, 0);
}

function drawOb() {
  const made = current.ob_status === 'Made';
  $('ob-state').textContent = made ? 'OB entry made: number ' + obText(current) + '.' : 'OB entry: PENDING.';
  $('ob-box').classList.toggle('done', made);
  $('ob-now').textContent = made ? 'Correct OB number' : 'Enter OB number';
  $('ob-now').className = made ? 'btn btn-s small' : 'btn btn-p';
}

function drawDocs(out) {
  const path = encodeURI(current.ref);
  for (const kind of ['consent', 'referral']) { $('doc-' + kind).href = '/doc/' + kind + '/' + path; show($('doc-' + kind), out[kind]); }
}

async function openCase(ref) {
  try { const out = await api('/api/records/' + encodeURI(ref)); view('desk'); showResult(out, 'Saved case: ' + ref + ' · ' + out.record.status); }
  catch (e) { message($('page-error'), e.message); }
}

function nextCase() { current = null; show($('result'), false); show($('intake'), true); window.scrollTo(0, 0); $('find').focus(); }

function demoCase() {
  if (!okToLose()) return;
  clearForm();
  if (!$('station').value) { $('station').value = cfg.stations[0].id; stationChanged(); }
  if (!$('officer').value) $('officer').value = 'Cpl. J. Doe / 12345';
  if (offenceById('boundary')) chosen = ['boundary'];
  $('value').value = 0; $('age').value = 35;
  cfg.questions.forEach(q => { document.querySelector('input[name="' + q.id + '"][value="no"]').checked = true; });
  $('description').value = 'Dispute over where a shared boundary line runs between two plots.';
  drawForm();
}

// ------------------------------------------------------- change a saved case
const heldNow = () => !!$('pr-custody') && cfg.held.includes($('pr-custody').value);
function drawHeld() { if ($('fld-pr-held_reason')) show($('fld-pr-held_reason'), heldNow()); }

function drawStatus() {
  $('dlg-notes-label').textContent = $('dlg-status').value === 'Escalated' ? 'Reason for escalating (at least 10 characters, no names)' : 'Notes (optional, no names)';
}

async function openDialog(ref, action) {
  if (!$('officer').value.trim()) { alert('Enter your name or badge number at the top of the page first.'); $('officer').focus(); return; }
  let out = null;
  if (action === 'update') try { out = await api('/api/records/' + encodeURI(ref)); } catch (e) { message($('page-error'), e.message); return; }
  const text = {
    ob_made: ['OB entry for ' + ref, 'Copy the number and date from the Occurrence Book.'],
    update: ['Update ' + ref, 'The original flag and the OB entry stay on record. Every change is logged.'],
    reset: ['Reset demo data', 'This removes your records and puts the invented sample cases back.'],
  }[action];
  $('dlg-title').textContent = text[0]; $('dlg-text').textContent = text[1];
  message($('dlg-error'), '');
  show($('dlg-fields'), !!out);
  show($('dlg-ob'), action === 'ob_made');
  if (action === 'ob_made') {
    const r = rows.find(x => x.ref === ref) || current;
    $('dlg-ob-number').value = r.ob_number || ''; $('dlg-ob-date').value = r.ob_date || r.date; $('dlg-ob-date').max = localDay();
  }
  if (out) {
    const r = out.record;
    cfg.progress.forEach(c => { $('pr-' + c.id).value = r[c.id]; });
    if ($('fld-pr-referral')) show($('fld-pr-referral'), r.referral !== '' || out.referral || DIVERT.includes(r.flag));
    const status = [[r.status, r.status === 'Open' ? 'Still open' : r.status]];
    if (r.status === 'Open') status.push(['Closed', 'Closed']);
    if (r.status !== 'Escalated' && out.can_escalate) status.push(['Escalated', 'Escalate to the formal process']);
    fill($('dlg-status'), status.map(([value, textContent]) => el('option', {value, textContent})));
    $('dlg-date').min = r.date; $('dlg-date').max = $('dlg-date').value = localDay();
    $('dlg-notes').value = r.notes;
    drawHeld(); drawStatus();
  }
  $('dlg-ok').textContent = action === 'reset' ? 'Confirm' : 'Save';
  dialogSave = async () => {
    if (action === 'reset') return api('/api/records', 'DELETE');
    const data = {action, officer: $('officer').value};
    if (out) {
      cfg.progress.forEach(c => { data[c.id] = $('pr-' + c.id).value; });
      if (!heldNow()) data.held_reason = '';
      Object.assign(data, {status: $('dlg-status').value, date: $('dlg-date').value, notes: $('dlg-notes').value});
    }
    if (action === 'ob_made') Object.assign(data, {ob_number: numberOrNull('dlg-ob-number'), ob_date: $('dlg-ob-date').value});
    const saved = await send('/api/records/' + encodeURI(ref), 'PUT', data);
    if (current && current.ref === ref) { current = saved.record; drawOb(); drawDocs(saved); $('saved').textContent = '✓ Updated: ' + ref + ' · ' + current.status; }
  };
  $('dlg').showModal();
}

async function submitDialog(ev) {
  ev.preventDefault();
  $('dlg-ok').disabled = true;
  try { await dialogSave(); $('dlg').close(); await refresh(); } catch (e) { message($('dlg-error'), 'NOT SAVED. ' + e.message); } finally { $('dlg-ok').disabled = false; }
}

// ---------------------------------------------------------------- dashboard
async function refresh(byItself) {
  if (!$('station').value) { rows = []; lastData = ''; $('cnt').textContent = '–'; drawDash(); return; }
  const station = $('station').value;
  let out;
  try { out = await api('/api/records?station_id=' + encodeURIComponent(station) + (byItself === true ? '&poll=1' : '')); } catch (e) {
    if (e.signed_out) return;
    message($('page-error'), 'Records could not be loaded, so the figures below may be out of date. ' + e.message); return;
  }
  if (station !== $('station').value) return;        // station changed while loading
  message($('page-error'), '');
  const data = JSON.stringify(out);
  if (data === lastData) return;
  lastData = data; rows = out.records; today = out.today;
  $('cnt').textContent = rows.length;
  drawDash();
}

function item(r, extra, ...actions) {
  return el('div', {className: 'item'}, el('div', {}, el('b', {textContent: r.ref}), ' ' + r.offence_labels.join('; '),
    el('div', {className: 'hint', textContent: extra})),
    el('div', {className: 'btnrow'}, ...actions.map(([t, a]) =>
      el('button', {type: 'button', className: 'btn btn-s small', textContent: t, onclick: () => openDialog(r.ref, a)}))));
}

function bars(box, items, total) {
  fill(box, items.map(([label, n]) => {
    const p = total ? Math.round(n / total * 100) : 0, inner = el('div', {className: 'fill'});
    inner.style.width = p + '%';
    return el('div', {className: 'bar'}, el('div', {}, el('span', {textContent: label}), el('b', {textContent: n + ' (' + p + '%)'})),
      el('div', {className: 'track'}, inner));
  }));
}

// Long lists show the first five, so they never bury the rest of the page.
function drawItems(box, items) {
  const rest = items.slice(5);
  fill(box, items.slice(0, 5));
  if (rest.length) box.append(el('details', {}, el('summary', {textContent: 'Show ' + rest.length + ' more'}), ...rest));
}

function drawDash() {
  const none = !$('station').value;
  const divert = rows.filter(r => DIVERT.includes(r.flag));
  const known = divert.filter(r => r.custody), held = known.filter(r => cfg.held.includes(r.custody));
  const oldest = key => (a, b) => a[key].localeCompare(b[key]);
  const pending = rows.filter(r => r.ob_status === 'Pending').sort(oldest('created_at'));
  const due = rows.filter(r => r.status === 'Open' && r.follow_up_date && r.follow_up_date <= today).sort(oldest('follow_up_date'));
  $('m-total').textContent = none ? '–' : rows.length;
  $('m-divert').textContent = none ? '–' : divert.length + (rows.length ? ' (' + Math.round(divert.length / rows.length * 100) + '%)' : '');
  $('m-held').textContent = known.length ? held.length + ' of ' + known.length : '–';
  $('m-held-text').textContent = 'Of these, held' + (divert.length > known.length ? ' (' + (divert.length - known.length) + ' not recorded yet)' : '');
  $('m-ob').textContent = none ? '–' : pending.length;
  show($('ob-panel'), pending.length > 0);
  drawItems($('ob-list'), pending.map(r => item(r, 'Recorded ' + r.date, ['Enter OB number', 'ob_made'])));
  const book = {};
  rows.filter(r => r.ob_number).forEach(r => { (book[obText(r)] = book[obText(r)] || []).push(r); });
  const same = Object.values(book).filter(x => x.length > 1).flat();
  show($('same-panel'), same.length > 0);
  drawItems($('same-list'), same.map(r => item(r, 'OB number ' + obText(r), ['Correct OB number', 'ob_made'])));
  drawMonths(); drawObDay();
  show($('due-panel'), due.length > 0);
  drawItems($('due-list'), due.map(r => item(r, 'Due ' + r.follow_up_date + ' · ' + flagLabel(r.flag), ['Update', 'update'])));
  bars($('bars'), cfg.flags.slice().reverse().map(f => [f.label, rows.filter(r => r.flag === f.id).length]), rows.length);
  const why = cfg.progress.find(c => c.id === 'held_reason');
  bars($('held-bars'), held.length ? [...(why ? why.options : []), {id: '', label: 'Reason not recorded'}]
    .map(o => [o.label, held.filter(r => r.held_reason === o.id).length]).filter(x => x[1]) : [], held.length);
  if (!held.length) $('held-bars').textContent = 'None recorded.';
  drawLog();
}

// Last month first: a finished month is the one to share.
function drawMonths() {
  if (!today || $('month').options.length) return;
  const [y, m] = today.split('-').map(Number), names = [];
  for (let i = 1; i <= 12; i++) names.push(new Date(Date.UTC(y, m - 1 - i, 1)));
  names.push(new Date(Date.UTC(y, m - 1, 1)));
  fill($('month'), names.map((d, i) => el('option', {value: d.toISOString().slice(0, 7),
    textContent: d.toLocaleDateString('en-GB', {month: 'long', year: 'numeric', timeZone: 'UTC'}) + (i === 12 ? ' (not finished)' : '')})));
}

function drawObDay() {
  if (!$('ob-day').value && today) $('ob-day').value = today;
  const found = rows.filter(r => r.ob_number && r.ob_date === $('ob-day').value).map(r => r.ob_number).sort((a, b) => a - b);
  $('ob-day-list').textContent = !$('station').value ? 'Choose a station first.'
    : found.length ? 'In PDTS: OB numbers ' + found.join(', ') + '.' : 'No OB numbers are recorded in PDTS for this day.';
}

function drawLog() {
  const q = $('search').value.trim().toLowerCase();
  const found = rows.filter(r => [r.ref, r.ob_number ? 'OB ' + obText(r) : '', r.officer, r.status, flagLabel(r.flag), ...r.offence_labels].join(' ').toLowerCase().includes(q));
  const td = (...k) => el('td', {}, ...k);
  const button = (r, label, onclick) => { const b = el('button', {type: 'button', className: 'btn btn-s small', textContent: label, onclick}); b.setAttribute('aria-label', label + ' ' + r.ref); return b; };
  fill($('log'), found.map(r => el('tr', {}, td(el('b', {textContent: r.ref})), td(r.date),
    td(el('span', {className: r.ob_status.toLowerCase(), textContent: r.ob_number ? 'No. ' + r.ob_number : r.ob_status})),
    td(r.offence_labels.join('; ')), td(el('span', {className: 'pill f-' + r.flag, textContent: flagLabel(r.flag)})),
    td(!r.custody ? '—' : cfg.held.includes(r.custody) ? 'Yes' : 'No'), td(r.status === 'Open' && r.follow_up_date || '—'), td(r.status),
    td(el('div', {className: 'btnrow'}, button(r, 'Open', () => openCase(r.ref)), button(r, 'Update', () => openDialog(r.ref, 'update')))))));
  $('log-empty').textContent = !$('station').value ? 'Choose a station to see its cases.' : found.length ? '' : q ? 'No case matches this search.' : 'No cases recorded yet.';
}

function view(name) {
  for (const v of ['desk', 'dash', 'settings']) if ($('v-' + v)) { show($('v-' + v), v === name); $('nb-' + v).classList.toggle('on', v === name); }
  if (name === 'dash') refresh();
  window.scrollTo(0, 0);
}

function stationChanged() {
  try { localStorage.setItem('pdts_station', $('station').value); } catch (e) { /* not available */ }
  if (current) nextCase();
  rows = []; lastData = '';
  drawDash(); refresh();
}

// Printouts open inside the page, so they work the same in a browser and in the station window.
function openPrintout(url) { $('viewer-frame').src = url; $('viewer').showModal(); }

function exportFile(kind) {
  if (!$('station').value) { alert('Choose a station first.'); return; }
  el('a', {href: '/api/export/' + kind + '?station_id=' + encodeURIComponent($('station').value), download: ''}).click();
}

$('category').addEventListener('change', pickCategory);
$('offence').addEventListener('change', () => addOffence($('offence').value));
$('find').addEventListener('input', findOffences);
$('intake').addEventListener('input', () => { dirty = true; });
$('intake').addEventListener('change', drawForm);
$('age').addEventListener('input', drawForm);
// Enter picks the first match. It never saves the case by accident.
$('intake').addEventListener('keydown', e => {
  if (e.key !== 'Enter' || e.target.tagName !== 'INPUT') return;
  e.preventDefault();
  if (e.target === $('find') && $('found').firstChild) $('found').firstChild.click();
});
window.addEventListener('beforeunload', e => { if (dirty) e.preventDefault(); });
$('station').addEventListener('change', stationChanged);
$('intake').addEventListener('submit', saveCase);
if ($('demo-case')) $('demo-case').addEventListener('click', demoCase);
$('clear-form').addEventListener('click', () => { if (okToLose()) clearForm(); });
$('next').addEventListener('click', nextCase);
$('ob-now').addEventListener('click', () => openDialog(current.ref, 'ob_made'));
$('update-now').addEventListener('click', () => openDialog(current.ref, 'update'));
$('dlg-status').addEventListener('change', drawStatus);
$('end-shift').addEventListener('click', () => {
  if (!cfg.demo) { signOut(); return; }
  if (!okToLose()) return; $('officer').value = ''; clearForm(); if (current) nextCase(); view('desk'); $('officer').focus(); });
$('nb-desk').addEventListener('click', () => view('desk'));
$('nb-dash').addEventListener('click', () => view('dash'));
$('search').addEventListener('input', drawLog);
document.querySelectorAll('.printout').forEach(a => a.addEventListener('click', e => { e.preventDefault(); openPrintout(a.href); }));
$('viewer-print').addEventListener('click', () => $('viewer-frame').contentWindow.print());
$('viewer-close').addEventListener('click', () => $('viewer').close());
$('viewer').addEventListener('close', () => { $('viewer-frame').src = 'about:blank'; });
$('ob-day').addEventListener('change', drawObDay);
$('open-report').addEventListener('click', () => {
  if (!$('station').value) { alert('Choose a station first.'); return; }
  openPrintout('/report/monthly?station_id=' + encodeURIComponent($('station').value) + '&month=' + $('month').value);
});
$('exp-register').addEventListener('click', () => exportFile('register'));
$('exp-cases').addEventListener('click', () => exportFile('cases'));
if ($('reset')) $('reset').addEventListener('click', () => openDialog('', 'reset'));
$('dlg-form').addEventListener('submit', submitDialog);
$('dlg-cancel').addEventListener('click', () => $('dlg').close());
// The station version signs someone in first, then starts the page (station.js).
if ($('demo-case')) start();
