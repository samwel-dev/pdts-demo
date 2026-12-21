"""
PDTS public demo server.

Every visitor gets a private, temporary database seeded with INVENTED cases.
No real data is stored or should be entered. Server-side file, backup and print
endpoints are disabled. Run locally:  python app.py
"""
import os
import re
import json
import time
import uuid
import sqlite3
import tempfile
import datetime
from flask import Flask, request, jsonify, render_template, session

app = Flask(__name__)
app.secret_key = os.environ.get('PDTS_SECRET') or os.urandom(24)
app.config.update(
    MAX_CONTENT_LENGTH=64 * 1024,          # reject large requests
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=bool(os.environ.get('PDTS_HTTPS')),
)

APP_VERSION = '1.0.0-demo'
SCHEMA_VERSION = '1'
MAX_RECORDS = 60            # per visitor session
SESSION_TTL = 3 * 3600      # temp databases older than this are deleted
MAX_FIELD_LEN = 2000
HERE = os.path.dirname(os.path.abspath(__file__))
DEMO_DIR = os.path.join(tempfile.gettempdir(), 'pdts_demo_sessions')
os.makedirs(DEMO_DIR, exist_ok=True)
SID_RE = re.compile(r'^[0-9a-f]{32}$')

LOG_COLS = ['ref', 'station_id', 'date', 'offence_category', 'offence_detail', 'other_specify',
            'value', 'exact_age', 'age_band', 'gender', 'vulnerability', 'sub_county',
            'offender_behaviour', 'prior_history', 'offender_willingness',
            'complainant_willingness', 'route', 'kind', 'ob', 'desc', 'follow_up_date',
            'officer', 'party_details', 'resolution_notes', 'created_at', 'resolved_at',
            'override_note', 'anonymous_informant']
REQUIRED = ['ref', 'date', 'value', 'route', 'kind', 'ob', 'desc']
DEFAULTS = {'exact_age': 0, 'party_details': '[]'}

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


def clean(v):
    """Trim overlong text so nobody can stuff the demo database."""
    if isinstance(v, str):
        return v[:MAX_FIELD_LEN]
    return v


def insert_log(conn, data):
    for k in REQUIRED:
        if k not in data:
            raise KeyError(k)
    row = []
    for col in LOG_COLS:
        v = data.get(col, DEFAULTS.get(col, ''))
        if col == 'anonymous_informant' and isinstance(v, bool):
            v = 'Yes' if v else 'No'
        row.append(clean(v))
    conn.execute('INSERT INTO logs (%s) VALUES (%s)' % (
        ','.join('"%s"' % c for c in LOG_COLS), ','.join('?' * len(LOG_COLS))), row)
    conn.execute('INSERT INTO audit (ref, action, detail, timestamp) VALUES (?,?,?,?)',
                 (data['ref'], 'CREATED', clean(data['route']), data.get('created_at', '')))


def create_db(path):
    with sqlite3.connect(path) as conn:
        conn.execute('''CREATE TABLE stations (
            station_id TEXT PRIMARY KEY, station_code TEXT UNIQUE, station_name TEXT,
            sub_county TEXT, county TEXT, region TEXT)''')
        conn.execute('''CREATE TABLE logs (
            ref TEXT PRIMARY KEY, station_id TEXT, date TEXT,
            offence_category TEXT, offence_detail TEXT, other_specify TEXT,
            value INTEGER, exact_age INTEGER, age_band TEXT,
            gender TEXT, vulnerability TEXT, sub_county TEXT,
            offender_behaviour TEXT, prior_history TEXT, offender_willingness TEXT,
            complainant_willingness TEXT,
            route TEXT, kind TEXT, ob TEXT, desc TEXT,
            follow_up_date TEXT, officer TEXT, party_details TEXT, resolution_notes TEXT,
            created_at TEXT, resolved_at TEXT, override_note TEXT,
            anonymous_informant TEXT)''')
        conn.execute('''CREATE TABLE audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ref TEXT, action TEXT, detail TEXT, timestamp TEXT)''')
        conn.executemany('INSERT INTO stations VALUES (?,?,?,?,?,?)', STATIONS)
        seed = os.path.join(HERE, 'seed_demo.json')
        if os.path.exists(seed):
            with open(seed, encoding='utf-8') as f:
                for rec in json.load(f):
                    insert_log(conn, rec)


def purge_old():
    now = time.time()
    for name in os.listdir(DEMO_DIR):
        p = os.path.join(DEMO_DIR, name)
        try:
            if now - os.path.getmtime(p) > SESSION_TTL:
                os.remove(p)
        except OSError:
            pass


def db_file():
    sid = session.get('sid')
    if not sid or not SID_RE.match(sid):
        sid = uuid.uuid4().hex
        session['sid'] = sid
    path = os.path.join(DEMO_DIR, sid + '.db')
    if not os.path.exists(path):
        purge_old()
        create_db(path)
    else:
        os.utime(path, None)
    return path


@app.after_request
def headers(resp):
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['X-Frame-Options'] = 'DENY'
    resp.headers['Referrer-Policy'] = 'no-referrer'
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.route('/')
def index():
    return render_template('index.html')


@app.route('/api/stations', methods=['GET'])
def get_stations():
    with sqlite3.connect(db_file()) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute('SELECT * FROM stations ORDER BY station_name').fetchall()
    return jsonify([dict(r) for r in rows])


@app.route('/api/records', methods=['GET'])
def get_records():
    with sqlite3.connect(db_file()) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute('SELECT * FROM logs ORDER BY created_at DESC, ref DESC').fetchall()
    return jsonify([dict(r) for r in rows])


@app.route('/api/records', methods=['POST'])
def add_record():
    data = request.get_json(silent=True) or {}
    try:
        with sqlite3.connect(db_file()) as conn:
            if conn.execute('SELECT COUNT(*) FROM logs').fetchone()[0] >= MAX_RECORDS:
                return jsonify({'status': 'error',
                                'message': 'Demo limit reached. Use "Clear" to start again.'}), 400
            insert_log(conn, data)
        return jsonify({'status': 'success'})
    except KeyError:
        return jsonify({'status': 'error', 'message': 'Missing required field.'}), 400
    except sqlite3.Error:
        return jsonify({'status': 'error', 'message': 'Could not save this record.'}), 400


@app.route('/api/records/<path:ref>', methods=['PUT'])
def update_record(ref):
    data = request.get_json(silent=True) or {}
    try:
        with sqlite3.connect(db_file()) as conn:
            conn.execute('UPDATE logs SET resolution_notes = ?, resolved_at = ? WHERE ref = ?',
                         (clean(data.get('resolution_notes', '')), data.get('resolved_at', ''), ref))
            conn.execute('INSERT INTO audit (ref, action, detail, timestamp) VALUES (?,?,?,?)',
                         (ref, data.get('action', 'UPDATE'),
                          clean(data.get('resolution_notes', '')), data.get('resolved_at', '')))
        return jsonify({'status': 'success'})
    except sqlite3.Error:
        return jsonify({'status': 'error', 'message': 'Could not update this record.'}), 400


@app.route('/api/records', methods=['DELETE'])
def clear_records():
    """Clears only THIS visitor's temporary records, then re-seeds the invented cases."""
    path = db_file()
    try:
        os.remove(path)
    except OSError:
        pass
    create_db(path)
    return jsonify({'status': 'success'})


def disabled():
    return jsonify({'status': 'error',
                    'message': 'Disabled in the public demo (it writes to the server).'}), 403


@app.route('/api/save_file', methods=['POST'])
def save_file():
    return disabled()


@app.route('/api/print_html', methods=['POST'])
def print_html_route():
    return disabled()


@app.route('/api/backup', methods=['POST'])
def backup_db():
    return disabled()


@app.route('/api/version', methods=['GET'])
def version():
    return jsonify({'app_version': APP_VERSION, 'schema_version': SCHEMA_VERSION})


if __name__ == '__main__':
    # Local use only. On a host, run with gunicorn (see README).
    app.run(host='127.0.0.1', port=5000, debug=False)
