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

APP_VERSION = '1.1.0-demo'
SCHEMA_VERSION = '2'
MAX_RECORDS = 60            # per visitor session
SESSION_TTL = 3 * 3600      # temp databases older than this are deleted
PURGE_EVERY = 600
MAX_FIELD_LEN = 2000
MAX_VALUE = 10 ** 12
OB_NOTICE = 'OB entry required. This is a flag for review, not a decision.'
KENYA = datetime.timezone(datetime.timedelta(hours=3))     # no daylight saving
SID_RE = re.compile(r'^[0-9a-f]{32}$')
GENDERS = ['Male', 'Female', 'Other or not stated']
AGE_BANDS = [(12, 'Under 12'), (18, '12-17'), (25, '18-24'), (65, '25-64'), (999, '65 or over')]
OUTCOMES = {
    'resolve': ['Agreement reached', 'Restitution paid', 'Referral accepted', 'Follow-up completed',
                'Complainant withdrew', 'Other'],
    'escalate': ['Respondent did not attend', 'Mediation failed', 'Agreement broken',
                 'Officer disagrees with the flag', 'Other'],
}
STATUSES = ['Open', 'Resolved', 'Escalated']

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
    follow_up_date TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('Open', 'Resolved', 'Escalated')),
    outcome TEXT NOT NULL, notes TEXT NOT NULL, closed_at TEXT NOT NULL,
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
            for s in seed:
                when = now() - datetime.timedelta(days=s['days_ago'])
                ref = insert_case(conn, check_case(s), when)
                if s.get('close'):
                    change_case(conn, ref, dict(s['close'], officer=s['officer']),
                                when + datetime.timedelta(days=s['close']['after_days']))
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
    case['description'] = private_text(d, 'description', 'Brief description')
    return case


# ----------------------------------------------------------------------- cases
def age_band(age):
    return next(label for limit, label in AGE_BANDS if age < limit)


def audit(conn, when, ref, officer, action, old, new):
    conn.execute('INSERT INTO audit (timestamp, ref, officer, action, old_value, new_value) VALUES (?,?,?,?,?,?)',
                 (when.isoformat(timespec='seconds'), ref, officer, action,
                  json.dumps(old, ensure_ascii=False), json.dumps(new, ensure_ascii=False)))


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
        'ob_status': 'Made' if case['ob_made'] else 'Pending', 'ob_made_at': stamp if case['ob_made'] else '',
        'follow_up_date': (when.date() + datetime.timedelta(days=result['follow_up_days'])).isoformat()
        if result['follow_up_days'] else '',
        'status': 'Open', 'outcome': '', 'notes': '', 'closed_at': '',
    }
    values = [json.dumps(v, ensure_ascii=False) if k in JSON_COLS else v for k, v in row.items()]
    conn.execute('INSERT INTO logs (%s) VALUES (%s)' % (','.join(row), ','.join('?' * len(row))), values)
    audit(conn, when, row['ref'], case['officer'], 'CREATED', {},
          {k: row[k] for k in ('flag', 'rule', 'rules_version', 'ob_status')})
    return row['ref']


def change_case(conn, ref, d, when):
    """ob_made, resolve or escalate. The flag itself is never rewritten."""
    old = conn.execute('SELECT * FROM logs WHERE ref = ?', (ref,)).fetchone()
    if not old:
        abort(404)
    officer, action = officer_name(d), d.get('action')
    stamp = when.isoformat(timespec='seconds')
    if action == 'ob_made':
        if old['ob_status'] == 'Made':
            raise Invalid('The OB entry is already marked as made.')
        new = {'ob_status': 'Made', 'ob_made_at': stamp}
    elif action in list(OUTCOMES):
        if old['status'] != 'Open':
            raise Invalid('This case is already marked %s.' % old['status'].lower())
        if d.get('outcome') not in OUTCOMES[action]:
            raise Invalid('Choose an outcome.')
        notes = private_text(d, 'notes', 'Notes')
        if action == 'escalate' and len(notes) < 10:
            raise Invalid('Give a reason of at least 10 characters.')
        new = {'status': 'Resolved' if action == 'resolve' else 'Escalated',
               'outcome': d['outcome'], 'notes': notes, 'closed_at': stamp}
    else:
        raise Invalid('Unknown action.')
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
    if case['age'] < 18 and r['children']:
        c = r['children']
        notes += [c['under_12'], c['care']] if case['age'] < 12 else [c['from_12']]
        if 12 <= case['age'] < 14:
            notes.append(c['under_14'])
        notes += [c['notify'], c['privacy']]
    vulnerable = set(case['vulnerabilities']) | ({'elderly'} if case['age'] >= 65 else set())
    notes += [v['note'] for k, v in r['vulnerability'].items() if k in vulnerable]
    if case['flag'] == 'CIVIL':
        for name in dict.fromkeys(r['offence'][o].get('office') for o in case['offences']):
            if name:
                office = r['office'][name]
                notes.append('Possible office: %(name)s. %(basis)s.' % office
                             + ('' if office['source_checked'] else ' [Legal reference to be confirmed.]'))
    return notes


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
        'rules_version': RULES.version, 'rules_error': RULES.error, 'ob_notice': OB_NOTICE,
        'stations': [dict(zip(('id', 'code', 'name', 'sub_county', 'county'), s)) for s in STATIONS],
        'categories': [{'id': k, 'label': c['label'],
                        'offences': [{'id': i, 'label': o['label'], 'adr': o['track'] == 'adr'}
                                     for i, o in r['offence'].items() if o['category'] == k]}
                       for k, c in r['category'].items()],
        'questions': [{'id': k, 'text': r['safeguard'][k]['question']} for k in rules.ASKED],
        'safeguards': {k: s['label'] for k, s in r['safeguard'].items()},
        'vulnerabilities': [{'id': k, 'label': v['label']} for k, v in r['vulnerability'].items()],
        'adr': [{'id': k, 'label': c['label'], 'options': [{'id': i, 'label': t} for i, t in c['options'].items()]}
                for k, c in r['adr'].items()],
        'flags': [{'id': k, 'label': f['label']} for k, f in
                  sorted(r['flag'].items(), key=lambda kv: kv[1]['caution'])],
        'genders': GENDERS, 'outcomes': OUTCOMES,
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
    flag = RULES.data['flag'][saved['flag']]
    return jsonify({'status': 'success', 'record': saved, 'flag_label': flag['label'], 'flag_text': flag['text'],
                    'notes': notes_for(saved), 'ob_notice': OB_NOTICE})


@app.route('/api/records/<path:ref>', methods=['PUT'])
def update_record(ref):
    d = body()
    with connect(db_file()) as conn:
        change_case(conn, ref, d, now())
        saved = as_dict(conn.execute('SELECT * FROM logs WHERE ref = ?', (ref,)).fetchone())
    return jsonify({'status': 'success', 'record': saved})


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


@app.route('/api/export/register')
def export_register():
    r = RULES.data
    with connect(db_file()) as conn:
        station, cases = station_cases(conn)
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
    rows = [['PDTS station register, invented demo cases'], ['Station', station['station_name']],
            ['Counts below %d are not shown. "%s" protects them.' % (privacy.SMALL, privacy.HIDDEN)], [],
            ['Total cases recorded', total]]
    for name, (counts, own_total) in shown.items():
        if total == privacy.HIDDEN and own_total != privacy.HIDDEN:
            counts = {k: privacy.HIDDEN for k in counts}
        rows += [[], [name, 'Count']] + [[k, v] for k, v in counts.items()]
    return download(rows, 'PDTS_register')


# ------------------------------------------------------------ printed documents
@app.route('/doc/<kind>/<path:ref>')
def document(kind, ref):
    case, station = one_case(ref)
    r = RULES.data
    data = {'case': case, 'station': station, 'today': now().date().isoformat(), 'ob_notice': OB_NOTICE}
    if case['status'] == 'Escalated':
        abort(404)
    if kind == 'consent' and case['flag'] == 'ADR':
        return render_template('consent.html', **data)
    if kind == 'referral' and case['flag'] == 'CHILDREN':
        return render_template('referral_child.html', law=r['children'], **data)
    if kind == 'referral' and case['flag'] in ('CIVIL', 'TRAFFIC', 'ADR'):
        names = [r['offence'].get(o, {}).get('office') for o in case['offences']] \
            if case['flag'] != 'ADR' else ['adr']
        offices = [r['office'][n] for n in dict.fromkeys(names) if n]
        if offices:
            return render_template('referral.html', offices=offices, **data)
    abort(404)


if __name__ == '__main__':
    # Local use only. On a host, run with gunicorn (see README).
    app.run(host='127.0.0.1', port=5000, debug=False)
