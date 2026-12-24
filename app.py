"""
PDTS public demo server.

Every visitor gets a private, temporary database seeded with INVENTED cases.
It is DELETED after a few hours, so this demo must not hold real cases.
Run locally:  python app.py

The version for a police station is station.py. Both share core.py.
"""
import datetime
import json
import os
import re
import secrets
import sqlite3
import tempfile
import threading
import time
import uuid

from flask import jsonify, session

import core
from core import app

MAX_RECORDS = 100           # per visitor session, including the sample cases
SESSION_TTL = 3 * 3600      # temp databases older than this are deleted
PURGE_EVERY = 600
SID_RE = re.compile(r'^[0-9a-f]{32}$')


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


def open_db(path):
    conn = sqlite3.connect(path, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return core.transaction(conn)


def create_db(path):
    """Built under another name, then moved, so nobody sees a half-made database."""
    part = path + '.' + secrets.token_hex(4) + '.new'
    conn = sqlite3.connect(part)
    conn.executescript(core.SCHEMA)
    conn.executemany('INSERT INTO stations VALUES (?,?,?,?,?,?)', STATIONS)
    conn.commit()
    conn.close()
    with open(os.path.join(core.HERE, 'seed_demo.json'), encoding='utf-8') as f:
        seed = json.load(f)
    if not core.RULES.error:                      # the sample cases use its offence names
        with open_db(part) as conn:
            last_month = core.now().replace(day=1) - datetime.timedelta(days=1)
            for s in seed:
                when = last_month.replace(day=s['last_month_day']) if 'last_month_day' in s \
                    else core.now() - datetime.timedelta(days=s['days_ago'])
                ref = core.insert_case(conn, core.check_case(s), when)
                if s.get('update'):
                    core.change_case(conn, ref, {'action': 'update', 'officer': s['officer'], **s['update']},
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
    path = os.path.join(DEMO_DIR, 'v%s_%s.db' % (core.SCHEMA_VERSION, sid))
    if not os.path.exists(path):
        create_db(path)
    else:
        os.utime(path, None)
    return path


class DemoStore:
    demo, limit = True, MAX_RECORDS

    def stations(self):
        return STATIONS

    def connect(self):
        return open_db(db_file())

    def officer(self, data):
        return core.officer_name(data)

    def guard(self):
        return None

    def commander_only(self):
        pass

    def config(self):
        return {'demo': True, 'commander': True}


core.STORE = DemoStore()


@app.route('/api/records', methods=['DELETE'])
def clear_records():
    """Demo only: puts THIS visitor's temporary records back to the invented cases."""
    create_db(db_file())
    return jsonify({'status': 'success'})


if __name__ == '__main__':
    # Local use only. On a host, run with gunicorn (see README).
    app.run(host='127.0.0.1', port=5000, debug=False)
