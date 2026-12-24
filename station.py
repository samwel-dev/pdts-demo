"""
PDTS station version: an offline program for one Windows computer at a police station.

    python station.py               opens PDTS in its own window
    python station.py --self-test   checks this computer with invented data, then exits

Cases are kept in an encrypted file (vault.py). Everyone signs in with their own
service number and PIN. PDTS listens only to this computer, never to a network.

PDTS records and flags. It never decides, and an OB entry is always required.
"""
import ctypes
import datetime
import hashlib
import hmac
import logging
import logging.handlers
import os
import re
import secrets
import shutil
import sys
import tempfile
import threading
import time

import sqlcipher3
from flask import Response, g, jsonify, request, session

import core
import vault
from core import Invalid, app, body, text
from vault import VaultError

IDLE_MINUTES = 10                # signed out after this long without use
WRONG_PINS = 5                   # then the account waits
WAIT_MINUTES = 15
BACKUP_EVERY = 3600              # seconds; skipped when nothing has changed
ROLES = {'officer': 'Officer', 'commander': 'Station commander'}

SCHEMA = core.SCHEMA + '''
CREATE TRIGGER logs_no_delete BEFORE DELETE ON logs
    BEGIN SELECT RAISE(ABORT, 'Cases cannot be deleted'); END;
CREATE TABLE users (
    id INTEGER PRIMARY KEY, number TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('officer', 'commander')), salt BLOB NOT NULL, pin BLOB NOT NULL,
    active INTEGER NOT NULL DEFAULT 1, must_change INTEGER NOT NULL,
    wrong INTEGER NOT NULL DEFAULT 0, wait_until TEXT NOT NULL DEFAULT '');
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
'''
# May be asked for before anyone has signed in.
OPEN = {'index', 'static', 'guide', 'state', 'set_up', 'restore', 'unlock', 'sign_in', 'reset_commander', 'browse'}

app.config['SESSION_COOKIE_SAMESITE'] = 'Strict'


# ------------------------------------------------------------------------ PINs
def pin_hash(pin, salt):
    return hashlib.scrypt(pin.encode(), salt=salt, n=2 ** 14, r=8, p=1)


def new_pin(d, key='pin', number=''):
    pin = d.get(key)
    if not isinstance(pin, str) or not re.fullmatch(r'[0-9]{6,12}', pin):
        raise Invalid('A PIN has 6 to 12 digits.')
    steps = {int(b) - int(a) for a, b in zip(pin, pin[1:])}
    if steps in ({0}, {1}, {-1}) or pin == number:
        raise Invalid('Choose a PIN that is harder to guess, not 111111, 123456 or your service number.')
    return pin


def temporary_pin():
    while True:
        try:
            return new_pin({'pin': '%06d' % secrets.randbelow(10 ** 6)})
        except Invalid:
            pass


def set_pin(conn, user_id, pin, must_change):
    salt = secrets.token_bytes(16)
    conn.execute("UPDATE users SET salt = ?, pin = ?, must_change = ?, wrong = 0, wait_until = '' WHERE id = ?",
                 (salt, pin_hash(pin, salt), int(must_change), user_id))


def service_number(d):
    v = re.sub(r'\s', '', text(d, 'number', 'Service number', 30)).upper()
    if not v:
        raise Invalid('Enter the service number.')
    return v


def add_user(conn, d, role, pin, must_change):
    name, number = text(d, 'name', 'Name', 60), service_number(d)
    if not name:
        raise Invalid('Enter the rank and name.')
    if conn.execute('SELECT 1 FROM users WHERE number = ?', (number,)).fetchone():
        raise Invalid('Someone with this service number is already on the list.')
    user_id = conn.execute("INSERT INTO users (number, name, role, salt, pin, must_change) VALUES (?, ?, ?, '', '', 1)",
                           (number, name, role)).lastrowid
    set_pin(conn, user_id, pin, must_change)
    return user_id


def label(user):
    return '%s / %s' % (user['name'], user['number'])


# ----------------------------------------------------------------------- store
class StationStore:
    demo, limit = False, None

    def __init__(self, folder):
        self.vault = vault.Vault(folder, core.SCHEMA_VERSION)
        self.sessions = {}                    # token -> [user id, last used]. Kept in memory only.
        self.station = None
        self.window = None
        self.page_seen = threading.Event()
        if self.vault.state() == 'ready':
            self.opened()

    # ---- used by core.py
    def stations(self):
        return [self.station] if self.station else []

    def connect(self):
        return core.transaction(self.vault.connect())

    def officer(self, data):
        return label(g.user)                  # whoever signed in, never what the page says

    def commander_only(self):
        if g.user['role'] != 'commander':
            raise core.Refused('Only the station commander can do this.')

    def config(self):
        return {'demo': False, 'commander': g.user['role'] == 'commander', 'user': label(g.user)}

    def guard(self):
        if 'Trident/' in request.headers.get('User-Agent', ''):
            return Response('PDTS needs the Microsoft Edge WebView2 Runtime. Ask your IT officer to install it on this '
                            'computer, then open PDTS again. Keep using the Occurrence Book as usual.', mimetype='text/plain')
        g.user = self.current_user()
        if request.endpoint in OPEN:
            return None
        if not g.user:
            return core.fail('You have been signed out. Sign in to continue.', 401, signed_out=True)
        if g.user['must_change'] and request.endpoint != 'change_pin':
            return core.fail('Choose your own PIN first.', 401, signed_out=True)

    # ---- people
    def current_user(self):
        token = session.get('station')
        found = self.sessions.get(token)
        if not found or self.vault.state() != 'ready':
            return None
        if time.monotonic() - found[1] > IDLE_MINUTES * 60:
            self.sessions.pop(token, None)
            return None
        if 'poll' not in request.args:        # the page refreshing itself is not someone using it
            found[1] = time.monotonic()
        with self.connect() as conn:
            user = conn.execute('SELECT * FROM users WHERE id = ? AND active = 1', (found[0],)).fetchone()
        return dict(user) if user else None

    def start_session(self, user_id):
        self.sessions.pop(session.get('station'), None)
        session['station'] = token = secrets.token_hex(32)
        self.sessions[token] = [user_id, time.monotonic()]

    def end_sessions(self, user_id):
        for token in [t for t, s in list(self.sessions.items()) if s[0] == user_id]:
            self.sessions.pop(token, None)

    # ---- settings
    def get(self, conn, key):
        row = conn.execute('SELECT value FROM settings WHERE key = ?', (key,)).fetchone()
        return row[0] if row else ''

    def put(self, conn, key, value):
        conn.execute('INSERT INTO settings VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value', (key, value))

    def opened(self):
        """After the database is first available: load the station, and log a change of rules."""
        with self.connect() as conn:
            self.station = tuple(conn.execute('SELECT * FROM stations').fetchone())
            before = self.get(conn, 'rules')
            if before != core.RULES.version:
                core.audit(conn, core.now(), '', 'PDTS', 'RULES_CHANGED', {'rules': before}, {'rules': core.RULES.version})
                self.put(conn, 'rules', core.RULES.version)

    # ---- backups
    def back_up(self, only_if_changed=False):
        """One copy on this computer, and one in the folder the commander chose. Returns a problem, or ''."""
        if self.vault.state() != 'ready':
            return ''
        with self.connect() as conn:
            folder, done = self.get(conn, 'backup_folder'), self.get(conn, 'backup_upto')
            newest = str(conn.execute('SELECT MAX(id) FROM audit').fetchone()[0])
            if only_if_changed and done == newest and not self.get(conn, 'backup_problem'):
                return ''
        when, problem = core.now(), ''
        os.makedirs(self.vault.local_backups, exist_ok=True)
        for target in [self.vault.local_backups] + ([folder] if folder else []):
            try:
                self.vault.backup(target, self.station[1], when)
            except (VaultError, OSError) as e:
                problem = str(e)
        with self.connect() as conn:
            self.put(conn, 'backup_problem', problem)
            if not problem:
                core.audit(conn, when, '', 'PDTS', 'BACKED_UP', {}, {'outside_folder': bool(folder)})
                self.put(conn, 'backup_upto', str(conn.execute('SELECT MAX(id) FROM audit').fetchone()[0]))
                self.put(conn, 'backup_outside_at' if folder else 'backup_local_at', when.isoformat(timespec='seconds'))
        return problem

    def warnings(self, conn):
        out, folder = [], self.get(conn, 'backup_folder')
        last = conn.execute('SELECT MAX(timestamp) FROM audit').fetchone()[0]
        if last and datetime.datetime.fromisoformat(last) > core.now() + datetime.timedelta(minutes=5):
            out.append("This computer's clock looks wrong. Correct the date and time in Windows, then reopen PDTS.")
        if not folder:
            out.append('Backups are only on this computer. The station commander should choose a USB drive in Settings.')
        elif self.get(conn, 'backup_problem'):
            out.append('The last backup failed: ' + self.get(conn, 'backup_problem'))
        elif self.vault.same_disk(folder):
            out.append('The backup folder is on this computer\'s own disk. Choose a USB drive in Settings.')
        return out


def store():
    return core.STORE


def log(conn, action, new=None, officer=None):
    core.audit(conn, core.now(), '', officer or label(g.user), action, {}, new or {})


@app.errorhandler(VaultError)
def vault_error(e):
    return core.fail(str(e), 400)


app.register_error_handler(sqlcipher3.Error, core.db_error)


# -------------------------------------------------------- set-up and signing in
@app.route('/api/station/state')
def state():
    """Which screen to show."""
    s = store()
    if s.vault.state() != 'ready':
        return jsonify({'state': s.vault.state()})
    out = {'state': 'sign_in', 'station': s.station[2]}
    if g.user:
        with s.connect() as conn:
            out.update(warnings=s.warnings(conn), user=label(g.user), user_id=g.user['id'],
                       commander=g.user['role'] == 'commander')
            show_code = g.user['role'] == 'commander' and not s.get(conn, 'code_written_down')
        out['state'] = 'change_pin' if g.user['must_change'] else 'show_code' if show_code else 'ready'
        if out['state'] == 'show_code':
            out['code'] = grouped(s.vault.code)
    s.page_seen.set()
    return jsonify(out)


def grouped(code):
    return '-'.join(code[i:i + 4] for i in range(0, len(code), 4))


@app.route('/api/station/set-up', methods=['POST'])
def set_up():
    s, d = store(), body()
    if s.vault.state() != 'setup':
        raise Invalid('PDTS is already set up on this computer.')
    if d.get('permission') is not True:
        raise Invalid('Confirm that the station has permission to record real cases.')
    name, code = text(d, 'station', 'Station name', 80), text(d, 'code', 'Short code', 5).upper()
    sub_county, county = text(d, 'sub_county', 'Sub-county', 60), text(d, 'county', 'County', 60)
    if not (name and sub_county and county):
        raise Invalid('Enter the station name, sub-county and county.')
    if not re.fullmatch('[A-Z]{2,5}', code):
        raise Invalid('The short code has 2 to 5 letters, such as BGM.')
    pin = new_pin(d, number=service_number(d))
    made = []

    def fill(conn):
        conn.execute('INSERT INTO stations VALUES (?,?,?,?,?,?)', (code, code, name, sub_county, county, ''))
        made.append(add_user(conn, d, 'commander', pin, False))
        s.put(conn, 'rules', core.RULES.version)
        core.audit(conn, core.now(), '', '%s / %s' % (d['name'].strip(), service_number(d)), 'SET_UP', {},
                   {'station': name, 'permission_confirmed': True, 'rules': core.RULES.version})

    s.vault.create(SCHEMA, fill)
    s.opened()
    s.start_session(made[0])
    return jsonify({'status': 'success'})


@app.route('/api/station/restore', methods=['POST'])
def restore():
    s, d = store(), body()
    s.vault.restore(text(d, 'path', 'Backup file', 500), d.get('code'))
    s.opened()
    with s.connect() as conn:
        log(conn, 'RESTORED', officer='PDTS')
    return jsonify({'status': 'success'})


@app.route('/api/station/unlock', methods=['POST'])
def unlock():
    """The database is here but Windows cannot open its key, for example after Windows was reinstalled."""
    s = store()
    if s.vault.state() != 'locked':
        raise Invalid('PDTS is not locked.')
    s.vault.unlock(body().get('code'))
    s.opened()
    with s.connect() as conn:
        log(conn, 'UNLOCKED_WITH_CODE', officer='PDTS')
    return jsonify({'status': 'success'})


def pin_problem(conn, user, pin):
    """'' if the PIN is right. Counts wrong ones."""
    now = core.now()
    if user and user['wait_until'] > now.isoformat():
        return 'Too many wrong PINs. Wait %d minutes, or ask the station commander for a new PIN.' % WAIT_MINUTES
    salt, wanted = (user['salt'], user['pin']) if user else (b'0' * 16, b'0' * 64)      # same work either way
    right = isinstance(pin, str) and hmac.compare_digest(pin_hash(pin[:12], salt), wanted)
    if user and right:
        conn.execute("UPDATE users SET wrong = 0, wait_until = '' WHERE id = ?", (user['id'],))
        return ''
    if user:
        wrong = user['wrong'] + 1
        until = (now + datetime.timedelta(minutes=WAIT_MINUTES)).isoformat() if wrong >= WRONG_PINS else ''
        conn.execute('UPDATE users SET wrong = ?, wait_until = ? WHERE id = ?', (0 if until else wrong, until, user['id']))
        log(conn, 'WRONG_PIN', {'must_wait': bool(until)}, label(user))
    return 'The service number or PIN is wrong.'


@app.route('/api/station/sign-in', methods=['POST'])
def sign_in():
    s, d = store(), body()
    number = service_number(d)
    with s.connect() as conn:
        user = conn.execute('SELECT * FROM users WHERE number = ? AND active = 1', (number,)).fetchone()
        problem = pin_problem(conn, user, d.get('pin'))
        if not problem:
            log(conn, 'SIGNED_IN', officer=label(user))
    if problem:
        raise Invalid(problem)
    s.start_session(user['id'])
    return jsonify({'status': 'success'})


@app.route('/api/station/sign-out', methods=['POST'])
def sign_out():
    s = store()
    with s.connect() as conn:
        log(conn, 'SIGNED_OUT')
    s.sessions.pop(session.pop('station', None), None)
    return jsonify({'status': 'success'})


@app.route('/api/station/alive', methods=['POST'])
def alive():
    return jsonify({'status': 'success'})           # guard() has already noted the time


@app.route('/api/station/pin', methods=['POST'])
def change_pin():
    s, d = store(), body()
    pin = new_pin(d, 'new_pin', g.user['number'])
    if pin == d.get('pin'):
        raise Invalid('Choose a PIN that is different from the old one.')
    with s.connect() as conn:
        problem = pin_problem(conn, g.user, d.get('pin'))
        if not problem:
            set_pin(conn, g.user['id'], pin, False)
            log(conn, 'PIN_CHANGED')
    if problem:
        raise Invalid('The current PIN is wrong.' if 'wrong.' in problem else problem)
    return jsonify({'status': 'success'})


@app.route('/api/station/reset-commander', methods=['POST'])
def reset_commander():
    """A commander who forgot the PIN proves who they are with the recovery code."""
    s, d = store(), body()
    number, given = service_number(d), vault.clean_code(d.get('code'))
    pin = new_pin(d, number=number)
    with s.connect() as conn:
        user = conn.execute("SELECT * FROM users WHERE number = ? AND active = 1 AND role = 'commander'", (number,)).fetchone()
        right = bool(user) and hmac.compare_digest(given.encode(), s.vault.code.encode())
        if right:
            set_pin(conn, user['id'], pin, False)
        log(conn, 'COMMANDER_PIN_RESET' if right else 'COMMANDER_PIN_RESET_REFUSED', officer=label(user) if user else 'Unknown')
    if not right:
        raise Invalid('The service number or recovery code is wrong.')
    s.end_sessions(user['id'])
    return jsonify({'status': 'success'})


# ------------------------------------------------------ settings, commander only
@app.route('/api/station/settings')
def settings():
    s = store()
    s.commander_only()
    with s.connect() as conn:
        users = conn.execute('SELECT id, number, name, role, active, must_change, wait_until FROM users ORDER BY active DESC, name')
        users = [{**dict(u), 'role_label': ROLES[u['role']], 'waiting': u['wait_until'] > core.now().isoformat()} for u in users]
        activity = [dict(a) for a in conn.execute('SELECT timestamp, ref, officer, action, new_value FROM audit ORDER BY id DESC LIMIT 200')]
        out = {k: s.get(conn, k) for k in ('backup_folder', 'backup_outside_at', 'backup_local_at', 'backup_problem')}
    return jsonify({'users': users, 'activity': activity, 'data_folder': s.vault.folder, **out})


@app.route('/api/station/officers', methods=['POST'])
def add_officer():
    s, d = store(), body()
    s.commander_only()
    if d.get('role') not in ('officer', 'commander'):
        raise Invalid('Choose a role.')
    pin = temporary_pin()
    with s.connect() as conn:
        add_user(conn, d, d['role'], pin, True)
        log(conn, 'OFFICER_ADDED', {'number': service_number(d), 'role': d['role']})
    return jsonify({'status': 'success', 'pin': pin})


@app.route('/api/station/officers/<int:user_id>', methods=['PUT'])
def change_officer(user_id):
    s, action, pin = store(), body().get('action'), ''
    s.commander_only()
    with s.connect() as conn:
        user = conn.execute('SELECT * FROM users WHERE id = ?', (user_id,)).fetchone()
        if not user or action not in ('new_pin', 'remove', 'return'):
            raise Invalid('Unknown action.')
        if user_id == g.user['id']:
            raise Invalid('You cannot do this to your own account.')
        if action == 'new_pin':
            pin = temporary_pin()
            set_pin(conn, user_id, pin, True)
        else:
            conn.execute('UPDATE users SET active = ? WHERE id = ?', (int(action == 'return'), user_id))
        log(conn, {'new_pin': 'NEW_PIN_GIVEN', 'remove': 'OFFICER_REMOVED', 'return': 'OFFICER_RETURNED'}[action], {'number': user['number']})
    s.end_sessions(user_id)
    return jsonify({'status': 'success', 'pin': pin})


@app.route('/api/station/code', methods=['POST'])
def recovery_code():
    """Confirms the code was written down, or shows it again after checking the PIN."""
    s, d = store(), body()
    s.commander_only()
    if 'last' in d:
        last = re.sub(r'[^0-9A-Z]', '', str(d['last']).upper()).replace('O', '0').replace('I', '1').replace('L', '1')
        if last != s.vault.code[-4:]:
            raise Invalid('Those are not the last four characters of the code. Check what you wrote down.')
        with s.connect() as conn:
            s.put(conn, 'code_written_down', 'yes')
            log(conn, 'RECOVERY_CODE_WRITTEN_DOWN')
        return jsonify({'status': 'success'})
    with s.connect() as conn:
        problem = pin_problem(conn, g.user, d.get('pin'))
        if not problem:
            log(conn, 'RECOVERY_CODE_SHOWN')
    if problem:
        raise Invalid('The PIN is wrong.' if 'wrong.' in problem else problem)
    return jsonify({'status': 'success', 'code': grouped(s.vault.code)})


@app.route('/api/station/backup', methods=['POST'])
def backup():
    s, d = store(), body()
    s.commander_only()
    if 'folder' in d:
        folder = text(d, 'folder', 'Backup folder', 500)
        if not os.path.isabs(folder) or not os.path.isdir(folder):
            raise Invalid('The backup folder was not found. Is the drive plugged in?')
        with s.connect() as conn:
            s.put(conn, 'backup_folder', folder)
            log(conn, 'BACKUP_FOLDER_CHOSEN')
    problem = s.back_up()
    if problem:
        raise Invalid(problem)
    return jsonify({'status': 'success'})


@app.route('/api/station/browse', methods=['POST'])
def browse():
    """Windows' own window for choosing a folder or a backup file."""
    s, kind = store(), body().get('kind')
    if s.vault.state() == 'ready' and not (g.user and g.user['role'] == 'commander' and not g.user['must_change']):
        raise core.Refused('Only the station commander can do this.')
    if not s.window:
        raise Invalid('Type the full path instead.')
    import webview
    if kind == 'folder':
        found = s.window.create_file_dialog(webview.FileDialog.FOLDER)
    else:
        found = s.window.create_file_dialog(webview.FileDialog.OPEN, file_types=('PDTS backup (*.pdtsbackup)',))
    return jsonify({'path': (found if isinstance(found, str) else found[0]) if found else ''})


# ------------------------------------------------------------------ the program
def tell(message):
    if sys.platform == 'win32':
        ctypes.windll.user32.MessageBoxW(None, message, 'PDTS', 0x10)
    elif sys.stderr:
        print(message, file=sys.stderr)


def serve():
    """Listens to this computer only, on any free port. Returns (server, address)."""
    import waitress
    server = waitress.create_server(app, host='127.0.0.1', port=0, threads=6)
    threading.Thread(target=server.run, daemon=True).start()
    return server, 'http://127.0.0.1:%s/' % server.effective_port


def open_window(s, when_open=None):
    """Blocks until the window is closed."""
    import webview
    webview.settings['ALLOW_DOWNLOADS'] = True                   # exports: Windows asks where to save
    webview.settings['ALLOW_FILE_URLS'] = False
    webview.settings['OPEN_EXTERNAL_LINKS_IN_BROWSER'] = False
    server, url = serve()
    s.window = webview.create_window('PDTS', url, width=1280, height=860, min_size=(900, 600),
                                     confirm_close=when_open is None, text_select=True, zoomable=True)
    try:
        webview.start(when_open, gui='edgechromium' if sys.platform == 'win32' else None, private_mode=True,
                      localization={'global.quitConfirmation': 'Close PDTS? Anything not saved will be lost.'})
    finally:
        s.window = None
        server.close()


def backups_forever(s):
    while True:
        time.sleep(BACKUP_EVERY)
        try:
            s.back_up(only_if_changed=True)
        except Exception as e:                    # keep trying; the page shows the last problem
            app.logger.error('Backup failed: %s', e)


def main():
    folder = vault.data_folder()
    try:
        s = core.STORE = StationStore(folder)
        handler = logging.handlers.RotatingFileHandler(os.path.join(folder, 'pdts.log'), maxBytes=500000, backupCount=2)
        handler.setLevel(logging.ERROR)
        app.logger.addHandler(handler)
        s.back_up(only_if_changed=True)
        threading.Thread(target=backups_forever, args=(s,), daemon=True).start()
        open_window(s)
        s.back_up(only_if_changed=True)
    except Exception as e:
        app.logger.exception('PDTS stopped')
        tell('PDTS could not run. Keep using the Occurrence Book as usual, and tell your IT officer:\n\n%s' % e)
        return 1
    return 0


def self_test(with_window=True):
    """Uses invented data in a temporary folder. Never touches the station's own data."""
    done = []

    def check(name, ok):
        if not ok:
            raise AssertionError(name)
        done.append('OK  ' + name)

    root, before = tempfile.mkdtemp(prefix='pdts_test_'), core.STORE
    try:
        s = core.STORE = StationStore(os.path.join(root, 'one'))
        c = app.test_client()
        post = lambda url, **d: c.post(url, json=d)
        made = post('/api/station/set-up', station='Test Station', code='TST', sub_county='Test', county='Test',
                    name='Test Commander', number='T1', pin='274916', permission=True)
        check('set-up, with the key locked to this Windows account', made.status_code == 200)
        check('rules file accepted: ' + core.RULES.version, not core.RULES.error)
        case = post('/api/records', station_id='TST', offences=['theft'], age=30, value=600, safeguards={}, adr={},
                    description='inventedword')
        check('case recorded and OB entry shown as pending', case.status_code == 200 and case.json['record']['ob_status'] == 'Pending')
        os.makedirs(os.path.join(root, 'usb'))
        check('backup written and read back', post('/api/station/backup', folder=os.path.join(root, 'usb')).status_code == 200)
        stored = b''
        for place, _, files in os.walk(root):
            for f in files:
                with open(os.path.join(place, f), 'rb') as h:
                    stored += h.read()
        check('nothing readable in the stored files', b'inventedword' not in stored and b'Test Station' not in stored)
        copy = os.path.join(root, 'usb', os.listdir(os.path.join(root, 'usb'))[0])
        s2 = core.STORE = StationStore(os.path.join(root, 'two'))
        restored = app.test_client().post('/api/station/restore', json={'path': copy, 'code': s.vault.code})
        check('restore accepted', restored.status_code == 200)
        with s2.connect() as conn:
            check('backup restored on a clean computer', conn.execute('SELECT description FROM logs').fetchone()[0] == 'inventedword')
        check('PDTS opens again without the code', StationStore(os.path.join(root, 'two')).vault.state() == 'ready')
        if with_window:
            s2.page_seen.clear()

            def close():
                s2.page_seen.wait(60)
                time.sleep(1)
                s2.window.destroy()
            open_window(s2, close)
            check('window opened and showed the sign-in page', s2.page_seen.is_set())
        return True, done
    except Exception as e:
        return False, done + ['FAILED: %s: %s' % (type(e).__name__, e)]
    finally:
        core.STORE = before
        shutil.rmtree(root, ignore_errors=True)


def run(args):
    if '--self-test' in args:
        ok, lines = self_test('--no-window' not in args)
        report = '\n'.join(lines + ['PDTS SELF-TEST ' + ('PASSED' if ok else 'FAILED')])
        if '--report' in args:
            with open(args[args.index('--report') + 1], 'w', encoding='utf-8') as f:
                f.write(report + '\n')
        elif sys.stdout:
            print(report)
        else:
            tell(report)
        return 0 if ok else 1
    return main()


if __name__ == '__main__':
    sys.exit(run(sys.argv[1:]))
