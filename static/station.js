'use strict';
// Station version only: set-up, signing in, and the commander's settings.
// Everything here is checked again by the server.
const P = '/api/station/';
let started = false, lastUser = null, lastTouch = 0;
const post = (path, data) => api(P + path, 'POST', data || {});

function gate(name) {
  document.querySelectorAll('.gate').forEach(f => show(f, f.id === 'g-' + name));
  document.querySelectorAll('.gate input').forEach(i => { if (i.type === 'password' || /code|last/.test(i.id)) i.value = ''; });
  message($('gate-error'), ''); message($('gate-ok'), '');
  show($('gate'), true); show($('app'), false);
  const first = document.querySelector('#g-' + name + ' input'); if (first) first.focus();
}

// Asks the server which screen to show.
async function whereAmI() {
  let s;
  try { s = await api(P + 'state'); } catch (e) { show($('gate'), true); message($('gate-error'), e.message); return; }
  $('g-station').textContent = s.station || '';
  if (s.state === 'show_code') { gate('show_code'); $('sc-code').textContent = s.code; return; }
  if (s.state === 'change_pin') { gate('change_pin'); show($('cp-back'), false); return; }
  if (s.state !== 'ready') { gate(s.state); return; }
  // A form left open belongs to whoever was typing it.
  if (started && lastUser !== s.user_id) { clearForm(); if (current) nextCase(); view('desk'); }
  $('gate').classList.add('hidden'); show($('app'), true);
  $('who').textContent = s.user; $('officer').value = s.user;
  $('station-name').textContent = s.station;
  show($('nb-settings'), s.commander);
  document.querySelectorAll('.commander').forEach(x => show(x, s.commander));
  fill($('warnings'), s.warnings.map(w => el('div', {className: 'alert warn', textContent: w})));
  if (!started) { started = true; await start(); } else { lastData = ''; await refresh(); }
  lastUser = s.user_id;
  if (!$('intake').classList.contains('hidden') && !$('v-desk').classList.contains('hidden')) $('find').focus();
}

// Called by app.js when the server says nobody is signed in.
let returning = false;
function signedOut(text) {
  if (returning || !$('gate').classList.contains('hidden')) return;
  returning = true;
  document.querySelectorAll('dialog[open]').forEach(d => d.close());
  whereAmI().then(() => { message($('gate-error'), text); returning = false; });
}

async function signOut() {
  if (!okToLose()) return;
  clearForm(); if (current) nextCase();
  try { await post('sign-out'); } catch (e) { /* already signed out */ }
  rows = []; lastData = ''; drawDash(); view('desk');
  whereAmI();
}

// Runs a form's request, shows any problem beside it, and stops double presses.
function onSubmit(id, work, errorBox) {
  $(id).addEventListener('submit', async ev => {
    ev.preventDefault();
    const button = $(id).querySelector('button.btn');
    button.disabled = true; message($(errorBox || 'gate-error'), '');
    try { await work(); } catch (e) { message($(errorBox || 'gate-error'), e.message); $(errorBox || 'gate-error').scrollIntoView({block: 'center'}); } finally { button.disabled = false; }
  });
}
const v = id => $(id).value;
function same(a, b) { if (v(a) !== v(b)) throw new Error('The two new PINs are not the same.'); }

onSubmit('g-sign_in', async () => { await post('sign-in', {number: v('in-number'), pin: v('in-pin')}); $('in-number').value = ''; await whereAmI(); });
onSubmit('g-change_pin', async () => { same('cp-new', 'cp-again'); await post('pin', {pin: v('cp-old'), new_pin: v('cp-new')}); await whereAmI(); });
onSubmit('g-reset', async () => {
  await post('reset-commander', {number: v('rs-number'), code: v('rs-code'), pin: v('rs-pin')});
  gate('sign_in'); message($('gate-ok'), 'Your new PIN is set. Sign in with it.');
});
onSubmit('g-setup', async () => {
  same('su-pin', 'su-again');
  await post('set-up', {station: v('su-station'), code: v('su-code'), sub_county: v('su-sub'), county: v('su-county'),
    name: v('su-name'), number: v('su-number'), pin: v('su-pin'), permission: $('su-permission').checked});
  await whereAmI();
});
onSubmit('g-restore', async () => { await post('restore', {path: v('re-path'), code: v('re-code')}); await whereAmI(); message($('gate-ok'), 'The records are restored. Sign in as usual.'); });
onSubmit('g-locked', async () => { await post('unlock', {code: v('lk-code')}); await whereAmI(); });
onSubmit('g-show_code', async () => { await post('code', {last: v('sc-last')}); $('sc-code').textContent = ''; await whereAmI(); });
document.querySelectorAll('[data-go]').forEach(b => b.addEventListener('click', () => gate(b.dataset.go)));
async function browse(kind, into, box) {
  try { const out = await post('browse', {kind}); if (out.path) $(into).value = out.path; } catch (e) { message($(box), e.message); }
}
$('re-browse').addEventListener('click', () => browse('backup', 're-path', 'gate-error'));
$('cp-back').addEventListener('click', whereAmI);
$('change-pin').addEventListener('click', () => { gate('change_pin'); show($('cp-back'), true); });

// ---------------------------------------------------------------- settings
const DID = {SET_UP: 'Set up PDTS', RULES_CHANGED: 'Rules file changed', BACKED_UP: 'Backed up', RESTORED: 'Restored from a backup',
  UNLOCKED_WITH_CODE: 'Unlocked with the recovery code', WRONG_PIN: 'Wrong PIN', SIGNED_IN: 'Signed in', SIGNED_OUT: 'Signed out',
  PIN_CHANGED: 'Changed own PIN', COMMANDER_PIN_RESET: 'Commander PIN reset with the code', COMMANDER_PIN_RESET_REFUSED: 'Commander PIN reset refused',
  OFFICER_ADDED: 'Added someone', NEW_PIN_GIVEN: 'Gave a new PIN', OFFICER_REMOVED: 'Closed an account', OFFICER_RETURNED: 'Reopened an account',
  RECOVERY_CODE_WRITTEN_DOWN: 'Wrote down the recovery code', RECOVERY_CODE_SHOWN: 'Viewed the recovery code',
  BACKUP_FOLDER_CHOSEN: 'Chose the backup folder', CREATED: 'Recorded a case', OB_MADE: 'Entered the OB number', UPDATE: 'Updated a case'};
const when = t => t ? t.slice(0, 10) + ' ' + t.slice(11, 16) : '';

async function drawSettings() {
  let s;
  try { s = await api(P + 'settings'); } catch (e) { message($('set-error'), e.message); return; }
  const td = (...k) => el('td', {}, ...k);
  fill($('set-users'), s.users.map(u => {
    const act = (text, action, ask) => el('button', {type: 'button', className: 'btn btn-s small', textContent: text, onclick: async () => {
      if (!confirm(ask + ' ' + u.name + '?')) return;
      message($('set-error'), ''); message($('set-ok'), '');
      try {
        const out = await api(P + 'officers/' + u.id, 'PUT', {action});
        await drawSettings();
        message($('set-ok'), out.pin ? pinNote(u.name, out.pin) : 'Saved.'); window.scrollTo(0, 0);
      } catch (e) { message($('set-error'), e.message); window.scrollTo(0, 0); }
    }});
    const buttons = u.number === $('who').textContent.split(' / ').pop() ? ['You'] : u.active
      ? [act('Give a new PIN', 'new_pin', 'Give a new PIN to'), act('Close account', 'remove', 'Close the account of')] : [act('Reopen account', 'return', 'Reopen the account of')];
    return el('tr', {}, td(el('b', {textContent: u.name})), td(u.number), td(u.role_label),
      td(!u.active ? 'Closed' : u.waiting ? 'Waiting after wrong PINs' : u.must_change ? 'Has not chosen a PIN yet' : 'Active'), td(el('div', {className: 'btnrow'}, ...buttons)));
  }));
  if (document.activeElement !== $('bk-folder')) $('bk-folder').value = s.backup_folder;
  $('bk-status').textContent = s.backup_problem ? 'Last backup failed: ' + s.backup_problem
    : s.backup_folder ? 'Last backup to the chosen folder: ' + (when(s.backup_outside_at) || 'none yet') + '.'
    : 'No backup folder is chosen. Copies are only on this computer' + (s.backup_local_at ? ' (last: ' + when(s.backup_local_at) + ')' : '') + '.';
  fill($('set-log'), s.activity.map(a => el('tr', {}, td(when(a.timestamp)), td(a.officer), td(DID[a.action] || a.action), td(a.ref || '—'),
    td(a.new_value === '{}' ? '' : a.new_value.replace(/[{}"]/g, '')))));
}
const pinNote = (name, pin) => 'First PIN for ' + name + ': ' + pin + '. Give it in person. They choose their own when they sign in. It is not shown again.';

onSubmit('add-officer', async () => {
  message($('set-ok'), '');
  const out = await post('officers', {name: v('ao-name'), number: v('ao-number'), role: v('ao-role')}), name = v('ao-name');
  $('add-officer').reset(); await drawSettings();
  message($('set-ok'), pinNote(name, out.pin)); window.scrollTo(0, 0);
}, 'set-error');
onSubmit('see-code', async () => { const out = await post('code', {pin: v('sc-pin')}); $('sc-pin').value = ''; $('set-code').textContent = out.code; show($('set-code'), true); }, 'set-error');
$('bk-browse').addEventListener('click', () => browse('folder', 'bk-folder', 'set-error'));
$('bk-now').addEventListener('click', async () => {
  message($('set-error'), ''); message($('set-ok'), ''); $('bk-now').disabled = true;
  try { await post('backup', {folder: v('bk-folder')}); message($('set-ok'), 'Backed up, and the copy was checked.'); } catch (e) { message($('set-error'), e.message); }
  $('bk-now').disabled = false; window.scrollTo(0, 0);
  await drawSettings(); await whereAmI();
});
$('nb-settings').addEventListener('click', () => {
  message($('set-error'), ''); message($('set-ok'), ''); $('set-code').textContent = ''; show($('set-code'), false);
  view('settings'); drawSettings();
});

// Typing or clicking keeps the officer signed in. A page left alone does not.
for (const kind of ['keydown', 'pointerdown']) document.addEventListener(kind, () => {
  if (!$('app').classList.contains('hidden') && Date.now() - lastTouch > 60000) { lastTouch = Date.now(); post('alive').catch(() => {}); }
});
setInterval(() => { if (!$('app').classList.contains('hidden')) api(P + 'alive?poll=1', 'POST', {}).catch(() => {}); }, 30000);
whereAmI();
