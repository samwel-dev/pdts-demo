"""
PDTS public demo server.

Every visitor gets a private, temporary database seeded with INVENTED cases.
It is DELETED after a few hours, so this demo must not hold real cases.
Run locally:  python app.py

PDTS records and flags. It never decides, and an OB entry is always required.
"""
import datetime
import json
import os
import re
import secrets
import sqlite3
import sys
import tempfile
import threading
import time
import uuid
from collections import Counter
from contextlib import contextmanager

from flask import Flask, Response, abort, jsonify, render_template, request, session

import privacy
import rules

# In a PyInstaller build, bundled files are unpacked to sys._MEIPASS.
HERE = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))

app = Flask(__name__, root_path=HERE)
app.secret_key = os.environ.get('PDTS_SECRET') or os.urandom(24)
HOSTED = bool(os.environ.get('PDTS_HTTPS'))
app.config.update(
    MAX_CONTENT_LENGTH=64 * 1024,          # reject large requests
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=HOSTED,
)
# Host names this server answers to. Hosted copies should set PDTS_HOSTS.
HOSTS = {h.strip().lower() for h in os.environ.get('PDTS_HOSTS', '').split(',') if h.strip()}
if not HOSTS and not HOSTED:
    HOSTS = {'127.0.0.1', 'localhost'}

APP_VERSION = '1.3.0-demo'
SCHEMA_VERSION = '4'
MAX_RECORDS = 100           # per visitor session, including the sample cases
SESSION_TTL = 3 * 3600      # temp databases older than this are deleted
PURGE_EVERY = 600
MAX_FIELD_LEN = 2000
MAX_VALUE = 10 ** 12
KENYA = datetime.timezone(datetime.timedelta(hours=3))     # no daylight saving
SID_RE = re.compile(r'^[0-9a-f]{32}$')
GENDERS = ['Male', 'Female', 'Other or not stated']
AGE_BANDS = [(12, 'Under 12'), (18, '12-17'), (25, '18-24'), (65, '25-64'), (999, '65 or over')]
STATUSES = ['Open', 'Closed', 'Escalated']
DIVERTIBLE = ('ADR', 'CIVIL')
CAN_ESCALATE = ('ADR', 'CIVIL', 'TRAFFIC', 'CHILDREN', 'REVIEW')     # not already formal
PROGRESS = ('custody', 'held_reason', 'family', 'referral')

RULES = rules.load()
if RULES.error:
    print('PDTS: rules file refused, all cases will be marked for review:', RULES.error, file=sys.stderr)


def demo_dir():
    """A folder only this user can read. A folder made by someone else is not used."""
    path = os.path.join(tempfile.gettempdir(), 'pdts_demo_sessions')
    os.makedirs(path, mode=0o700, exist_ok=True)
    if hasattr(os, 'getuid'):
        if os.lstat(path).st_uid != os.getuid() or os.path.islink(path):
            return tempfile.mkdtemp(prefix='pdts_demo_')
        os.chmod(path, 0o700)
    return path


DEMO_DIR = demo_dir()

STATIONS = [
    ('BGM001', 'BGM', 'Bungoma Main Police Station', 'Bungoma Central', 'Bungoma', 'Western'),
    ('NRB001', 'NRB', 'Nairobi Central Police Station', 'Nairobi Central', 'Nairobi', 'Nairobi'),
    ('MSA001', 'MSA', 'Mombasa Central Police Station', 'Mvita', 'Mombasa', 'Coast'),
    ('KSM001', 'KSM', 'Kisumu Central Police Station', 'Kisumu Central', 'Kisumu', 'Nyanza'),
    ('NKU001', 'NKU', 'Nakuru Central Police Station', 'Nakuru East', 'Nakuru', 'Rift Valley'),
    ('ELD001', 'ELD', 'Eldoret Police Station', 'Eldoret Central', 'Uasin Gishu', 'Rift Valley'),
    ('THK001', 'THK', 'Thika Police Station', 'Thika Town', 'Kiambu', 'Central'),
    ('NYR001', 'NYR', 'Nyeri Central Police Station', 'Nyeri Central', 'Nyeri', 'Central'),
    ('KSI001', 'KSI', 'Kisii Central Police Station', 'Kisii Central', 'Kisii', 'Nyanza'),
    ('MKS001', 'MKS', 'Machakos Police Station', 'Machakos Town', 'Machakos', 'Eastern'),
]

SCHEMA = '''
CREATE TABLE stations (
    station_id TEXT PRIMARY KEY, station_code TEXT UNIQUE, station_name TEXT,
    sub_county TEXT, county TEXT, region TEXT);
CREATE TABLE logs (
    ref TEXT PRIMARY KEY, station_id TEXT NOT NULL REFERENCES stations, year INTEGER NOT NULL,
    seq INTEGER NOT NULL, created_at TEXT NOT NULL, date TEXT NOT NULL,
    offences TEXT NOT NULL, other_specify TEXT NOT NULL, value INTEGER,
    age INTEGER NOT NULL, age_band TEXT NOT NULL, gender TEXT NOT NULL,
    vulnerabilities TEXT NOT NULL, answers TEXT NOT NULL, adr TEXT NOT NULL,
    third_party INTEGER NOT NULL, description TEXT NOT NULL, officer TEXT NOT NULL,
    safeguards TEXT NOT NULL, flag TEXT NOT NULL, rule TEXT NOT NULL, reasons TEXT NOT NULL,
    rules_version TEXT NOT NULL,
    ob_status TEXT NOT NULL CHECK (ob_status IN ('Pending', 'Made')), ob_made_at TEXT NOT NULL,
    ob_number INTEGER, ob_date TEXT NOT NULL,
    follow_up_date TEXT NOT NULL,
    custody TEXT NOT NULL, custody_date TEXT NOT NULL, held_reason TEXT NOT NULL, family TEXT NOT NULL,
    referral TEXT NOT NULL, referral_date TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('Open', 'Closed', 'Escalated')),
    closed_date TEXT NOT NULL, notes TEXT NOT NULL,
    UNIQUE (station_id, year, seq));
CREATE TABLE audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT NOT NULL, ref TEXT NOT NULL,
    officer TEXT NOT NULL, action TEXT NOT NULL, old_value TEXT NOT NULL, new_value TEXT NOT NULL);
CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit
    BEGIN SELECT RAISE(ABORT, 'The audit log cannot be changed'); END;
CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit
    BEGIN SELECT RAISE(ABORT, 'The audit log cannot be changed'); END;
'''
JSON_COLS = ('offences', 'vulnerabilities', 'answers', 'adr', 'safeguards', 'reasons')


class Invalid(Exception):
    """A problem the officer can fix. `extra` is passed to the page."""
    def __init__(self, message, **extra):
        super().__init__(message)
        self.extra = extra


# --------------------------------------------------------------------- storage
def now():
    return datetime.datetime.now(KENYA)


@contextmanager
def connect(path):
    """One transaction, and always closed (Windows cannot delete open files)."""
    conn = sqlite3.connect(path, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute('BEGIN IMMEDIATE')
        yield conn
        conn.execute('COMMIT')
    except BaseException:
        if conn.in_transaction:
            conn.execute('ROLLBACK')
        raise
    finally:
        conn.close()


def create_db(path):
    """Built under another name, then moved, so nobody sees a half-made database."""
    part = path + '.' + secrets.token_hex(4) + '.new'
    conn = sqlite3.connect(part)
    conn.executescript(SCHEMA)
    conn.executemany('INSERT INTO stations VALUES (?,?,?,?,?,?)', STATIONS)
    conn.commit()
    conn.close()
    with open(os.path.join(HERE, 'seed_demo.json'), encoding='utf-8') as f:
        seed = json.load(f)
    if not RULES.error:                      # the sample cases use its offence names
        with connect(part) as conn:
            last_month = now().replace(day=1) - datetime.timedelta(days=1)
            for s in seed:
                when = last_month.replace(day=s['last_month_day']) if 'last_month_day' in s \
                    else now() - datetime.timedelta(days=s['days_ago'])
                ref = insert_case(conn, check_case(s), when)
                if s.get('update'):
                    change_case(conn, ref, {'action': 'update', 'officer': s['officer'], **s['update']},
                                when + datetime.timedelta(days=s['update']['after_days']))
    os.replace(part, path)


def purge_old():
    for name in os.listdir(DEMO_DIR):
        p = os.path.join(DEMO_DIR, name)
        try:
            if time.time() - os.path.getmtime(p) > SESSION_TTL:
                os.remove(p)
        except OSError:
            pass


def purge_forever():
    while True:
        purge_old()
        time.sleep(PURGE_EVERY)


threading.Thread(target=purge_forever, daemon=True).start()


def db_file():
    sid = session.get('sid')
    if not sid or not SID_RE.match(sid):
        sid = uuid.uuid4().hex
        session['sid'] = sid
    path = os.path.join(DEMO_DIR, 'v%s_%s.db' % (SCHEMA_VERSION, sid))
    if not os.path.exists(path):
        create_db(path)
    else:
        os.utime(path, None)
    return path


# ------------------------------------------------------------------ validation
def text(data, key, label, limit=MAX_FIELD_LEN):
    v = data.get(key, '')
    if not isinstance(v, str):
        raise Invalid(label + ' must be text.')
    v = v.strip()
    if len(v) > limit:
        raise Invalid('%s is too long (limit %d characters).' % (label, limit))
    return v


def private_text(data, key, label):
    """Free text that must not identify anyone."""
    v = text(data, key, label)
    if privacy.has_identifier(v):
        raise Invalid('%s: remove phone numbers, ID numbers, vehicle registrations and email '
                      'addresses. Write large amounts with commas, such as 1,000,000.' % label)
    name = privacy.possible_name(v)
    if name and data.get('names_checked') is not True:
        raise Invalid('%s: "%s" looks like a name. Names must not be stored.' % (label, name), confirm_names=True)
    return v


def officer_name(data):
    v = text(data, 'officer', 'Officer name or badge number', 100)
    if not v:
        raise Invalid('Enter the officer name or badge number.')
    return v


def whole(v, label, low, high):
    if type(v) is not int or not low <= v <= high:
        raise Invalid('%s must be a whole number from %d to %d.' % (label, low, high))
    return v


def choices(v, allowed, label):
    if not isinstance(v, list) or any(not isinstance(x, str) or x not in allowed for x in v):
        raise Invalid('Choose a valid option for: ' + label)
    return list(dict.fromkeys(v))


def answers(v, allowed, label):
    """{question: answer}; allowed is {question: answers}."""
    if not isinstance(v, dict) or any(k not in allowed or not isinstance(a, str) or a not in allowed[k]
                                      for k, a in v.items()):
        raise Invalid('Choose a valid option for: ' + label)
    return v


def check_case(d):
    r = RULES.data
    if d.get('station_id') not in [s[0] for s in STATIONS]:
        raise Invalid('Choose the station.')
    case = {'station_id': d['station_id'], 'officer': officer_name(d)}
    case['offences'] = choices(d.get('offences', []), r['offence'], 'offence')
    if not 1 <= len(case['offences']) <= 5:
        raise Invalid('Choose between one and five offences.')
    case['other_specify'] = private_text(d, 'other_specify', 'Description of the offence') \
        if 'other' in case['offences'] else ''
    if 'other' in case['offences'] and not case['other_specify']:
        raise Invalid('Describe the offence.')
    case['age'] = whole(d.get('age'), 'Age', 1, 120)
    case['value'] = None if d.get('value') is None else whole(d['value'], 'Value', 0, MAX_VALUE)
    case['gender'] = d.get('gender') or GENDERS[-1]
    if case['gender'] not in GENDERS:
        raise Invalid('Choose a valid gender option.')
    case['vulnerabilities'] = choices(d.get('vulnerabilities', []), r['vulnerability'], 'vulnerability')
    # An unanswered safeguard question counts as "not known", never as "no".
    case['safeguards'] = {**dict.fromkeys(rules.ASKED, 'unknown'),
                          **answers(d.get('safeguards', {}), dict.fromkeys(rules.ASKED, rules.ANSWERS),
                                    'safeguard questions')}
    case['adr'] = answers(d.get('adr', {}), {k: c['options'] for k, c in r['adr'].items()}, 'ADR questions')
    case['third_party'] = d.get('third_party') is True
    case['ob_made'] = d.get('ob_made') is True
    case['ob_number'], case['ob_date'] = d.get('ob_number'), d.get('ob_date')
    case['description'] = private_text(d, 'description', 'Brief description')
    return case


# ----------------------------------------------------------------------- cases
def age_band(age):
    return next(label for limit, label in AGE_BANDS if age < limit)


def audit(conn, when, ref, officer, action, old, new):
    conn.execute('INSERT INTO audit (timestamp, ref, officer, action, old_value, new_value) VALUES (?,?,?,?,?,?)',
                 (when.isoformat(timespec='seconds'), ref, officer, action,
                  json.dumps(old, ensure_ascii=False), json.dumps(new, ensure_ascii=False)))


def a_date(v, label):
    try:
        return datetime.date.fromisoformat(v).isoformat()
    except (TypeError, ValueError):
        raise Invalid('Enter a valid date: ' + label)


def ob_entry(d, reported, when):
    """The entry's number and date, so a commander can find it in the Occurrence Book.

    OB numbers start again at 1 each midnight, so the date is part of the number.
    """
    number = whole(d.get('ob_number'), 'OB number', 1, 9999)
    date = a_date(d.get('ob_date') or when.date().isoformat(), 'OB entry date')
    earliest = (datetime.date.fromisoformat(reported) - datetime.timedelta(days=7)).isoformat()
    if not earliest <= date <= when.date().isoformat():
        raise Invalid('The OB entry date cannot be in the future, or more than 7 days before the report.')
    return {'ob_status': 'Made', 'ob_number': number, 'ob_date': date}


def insert_case(conn, case, when):
    result = RULES.evaluate(case)
    code = next(s[1] for s in STATIONS if s[0] == case['station_id'])
    seq = conn.execute('SELECT COALESCE(MAX(seq), 0) + 1 FROM logs WHERE station_id = ? AND year = ?',
                       (case['station_id'], when.year)).fetchone()[0]
    stamp = when.isoformat(timespec='seconds')
    row = {
        'ref': 'PDTS/%s/%d/%03d' % (code, when.year, seq), 'station_id': case['station_id'],
        'year': when.year, 'seq': seq, 'created_at': stamp, 'date': when.date().isoformat(),
        'offences': case['offences'], 'other_specify': case['other_specify'], 'value': case['value'],
        'age': case['age'], 'age_band': age_band(case['age']), 'gender': case['gender'],
        'vulnerabilities': case['vulnerabilities'], 'answers': case['safeguards'], 'adr': case['adr'],
        'third_party': int(case['third_party']), 'description': case['description'], 'officer': case['officer'],
        'safeguards': result['safeguards'], 'flag': result['flag'], 'rule': result['rule'],
        'reasons': result['reasons'], 'rules_version': result['rules_version'],
        'ob_status': 'Pending', 'ob_number': None, 'ob_date': '', 'ob_made_at': stamp if case['ob_made'] else '',
        **(ob_entry(case, when.date().isoformat(), when) if case['ob_made'] else {}),
        'follow_up_date': (when.date() + datetime.timedelta(days=result['follow_up_days'])).isoformat()
        if result['follow_up_days'] else '',
        **dict.fromkeys(PROGRESS, ''), 'custody_date': '', 'referral_date': '',
        'status': 'Open', 'closed_date': '', 'notes': '',
    }
    values = [json.dumps(v, ensure_ascii=False) if k in JSON_COLS else v for k, v in row.items()]
    conn.execute('INSERT INTO logs (%s) VALUES (%s)' % (','.join(row), ','.join('?' * len(row))), values)
    audit(conn, when, row['ref'], case['officer'], 'CREATED', {},
          {k: row[k] for k in ('flag', 'rule', 'rules_version', 'ob_status', 'ob_number', 'ob_date')})
    return row['ref']


def held_answers():
    return RULES.data['progress'].get('custody', {}).get('held', [])


def progress_changes(old, d, when):
    """What happened after the report. Blank means "not recorded yet"."""
    p, new = RULES.data['progress'], {}
    for key in PROGRESS:
        v = d.get(key, old[key])
        if v != old[key] and v != '' and (not isinstance(v, str) or v not in p.get(key, {}).get('options', {})):
            raise Invalid('Choose a valid option for: ' + p.get(key, {}).get('label', key))
        new[key] = v
    if new['custody'] not in held_answers():
        new['held_reason'] = ''
    status = d.get('status', old['status'])
    if status not in STATUSES or (status == 'Open' != old['status']) or (status == 'Closed' and old['status'] == 'Escalated'):
        raise Invalid('This case is already marked %s.' % old['status'].lower())
    notes = private_text(d, 'notes', 'Notes') if 'notes' in d else old['notes']
    if status == 'Escalated' != old['status']:
        if old['flag'] not in CAN_ESCALATE:
            raise Invalid('This case is already flagged for the formal process.')
        if len(notes) < 10:
            raise Invalid('To escalate, write a reason of at least 10 characters.')
    if status == 'Closed' and old['flag'] in DIVERTIBLE and p and new['referral'] in ('', 'waiting'):
        raise Invalid('Before closing, record the result of the ADR or referral.')
    new.update(status=status, notes=notes)

    day = a_date(d.get('date') or when.date().isoformat(), 'date this happened')
    for key, date in (('custody', 'custody_date'), ('referral', 'referral_date'), ('status', 'closed_date')):
        if new[key] != old[key]:
            if not old['date'] <= day <= when.date().isoformat():
                raise Invalid('The date must be between the report date and today.')
            new[date] = day if new[key] else ''
    return new


def change_case(conn, ref, d, when):
    """Record the OB entry (or correct its number), or record what happened next. The flag is never rewritten."""
    old = conn.execute('SELECT * FROM logs WHERE ref = ?', (ref,)).fetchone()
    if not old:
        abort(404)
    officer, action = officer_name(d), d.get('action')
    if action == 'ob_made':
        new = ob_entry(d, old['date'], when)
        new['ob_made_at'] = old['ob_made_at'] or when.isoformat(timespec='seconds')
    elif action == 'update':
        new = progress_changes(old, d, when)
    else:
        raise Invalid('Unknown action.')
    new = {k: v for k, v in new.items() if v != old[k]}
    if not new:
        raise Invalid('Nothing has been changed.')
    conn.execute('UPDATE logs SET %s WHERE ref = ?' % ', '.join(k + ' = ?' for k in new), [*new.values(), ref])
    audit(conn, when, ref, officer, action.upper(), {k: old[k] for k in new}, new)


def as_dict(row):
    d = dict(row)
    for k in JSON_COLS:
        d[k] = json.loads(d[k])
    d['offence_labels'] = [RULES.data['offence'].get(o, {}).get('label', o) for o in d['offences']]
    return d


def station_cases(conn):
    sid = request.args.get('station_id', '')
    station = conn.execute('SELECT * FROM stations WHERE station_id = ?', (sid,)).fetchone()
    if not station:
        raise Invalid('Choose the station.')
    rows = conn.execute('SELECT * FROM logs WHERE station_id = ? ORDER BY created_at DESC, seq DESC', (sid,))
    return station, [as_dict(r) for r in rows]


def one_case(ref):
    with connect(db_file()) as conn:
        row = conn.execute('SELECT * FROM logs WHERE ref = ?', (ref,)).fetchone()
        if not row:
            abort(404)
        station = conn.execute('SELECT * FROM stations WHERE station_id = ?', (row['station_id'],)).fetchone()
        return as_dict(row), dict(station)


def notes_for(case):
    """Support and legal notes shown with the flag. All wording is in rules.toml."""
    r, notes = RULES.data, []
    notes += [r['safeguard'][s]['note'] for s in case['safeguards'] if r['safeguard'].get(s, {}).get('note')]
    if case['age'] < 18 and r['children']:
        c = r['children']
        notes += [c['under_12'], c['care']] if case['age'] < 12 else [c['from_12']]
        if 12 <= case['age'] < 14:
            notes.append(c['under_14'])
        notes += [c['notify'], c['privacy']]
    vulnerable = set(case['vulnerabilities']) | ({'elderly'} if case['age'] >= 65 else set())
    notes += [v['note'] for k, v in r['vulnerability'].items() if k in vulnerable]
    if case['flag'] in ('CIVIL', 'TRAFFIC'):
        for name in dict.fromkeys(r['offence'][o].get('office') for o in case['offences']):
            if name in r['office']:
                office = r['office'][name]
                notes.append('Possible office: %(name)s. %(basis)s.' % office
                             + ('' if office['source_checked'] else ' [Legal reference to be confirmed.]'))
    return notes


def case_view(case):
    """Everything the page needs to show one saved case."""
    flag = RULES.data['flag'].get(case['flag'], {'label': case['flag'], 'text': ''})
    return {'status': 'success', 'record': case, 'flag_label': flag['label'], 'flag_text': flag['text'],
            'notes': notes_for(case), 'can_escalate': case['flag'] in CAN_ESCALATE and case['status'] == 'Open',
            'consent': has_document('consent', case), 'referral': has_document('referral', case)}


def offices_for(case):
    names = ['adr'] if case['flag'] == 'ADR' else \
        [RULES.data['offence'].get(o, {}).get('office') for o in case['offences']]
    return [RULES.data['office'][n] for n in dict.fromkeys(names) if n in RULES.data['office']]


def has_document(kind, case):
    if case['status'] == 'Escalated':
        return False
    if kind == 'consent':
        return case['flag'] == 'ADR'
    return kind == 'referral' and (
        case['flag'] == 'CHILDREN' and bool(RULES.data['children'])
        or case['flag'] in ('CIVIL', 'TRAFFIC', 'ADR') and bool(offices_for(case)))


def body():
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        raise Invalid('The request was not understood.')
    return d


# ---------------------------------------------------------------------- routes
@app.before_request
def check_host():
    if HOSTS and request.host.rsplit(':', 1)[0].lower() not in HOSTS:
        return Response('This address is not allowed. Set PDTS_HOSTS.', 400, mimetype='text/plain')


@app.after_request
def headers(resp):
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['X-Frame-Options'] = 'DENY'
    resp.headers['Referrer-Policy'] = 'no-referrer'
    resp.headers['Cache-Control'] = 'no-store'
    resp.headers['Content-Security-Policy'] = (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
    return resp


def fail(message, code, **extra):
    return jsonify({'status': 'error', 'message': message, **extra}), code


@app.errorhandler(Invalid)
def invalid(e):
    return fail(str(e), 400, **e.extra)


@app.errorhandler(404)
def not_found(e):
    return fail('Not found.', 404)


@app.errorhandler(413)
def too_large(e):
    return fail('That is too much text.', 413)


@app.errorhandler(sqlite3.Error)
def db_error(e):
    app.logger.error('Database error: %s', e)
    return fail('The record could not be saved or read. Please try again.', 500)


@app.route('/')
def index():
    return render_template('index.html')


@app.route('/api/config')
def config():
    r = RULES.data
    return jsonify({
        'app_version': APP_VERSION, 'schema_version': SCHEMA_VERSION,
        'rules_version': RULES.version, 'rules_error': RULES.error, 'ob_notice': r['notice']['ob'],
        'ob_source': r['notice']['ob_source'],
        'stations': [dict(zip(('id', 'code', 'name', 'sub_county', 'county'), s)) for s in STATIONS],
        'categories': [{'id': k, 'label': c['label'],
                        'offences': [{'id': i, 'label': o['label'], 'adr': o['track'] == 'adr',
                                      'value': bool(c.get('ask_value')) or 'cap' in o, 'words': o.get('words', '')}
                                     for i, o in r['offence'].items() if o['category'] == k]}
                       for k, c in r['category'].items()],
        'questions': [{'id': k, 'text': r['safeguard'][k]['question']} for k in rules.ASKED],
        'safeguards': {k: s['label'] for k, s in r['safeguard'].items()},
        'vulnerabilities': [{'id': k, 'label': v['label']} for k, v in r['vulnerability'].items()],
        'adr': [{'id': k, 'label': c['label'], 'skip_if_safeguard': c.get('skip_if_safeguard', False),
                 'options': [{'id': i, 'label': t} for i, t in c['options'].items()]}
                for k, c in r['adr'].items()],
        'progress': [{'id': k, 'label': c['label'], 'hint': c.get('hint', ''),
                      'options': [{'id': i, 'label': t} for i, t in c['options'].items()]}
                     for k, c in r['progress'].items()],
        'held': held_answers(),
        'flags': [{'id': k, 'label': f['label'], 'text': f['text']} for k, f in
                  sorted(r['flag'].items(), key=lambda kv: kv[1]['caution'])],
        'genders': GENDERS,
    })


@app.route('/api/records', methods=['GET'])
def get_records():
    with connect(db_file()) as conn:
        _, rows = station_cases(conn)
    return jsonify({'today': now().date().isoformat(), 'records': rows})


@app.route('/api/records', methods=['POST'])
def add_record():
    case = check_case(body())
    with connect(db_file()) as conn:
        if conn.execute('SELECT COUNT(*) FROM logs').fetchone()[0] >= MAX_RECORDS:
            raise Invalid('Demo limit reached. Use "Reset demo data" to start again.')
        ref = insert_case(conn, case, now())
        saved = as_dict(conn.execute('SELECT * FROM logs WHERE ref = ?', (ref,)).fetchone())
    return jsonify(case_view(saved))


@app.route('/api/records/<path:ref>', methods=['GET'])
def get_record(ref):
    return jsonify(case_view(one_case(ref)[0]))


@app.route('/api/records/<path:ref>', methods=['PUT'])
def update_record(ref):
    d = body()
    with connect(db_file()) as conn:
        change_case(conn, ref, d, now())
        saved = as_dict(conn.execute('SELECT * FROM logs WHERE ref = ?', (ref,)).fetchone())
    return jsonify(case_view(saved))


@app.route('/api/records', methods=['DELETE'])
def clear_records():
    """Demo only: puts THIS visitor's temporary records back to the invented cases."""
    create_db(db_file())
    return jsonify({'status': 'success'})


# --------------------------------------------------------------------- exports
def download(rows, name):
    return Response(privacy.to_csv(rows), mimetype='text/csv', headers={
        'Content-Disposition': 'attachment; filename="%s_%s.csv"' % (name, now().date().isoformat())})


@app.route('/api/export/cases')
def export_cases():
    """One line per case, with details hidden until at least 5 lines look alike."""
    r = RULES.data
    with connect(db_file()) as conn:
        station, cases = station_cases(conn)
    # Gender is hidden first, then age band, then month, and so on.
    keys = ['Review flag', 'Category', 'Month', 'Age band', 'Gender']
    rows = [{
        'Review flag': r['flag'].get(c['flag'], {}).get('label', c['flag']),
        'Category': r['category'][category_of(c)]['label'],
        'Month': c['date'][:7],
        'Age band': 'Under 18' if c['age'] < 18 else c['age_band'],
        'Gender': privacy.HIDDEN if c['age'] < 18 else c['gender'],
    } for c in cases]
    kept, left_out = privacy.protect_rows(rows, keys)
    kept.sort(key=lambda x: tuple(x.values()))         # order must not show time
    return download([['PDTS case data, invented demo cases'], ['Station', station['station_name']],
                     ['"%s" means fewer than %d cases looked alike' % (privacy.HIDDEN, privacy.SMALL)],
                     ['Cases left out for privacy', left_out], [], keys]
                    + [list(x.values()) for x in kept], 'PDTS_cases')


def category_of(case):
    """Category of the first offence. Offences since removed from the rules count as "other"."""
    return RULES.data['offence'].get(case['offences'][0], {}).get('category', 'other')


def tally(cases, options, key):
    """Counts for every option, including any value the current rules no longer list."""
    counts, labels = Counter(key(c) for c in cases), dict(options)
    return {labels.get(k, k): counts[k] for k in dict.fromkeys([*labels, *counts])}


def held_tables(cases, flags):
    """Were people held in cases that looked suitable for ADR or civil referral?

    Each table breaks down one count that is already shown exactly. If that
    count is hidden, the table is left out, because it would give it away.
    """
    p, r = RULES.data['progress'], RULES.data
    labels = [r['flag'][f]['label'] for f in DIVERTIBLE if f in r['flag']]
    if not p or any(not isinstance(flags.get(x), int) for x in labels):
        return [('Held, among cases that may suit ADR or civil referral', {'Too few cases to show': ''})]
    group, held = [c for c in cases if c['flag'] in DIVERTIBLE], held_answers()
    counts, _ = privacy.protect(tally(
        group, [('held', 'Held'), ('not', 'Not held'), ('', 'Not recorded')],
        lambda c: 'held' if c['custody'] in held else 'not' if c['custody'] else ''))
    results = tally(group, [*p['referral']['options'].items(), ('', 'Not recorded')], lambda c: c['referral'])
    out = [('Held, among cases that may suit ADR or civil referral', counts),
           ('Result of the ADR or referral (all these cases)', privacy.protect(results)[0])]
    if isinstance(counts['Held'], int) and counts['Held']:
        for key, name in (('held_reason', 'Main reason held (only those held)'), ('family', 'Main earner or carer (only those held)')):
            options = [*p[key]['options'].items(), ('', 'Not recorded')]
            out.append((name, privacy.protect(tally([c for c in group if c['custody'] in held], options, lambda c: c[key]))[0]))
    return out


def station_tables(cases):
    """(total, [(table name, counts)]) with small counts hidden. Used by every summary."""
    r = RULES.data
    tables = {
        'Review flag': tally(cases, [(k, f['label']) for k, f in r['flag'].items()], lambda c: c['flag']),
        'Offence category': tally(cases, [(k, c['label']) for k, c in r['category'].items()],
                                  category_of),
        'OB entry': tally(cases, [('Made', 'Made'), ('Pending', 'Pending')], lambda c: c['ob_status']),
        'Status': tally(cases, [(s, s) for s in STATUSES], lambda c: c['status']),
    }
    shown = {name: privacy.protect(counts) for name, counts in tables.items()}
    totals = {t for _, t in shown.values()}
    # If any table has to hide the total, no other table may give it away.
    total = totals.pop() if len(totals) == 1 else privacy.HIDDEN
    out = [(name, {k: privacy.HIDDEN for k in counts} if total == privacy.HIDDEN != own_total else counts)
           for name, (counts, own_total) in shown.items()]
    return total, out + (held_tables(cases, shown['Review flag'][0]) if total != privacy.HIDDEN else [])


@app.route('/api/export/register')
def export_register():
    with connect(db_file()) as conn:
        station, cases = station_cases(conn)
    total, tables = station_tables(cases)
    rows = [['PDTS station register, invented demo cases'], ['Station', station['station_name']],
            ['Counts below %d are not shown. "%s" protects them.' % (privacy.SMALL, privacy.HIDDEN)], [],
            ['Total cases recorded', total]]
    for name, counts in tables:
        rows += [[], [name, 'Count']] + [[k, v] for k, v in counts.items()]
    return download(rows, 'PDTS_register')


# ------------------------------------------------------------ printed documents
@app.route('/report/monthly')
def monthly_report():
    """One page of station totals for one month, by the date each case was recorded."""
    today, month = now().date(), request.args.get('month', '')
    if not re.fullmatch(r'20[0-9]{2}-(0[1-9]|1[0-2])', month) or month > today.isoformat()[:7]:
        raise Invalid('Choose a month that has started.')
    with connect(db_file()) as conn:
        station, cases = station_cases(conn)
    total, tables = station_tables([c for c in cases if c['date'][:7] == month])
    return render_template(
        'monthly.html', station=dict(station), today=today.isoformat(), total=total, small=privacy.SMALL,
        hidden=privacy.HIDDEN, tables=dict(tables) if isinstance(total, int) and total else {},
        month=datetime.date.fromisoformat(month + '-01').strftime('%B %Y'), part=month == today.isoformat()[:7],
        rules_version=RULES.version, ob_notice=RULES.data['notice']['ob'])


@app.route('/guide')
def guide():
    r = RULES.data
    return render_template(
        'guide.html', questions=[r['safeguard'][k]['question'] for k in rules.ASKED],
        flags=[f for _, f in sorted(r['flag'].items(), key=lambda kv: -kv[1]['caution'])],
        rules_version=RULES.version, ob_notice=r['notice']['ob'], ob_source=r['notice']['ob_source'])


@app.route('/doc/<kind>/<path:ref>')
def document(kind, ref):
    case, station = one_case(ref)
    if not has_document(kind, case):
        abort(404)
    data = {'case': case, 'station': station, 'today': now().date().isoformat(),
            'ob_notice': RULES.data['notice']['ob']}
    if kind == 'consent':
        return render_template('consent.html', **data)
    if case['flag'] == 'CHILDREN':
        return render_template('referral_child.html', law=RULES.data['children'], **data)
    return render_template('referral.html', offices=offices_for(case), **data)


if __name__ == '__main__':
    # Local use only. On a host, run with gunicorn (see README).
    app.run(host='127.0.0.1', port=5000, debug=False)
