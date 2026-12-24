'use strict';
// The page only collects answers and shows results. Flags, reference numbers,
// privacy checks and dates all come from the server. Rules are in rules.toml.
const $ = id => document.getElementById(id);
const show = (el, on) => el.classList.toggle('hidden', !on);
let cfg = null, rows = [], today = '', lastData = '', current = null, chosen = [], dialogSave = null;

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
const flagLabel = id => (cfg.flags.find(f => f.id === id) || {label: id}).label;

function message(box, text) { box.textContent = text || ''; show(box, !!text); }

async function api(url, method, data) {
  let res;
  try {
    res = await fetch(url, {method: method || 'GET', headers: data ? {'Content-Type': 'application/json'} : {},
      body: data ? JSON.stringify(data) : undefined});
  } catch (e) { throw new Error('PDTS is not responding. Check that it is still running.'); }
  const out = await res.json().catch(() => ({}));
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
  $('versions').textContent = 'v' + cfg.app_version + ' · schema ' + cfg.schema_version + ' · rules ' + cfg.rules_version;
  $('station').append(...cfg.stations.map(s => el('option', {value: s.id, textContent: s.name})));
  try { $('station').value = localStorage.getItem('pdts_station') || ''; } catch (e) { /* not available */ }
  if (!$('station').value) $('station').value = '';
  fill($('category'), options(cfg.categories, '— select category —'));
  fill($('gender'), cfg.genders.map(g => el('option', {value: g, textContent: g})));
  $('gender').value = cfg.genders[cfg.genders.length - 1];
  fill($('questions'), cfg.questions.map(q => {
    const id = 'q-' + q.id;
    const answers = el('div', {className: 'answers'}, ...[['yes', 'Yes'], ['no', 'No'], ['unknown', 'Not known']].map(([v, t]) =>
      el('label', {}, el('input', {type: 'radio', name: q.id, value: v}), t)));
    answers.setAttribute('role', 'radiogroup'); answers.setAttribute('aria-labelledby', id);
    return el('div', {className: 'question'}, el('span', {id, textContent: q.text}), answers);
  }));
  fill($('vulnerabilities'), cfg.vulnerabilities.map(v =>
    el('label', {}, el('input', {type: 'checkbox', name: 'vuln', value: v.id}), v.label)));
  show($('vuln-set'), cfg.vulnerabilities.length > 0);
  fill($('adr'), cfg.adr.map(c => {
    const label = el('label', {textContent: c.label}); label.htmlFor = 'adr-' + c.id;
    return el('div', {className: 'fld'}, label, el('select', {id: 'adr-' + c.id}, ...options(c.options, '— select —')));
  }));
  clearForm();
  await refresh();
  setInterval(() => { if (!$('v-dash').classList.contains('hidden')) refresh(); }, 5000);
}

// -------------------------------------------------------------- intake form
function offenceById(id) { return cfg.categories.flatMap(c => c.offences).find(o => o.id === id); }

function pickCategory() {
  const c = cfg.categories.find(x => x.id === $('category').value);
  fill($('offence'), options(c ? c.offences : [], c ? '— select offence or matter —' : '— select category first —'));
  if (c && c.offences.length === 1) { $('offence').value = c.offences[0].id; addOffence(); }
}

function addOffence() {
  const id = $('offence').value;
  if (id && !chosen.includes(id) && chosen.length < 5) chosen.push(id);
  drawChosen();
}

function drawChosen() {
  fill($('chosen'), chosen.map(id => {
    const o = offenceById(id);
    const x = el('button', {type: 'button', textContent: '×', onclick: () => {
      chosen = chosen.filter(c => c !== id); $('offence').value = ''; drawChosen(); }});
    x.setAttribute('aria-label', 'Remove ' + o.label);
    return el('li', {}, o.label, x);
  }));
  show($('fld-other'), chosen.includes('other'));
  show($('adr-set'), chosen.some(id => offenceById(id).adr));
}

function clearForm() {
  $('intake').reset();
  chosen = [];
  $('gender').value = cfg.genders[cfg.genders.length - 1];
  pickCategory(); drawChosen();
  message($('form-error'), '');
}

const numberOrNull = id => $(id).value.trim() === '' ? null : Number($(id).value);

async function saveCase(ev) {
  ev.preventDefault();
  const wrong = (text, field) => { message($('form-error'), text); $('form-error').scrollIntoView({block: 'center'}); if (field) field.focus(); };
  if (!$('station').value) return wrong('Choose the station at the top of the page.', $('station'));
  if (!$('officer').value.trim()) return wrong('Enter the officer name or badge number at the top of the page.', $('officer'));
  if (!chosen.length) return wrong('Choose what is alleged.', $('category'));
  if (!$('age').value) return wrong('Enter an age. Estimate it if it is not known.', $('age'));
  const safeguards = {};
  for (const q of cfg.questions) {
    const a = document.querySelector('input[name="' + q.id + '"]:checked');
    if (!a) return wrong('Answer every safeguard question. Choose “Not known” if you are not sure.', document.querySelector('input[name="' + q.id + '"]'));
    safeguards[q.id] = a.value;
  }
  const adr = {};
  if (chosen.some(id => offenceById(id).adr)) for (const c of cfg.adr) if ($('adr-' + c.id).value) adr[c.id] = $('adr-' + c.id).value;
  $('save').disabled = true;
  try {
    const out = await send('/api/records', 'POST', {
      station_id: $('station').value, officer: $('officer').value, offences: chosen,
      other_specify: $('other_specify').value, value: numberOrNull('value'), age: numberOrNull('age'),
      gender: $('gender').value, vulnerabilities: [...document.querySelectorAll('input[name="vuln"]:checked')].map(i => i.value),
      safeguards, adr, third_party: $('third_party').checked, ob_made: $('ob_made').checked, description: $('description').value});
    showResult(out);
    clearForm();
    refresh();
  } catch (e) { wrong('NOT SAVED. ' + e.message); } finally { $('save').disabled = false; }
}

function showResult(out) {
  const r = current = out.record;
  $('saved').textContent = '✓ Record saved: ' + r.ref;
  $('ob-text').textContent = out.ob_notice;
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
  drawDocs();
  show($('intake'), false); show($('result'), true);
  $('saved').focus(); window.scrollTo(0, 0);
}

function drawOb() {
  const made = current.ob_status === 'Made';
  $('ob-state').textContent = made ? 'OB entry: made.' : 'OB entry: PENDING.';
  $('ob-box').classList.toggle('done', made);
  show($('ob-now'), !made);
}

function drawDocs() {
  const open = current.status === 'Open', path = encodeURI(current.ref);
  $('doc-consent').href = '/doc/consent/' + path;
  $('doc-referral').href = '/doc/referral/' + path;
  show($('doc-consent'), open && current.flag === 'ADR');
  show($('doc-referral'), open && ['ADR', 'CIVIL', 'TRAFFIC', 'CHILDREN'].includes(current.flag));
  show($('disagree'), open && !!current.follow_up_date);
}

function nextCase() { current = null; show($('result'), false); show($('intake'), true); window.scrollTo(0, 0); $('category').focus(); }

function demoCase() {
  clearForm();
  if (!$('station').value) { $('station').value = cfg.stations[0].id; stationChanged(); }
  if (!$('officer').value) $('officer').value = 'Cpl. J. Doe / 12345';
  if (offenceById('boundary')) { chosen = ['boundary']; drawChosen(); }
  $('value').value = 0; $('age').value = 35;
  cfg.questions.forEach(q => { document.querySelector('input[name="' + q.id + '"][value="no"]').checked = true; });
  $('description').value = 'Dispute over where a shared boundary line runs between two plots.';
}

// ------------------------------------------------------- change a saved case
function openDialog(ref, action) {
  if (!$('officer').value.trim()) { alert('Enter the officer name or badge number at the top of the page first.'); $('officer').focus(); return; }
  const text = {
    ob_made: ['Mark OB entry as made', 'Confirm that the Occurrence Book entry for ' + ref + ' has been made.'],
    resolve: ['Record an outcome', 'Record how ' + ref + ' ended. The original flag and the OB entry stay on record.'],
    escalate: ['Escalate to formal process', ref + ' will be marked as escalated. Your reason and name are logged. The original flag stays on record.'],
    reset: ['Reset demo data', 'This removes your records and puts the invented sample cases back.'],
  }[action];
  $('dlg-title').textContent = text[0]; $('dlg-text').textContent = text[1];
  message($('dlg-error'), '');
  const fields = action in cfg.outcomes;
  show($('dlg-fields'), fields);
  if (fields) fill($('dlg-outcome'), options(cfg.outcomes[action].map(o => ({id: o, label: o})), '— select —'));
  $('dlg-notes').value = '';
  $('dlg-notes-label').textContent = action === 'escalate' ? 'Reason (at least 10 characters, no names)' : 'Notes (optional, no names)';
  $('dlg-ok').textContent = fields ? 'Save' : 'Confirm';
  dialogSave = async () => {
    if (action === 'reset') return api('/api/records', 'DELETE');
    const data = {action, officer: $('officer').value};
    if (fields) Object.assign(data, {outcome: $('dlg-outcome').value, notes: $('dlg-notes').value});
    const out = await send('/api/records/' + encodeURI(ref), 'PUT', data);
    if (current && current.ref === ref) { current = out.record; drawOb(); drawDocs(); }
  };
  $('dlg').showModal();
}

async function submitDialog(ev) {
  ev.preventDefault();
  $('dlg-ok').disabled = true;
  try { await dialogSave(); $('dlg').close(); await refresh(); } catch (e) { message($('dlg-error'), 'NOT SAVED. ' + e.message); } finally { $('dlg-ok').disabled = false; }
}

// ---------------------------------------------------------------- dashboard
async function refresh() {
  if (!$('station').value) { rows = []; lastData = ''; $('cnt').textContent = '–'; drawDash(); return; }
  const station = $('station').value;
  let out;
  try { out = await api('/api/records?station_id=' + encodeURIComponent(station)); } catch (e) {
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

function drawDash() {
  const none = !$('station').value;
  const divert = rows.filter(r => ['ADR', 'CIVIL'].includes(r.flag) && r.status !== 'Escalated').length;
  const pending = rows.filter(r => r.ob_status === 'Pending');
  const due = rows.filter(r => r.status === 'Open' && r.follow_up_date && r.follow_up_date <= today);
  $('m-total').textContent = none ? '–' : rows.length;
  $('m-divert').textContent = none ? '–' : divert;
  $('m-share').textContent = rows.length ? Math.round(divert / rows.length * 100) + '%' : '–';
  $('m-ob').textContent = none ? '–' : pending.length;
  show($('ob-panel'), pending.length > 0);
  fill($('ob-list'), pending.map(r => item(r, 'Recorded ' + r.date, ['Mark OB entry as made', 'ob_made'])));
  show($('due-panel'), due.length > 0);
  fill($('due-list'), due.map(r => item(r, 'Due ' + r.follow_up_date + ' · ' + flagLabel(r.flag), ['Record outcome', 'resolve'], ['Escalate', 'escalate'])));
  fill($('bars'), cfg.flags.slice().reverse().map(f => {
    const n = rows.filter(r => r.flag === f.id).length, p = rows.length ? Math.round(n / rows.length * 100) : 0;
    const inner = el('div', {className: 'fill'}); inner.style.width = p + '%';
    return el('div', {className: 'bar'}, el('div', {}, el('span', {textContent: f.label}), el('b', {textContent: n + ' (' + p + '%)'})),
      el('div', {className: 'track'}, inner));
  }));
  drawLog();
}

function drawLog() {
  const q = $('search').value.trim().toLowerCase();
  const found = rows.filter(r => [r.ref, r.officer, flagLabel(r.flag), ...r.offence_labels].join(' ').toLowerCase().includes(q));
  const td = (...k) => el('td', {}, ...k);
  fill($('log'), found.map(r => el('tr', {}, td(el('b', {textContent: r.ref})), td(r.date),
    td(el('span', {className: r.ob_status.toLowerCase(), textContent: r.ob_status})),
    td(r.offence_labels.join('; ')), td(r.age_band), td(el('span', {className: 'pill f-' + r.flag, textContent: flagLabel(r.flag)})),
    td(r.safeguards.map(s => cfg.safeguards[s] || s).join('; ') || '—'), td(r.follow_up_date || '—'), td(r.status + (r.outcome ? ': ' + r.outcome : '')))));
  $('log-empty').textContent = !$('station').value ? 'Choose a station to see its cases.' : found.length ? '' : q ? 'No case matches this search.' : 'No cases recorded yet.';
}

function view(name) {
  for (const v of ['desk', 'dash']) { show($('v-' + v), v === name); $('nb-' + v).classList.toggle('on', v === name); }
  if (name === 'dash') refresh();
  window.scrollTo(0, 0);
}

function stationChanged() {
  try { localStorage.setItem('pdts_station', $('station').value); } catch (e) { /* not available */ }
  if (current) nextCase();
  rows = []; lastData = '';
  drawDash(); refresh();
}

function exportFile(kind) {
  if (!$('station').value) { alert('Choose a station first.'); return; }
  location.href = '/api/export/' + kind + '?station_id=' + encodeURIComponent($('station').value);
}

$('category').addEventListener('change', pickCategory);
$('offence').addEventListener('change', addOffence);
$('station').addEventListener('change', stationChanged);
$('intake').addEventListener('submit', saveCase);
$('demo-case').addEventListener('click', demoCase);
$('clear-form').addEventListener('click', clearForm);
$('next').addEventListener('click', nextCase);
$('ob-now').addEventListener('click', () => openDialog(current.ref, 'ob_made'));
$('disagree').addEventListener('click', () => openDialog(current.ref, 'escalate'));
$('end-shift').addEventListener('click', () => { $('officer').value = ''; clearForm(); if (current) nextCase(); view('desk'); $('officer').focus(); });
$('nb-desk').addEventListener('click', () => view('desk'));
$('nb-dash').addEventListener('click', () => view('dash'));
$('search').addEventListener('input', drawLog);
$('exp-register').addEventListener('click', () => exportFile('register'));
$('exp-cases').addEventListener('click', () => exportFile('cases'));
$('reset').addEventListener('click', () => openDialog('', 'reset'));
$('dlg-form').addEventListener('submit', submitDialog);
$('dlg-cancel').addEventListener('click', () => $('dlg').close());
start();
