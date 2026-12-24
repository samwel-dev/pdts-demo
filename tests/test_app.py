"""Server tests with invented data. Run:  python -m unittest discover tests"""
import csv
import datetime
import io
import itertools
import os
import re
import sqlite3
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import app as demo
import core as pdts
import privacy
import rules

NO = dict.fromkeys(rules.ASKED, 'no')
MET = {'complainant_willingness': 'willing', 'respondent_willingness': 'willing',
       'prior_history': 'first', 'behaviour': 'cooperative'}


def new(**k):
    return {'station_id': 'THK001', 'officer': 'Cpl. J. Doe / 12345', 'offences': ['theft'], 'age': 30, 'value': 600,
            'gender': 'Male', 'safeguards': NO, 'adr': MET, 'description': 'invented', **k}


class Base(unittest.TestCase):
    def setUp(self):
        pdts.STORE = demo.DemoStore()
        self.c = pdts.app.test_client()

    def add(self, code=200, **k):
        r = self.c.post('/api/records', json=new(**k))
        self.assertEqual(r.status_code, code, r.json)
        return r.json

    def put(self, ref, code=200, **k):
        r = self.c.put('/api/records/' + ref, json={'officer': 'Cpl. J. Doe', **k})
        self.assertEqual(r.status_code, code, r.json)
        return r.json

    def rows(self, station='THK001'):
        return self.c.get('/api/records?station_id=' + station).json['records']

    def db(self):
        with self.c.session_transaction() as s:
            return sqlite3.connect(os.path.join(demo.DEMO_DIR, 'v%s_%s.db' % (pdts.SCHEMA_VERSION, s['sid'])))

    def export(self, kind, station='THK001'):
        r = self.c.get('/api/export/%s?station_id=%s' % (kind, station))
        self.assertEqual(r.status_code, 200)
        return list(csv.reader(io.StringIO(r.get_data(as_text=True).lstrip('\ufeff'))))


class Records(Base):
    def test_ob_is_pending_until_made_and_always_required(self):
        self.assertIn('OB entry required', self.c.get('/api/config').json['ob_notice'])
        out = self.add()
        self.assertEqual((out['record']['flag'], out['record']['ob_status']), ('ADR', 'Pending'))
        ref = out['record']['ref']
        self.put(ref, action='update', referral='kept', status='Closed')
        self.assertEqual(self.rows()[0]['ob_status'], 'Pending')     # closing a case does not clear it
        self.assertEqual(self.put(ref, action='ob_made', ob_number=12)['record']['ob_status'], 'Made')

    def test_ob_number_is_needed_checked_and_can_be_corrected(self):
        today = pdts.now().date()
        ref = self.add()['record']['ref']
        for bad in ({}, {'ob_number': 0}, {'ob_number': '12'}, {'ob_number': True}, {'ob_number': 10000}, {'ob_number': 3, 'ob_date': 'x'},
                    {'ob_number': 3, 'ob_date': 5}, {'ob_number': 3, 'ob_date': '2999-01-01'}, {'ob_number': 3, 'ob_date': '2020-01-01'}):
            with self.subTest(bad):
                self.put(ref, 400, action='ob_made', **bad)
                self.add(400, ob_made=True, **bad)
        self.assertEqual(self.rows()[0]['ob_status'], 'Pending')
        r = self.add(ob_made=True, ob_number=41)['record']
        self.assertEqual((r['ob_status'], r['ob_number'], r['ob_date']), ('Made', 41, today.isoformat()))
        before = (today - datetime.timedelta(days=1)).isoformat()
        r2 = self.put(r['ref'], action='ob_made', ob_number=14, ob_date=before)['record']
        self.assertEqual((r2['ob_number'], r2['ob_date'], r2['ob_made_at']), (14, before, r['ob_made_at']))
        self.assertIsNone(self.add(ob_number=9)['record']['ob_number'])            # not ticked, so not made
        db = self.db()
        self.assertIn('41', db.execute("SELECT old_value FROM audit WHERE ref = ? AND action = 'OB_MADE'", (r['ref'],)).fetchone()[0])
        db.close()

    def test_browser_cannot_choose_the_flag_or_reference(self):
        r = self.add(offences=['rape'], flag='ADR', ref='X', ob_status='Made', rule='R10')['record']
        self.assertEqual((r['flag'], r['ob_status'], r['ref'][:9]), ('FORMAL_PROTECT', 'Pending', 'PDTS/THK/'))

    def test_references_follow_station_and_kenyan_year(self):
        # 22:30 UTC on 31 December is already 2027 in Kenya.
        when = datetime.datetime(2026, 12, 31, 22, 30, tzinfo=datetime.timezone.utc).astimezone(pdts.KENYA)
        self.rows()
        with mock.patch.object(pdts, 'now', lambda: when - datetime.timedelta(hours=3)):
            self.assertEqual(self.add()['record']['ref'], 'PDTS/THK/2026/001')
        with mock.patch.object(pdts, 'now', lambda: when):
            refs = [self.add()['record'] for _ in range(2)]
        self.assertEqual([r['ref'] for r in refs], ['PDTS/THK/2027/001', 'PDTS/THK/2027/002'])
        self.assertEqual(refs[0]['date'], '2027-01-01')

    def test_answers_are_kept_when_complainant_declines(self):
        r = self.add(adr={**MET, 'complainant_willingness': 'declined', 'prior_history': 'repeat'})['record']
        self.assertEqual((r['flag'], r['adr']['prior_history']), ('FORMAL', 'repeat'))

    def test_updates(self):
        ref = self.add()['record']['ref']
        self.put('PDTS/THK/2026/999', 404, action='ob_made', ob_number=1)
        for bad in ({'action': 'delete'}, {'action': ['update']}, {}, {'custody': 'made up'}, {'custody': ['bond']},
                    {'referral': 5}, {'status': 'Gone'}, {'status': ['Closed']}, {'date': 'soon', 'custody': 'bond'},
                    {'date': '2020-01-01', 'custody': 'bond'}, {'date': '2999-01-01', 'custody': 'bond'},
                    {'status': 'Escalated', 'notes': 'short'}, {'status': 'Closed'},
                    {'status': 'Closed', 'referral': 'waiting'}):
            with self.subTest(bad):
                self.put(ref, 400, **{'action': 'update', **bad})
        r = self.put(ref, action='update', status='Escalated', notes='No agreement was reached')
        self.assertEqual((r['record']['status'], r['record']['flag'], r['consent'], r['referral']), ('Escalated', 'ADR', False, False))
        self.put(ref, 400, action='update', status='Closed')
        self.put(ref, 400, action='update', status='Open')
        self.put(self.add(offences=['rape'])['record']['ref'], 400, action='update', status='Escalated', notes='No agreement was reached')

    def test_progress_is_kept_with_its_dates_and_never_changes_the_flag(self):
        made = self.add()['record']
        r = self.put(made['ref'], action='update', custody='over_24', held_reason='no_bail', family='yes')['record']
        self.assertEqual((r['custody'], r['held_reason'], r['family'], r['custody_date']), ('over_24', 'no_bail', 'yes', made['date']))
        self.assertEqual((r['referral_date'], r['closed_date'], r['flag'], r['ob_status']), ('', '', 'ADR', 'Pending'))
        self.put(made['ref'], 400, action='update', custody='over_24')               # nothing changed
        r = self.put(made['ref'], action='update', custody='not_held')['record']
        self.assertEqual((r['held_reason'], r['family']), ('', 'yes'))               # no reason without being held
        db = self.db()
        self.assertEqual(db.execute("SELECT COUNT(*) FROM audit WHERE ref = ? AND action = 'UPDATE'", (made['ref'],)).fetchone()[0], 2)
        db.close()

    def test_saved_case_can_be_opened_again(self):
        out = self.add()
        self.assertEqual(self.c.get('/api/records/' + out['record']['ref']).json, out)
        self.assertEqual(self.c.get('/api/records/PDTS/THK/2026/999').status_code, 404)

    def test_bad_input_is_refused_not_crashed(self):
        for bad in ({'age': 0}, {'age': 121}, {'age': '30'}, {'age': True}, {'value': -1}, {'value': 10 ** 30}, {'value': 1.5},
                    {'offences': []}, {'offences': ['nope']}, {'offences': [['theft']]}, {'offences': 'theft'},
                    {'station_id': 'X'}, {'station_id': ['THK001']}, {'officer': ' '}, {'officer': 5}, {'gender': 'x'}, {'gender': ['Male']},
                    {'safeguards': {'SG1': 'maybe'}}, {'safeguards': []}, {'safeguards': {'SG1': ['no']}},
                    {'adr': {'x': 'y'}}, {'offences': ['other']}, {'description': 'x' * 2001}):
            with self.subTest(bad):
                self.add(400, **bad)
        for method in ('post', 'put'):
            for body in ('[1]', '{', 'null'):
                url = '/api/records' + ('/PDTS/THK/2026/001' if method == 'put' else '')
                self.assertEqual(getattr(self.c, method)(url, data=body, content_type='application/json').status_code, 400)
        self.assertEqual(self.c.post('/api/records', data='x' * 70000, content_type='application/json').status_code, 413)

    def test_missing_safeguard_answers_count_as_not_known(self):
        self.assertEqual(self.add(offences=['debt'], safeguards={})['record']['flag'], 'REVIEW')

    def test_audit_uses_server_time_and_cannot_be_changed(self):
        ref = self.add()['record']['ref']
        self.put(ref, action='ob_made', ob_number=12, timestamp='1999-01-01')
        db = self.db()
        rows = db.execute('SELECT timestamp, action, old_value, new_value FROM audit WHERE ref = ?', (ref,)).fetchall()
        self.assertEqual([r[1] for r in rows], ['CREATED', 'OB_MADE'])
        self.assertTrue(rows[1][0].startswith(pdts.now().date().isoformat()))
        self.assertIn('Pending', rows[1][2])
        for sql in ('UPDATE audit SET officer = "x"', 'DELETE FROM audit'):
            with self.assertRaises(sqlite3.Error):
                db.execute(sql)
        db.close()

    def test_every_seed_case_gets_a_flag(self):
        flags = [r['flag'] for s in ('BGM001', 'ELD001', 'NRB001') for r in self.rows(s)]
        self.assertEqual(len(flags), 12)
        self.assertEqual(set(flags), set(pdts.RULES.data['flag']))
        self.assertEqual(self.rows(), [])                    # stations are kept apart

    def test_reset(self):
        self.add()
        self.assertEqual(self.c.delete('/api/records').status_code, 200)
        self.assertEqual(self.rows(), [])

    def test_cases_are_still_recorded_when_the_rules_are_broken(self):
        with mock.patch.object(pdts, 'RULES', rules.load('/does/not/exist')):
            r = self.add(offences=['other'], other_specify='invented', adr={}, safeguards={**NO, 'SG1': 'yes'})['record']
            self.assertEqual((r['flag'], r['safeguards']), ('REVIEW', ['SG1']))
            self.assertTrue(self.c.get('/api/config').json['rules_error'])
            self.export('register'), self.export('cases')

    def test_records_survive_an_offence_being_removed_from_the_rules(self):
        self.add()
        broken = rules.Rules({**pdts.RULES.data, 'offence': {'other': pdts.RULES.data['offence']['other']}})
        with mock.patch.object(pdts, 'RULES', broken):
            self.assertEqual(self.rows()[0]['offence_labels'], ['theft'])
            self.export('register'), self.export('cases')


class Privacy(Base):
    def test_identifiers_are_refused_in_every_text_field(self):
        ref = self.add()['record']['ref']
        for t in ('call 0712345678', 'call 0712 345 678', '+254-712-345-678', 'ID 12345678', 'x@example.com', 'car KBX 123A'):
            with self.subTest(t):
                self.add(400, description=t)
                self.add(400, offences=['other'], other_specify=t)
                self.put(ref, 400, action='update', notes=t)
        self.add(description='on 2026-12-01 about 20,000 to 1,500,000 shillings, plots 12 and 14')

    def test_possible_names_must_be_checked(self):
        for t in ('taken by Jane Doe', 'Mr. Kamau was there'):
            self.assertTrue(self.add(400, description=t)['confirm_names'])
        self.add(description='near the Land Registry office'.replace('office', 'Office'), names_checked=True)
        self.add(400, description='call 0712 345 678', names_checked=True)      # never allowed

    def test_exports_leave_out_identifying_details(self):
        for age in (11, 30, 31, 32, 33, 34):
            self.add(age=age, description='secretword', officer='Sgt Secretofficer', ob_made=True, ob_number=7531)
        for kind in ('cases', 'register'):
            out = str(self.export(kind))
            for secret in ('secretword', 'Secretofficer', '7531', 'PDTS/THK', pdts.now().date().isoformat(), "'11'", "'30'"):
                self.assertNotIn(secret, out)

    def test_case_export_never_has_fewer_than_five_alike(self):
        for i in range(23):
            self.add(offences=[['theft', 'debt', 'bribery'][i % 3]], age=[20, 40, 70][i % 5 % 3], gender=['Male', 'Female'][i % 7 % 2])
        rows = self.export('cases')
        lines = [tuple(r) for r in rows[rows.index([]) + 2:]]
        self.assertTrue(lines)
        self.assertTrue(all(lines.count(x) >= 5 for x in lines))

    def test_register_is_for_one_station_and_hides_small_counts(self):
        rows = self.export('register', 'NRB001')
        self.assertIn(['Total cases recorded', '<5'], rows)
        self.assertFalse(any(v in ('1', '2', '3', '4') for r in rows for v in r))

    def test_register_counts_people_held_without_giving_small_groups_away(self):
        def held_part():
            rows = self.export('register')
            return dict(r for r in rows[[r and r[0] for r in rows].index('Held, among cases that may suit ADR or civil referral') + 1:] if len(r) == 2)
        refs = [self.add()['record']['ref'] for _ in range(4)]
        self.assertEqual(list(held_part()), ['Too few cases to show'])
        refs += [self.add()['record']['ref'] for _ in range(8)]
        for i, ref in enumerate(refs):
            self.put(ref, action='update', custody='bond' if i < 6 else 'not_held', **({'held_reason': 'no_bail', 'family': 'yes'} if i < 6 else {}))
        got = held_part()
        self.assertEqual((got['Held'], got['Not held'], got['Could not pay bail or find a surety'], got['Yes']), ('6', '6', '6', '6'))
        self.put(refs[0], action='update', custody='not_held')
        self.put(refs[1], action='update', custody='not_held')
        got = held_part()
        self.assertFalse(set(got.values()) & {'1', '2', '3', '4'})
        self.assertNotIn('Could not pay bail or find a surety', got)

    def month(self, station, month, code=200):
        r = self.c.get('/report/monthly?station_id=%s&month=%s' % (station, month))
        self.assertEqual(r.status_code, code)
        return r.get_data(as_text=True)

    def test_monthly_report(self):
        this = pdts.now().date().replace(day=1)
        last = (this - datetime.timedelta(days=1)).isoformat()[:7]
        page = self.month('NKU001', last)
        self.assertIn('Cases recorded: <b>28</b>', page)
        self.assertIn('held in <b>11</b> and not held in <b>6</b>', page)
        self.assertNotIn('has not finished', page)
        for secret in ('PDTS/NKU', 'J. Doe', 'Fence damaged'):
            self.assertNotIn(secret, page)
        for i in range(3):
            self.add(officer='Sgt Secretofficer', description='secretword', ob_made=True, ob_number=7531)
        page = self.month('THK001', this.isoformat()[:7])
        self.assertIn('&lt;5', page)
        self.assertIn('too few cases', page)
        self.assertIn('has not finished', page)
        self.assertFalse(re.search('<table|Secretofficer|secretword|7531|May suit ADR', page))
        self.assertIn('No cases were recorded', self.month('NYR001', last))
        for bad in ('', '2026-13', '2999-01', "2026-01'", '2026-1'):
            self.month('THK001', bad, 400)
        self.month('nope', last, 400)

    def test_hidden_counts_cannot_be_worked_out(self):
        for counts in itertools.product(range(9), repeat=3):
            shown, total = privacy.protect(dict(enumerate(counts)))
            hidden = [k for k, v in shown.items() if isinstance(v, str)]
            self.assertFalse([k for k in shown if 0 < counts[k] < 5 and k not in hidden], counts)
            if hidden and isinstance(total, int):
                left = total - sum(v for v in shown.values() if not isinstance(v, str))
                spans = [range(5) if shown[k] == '<5' else range(5, 25) for k in hidden]
                fits = [c for c in itertools.product(*spans) if sum(c) == left]
                for i, k in enumerate(hidden):
                    if 0 < counts[k] < 5:
                        self.assertGreater(len({c[i] for c in fits}), 1, (counts, shown, total))

    def test_csv_formulas_are_disarmed(self):
        self.assertIn('"\'=1+1"', privacy.to_csv([['=1+1']]))


class Security(Base):
    def test_headers_and_no_inline_code(self):
        r = self.c.get('/')
        self.assertIn("script-src 'self'", r.headers['Content-Security-Policy'])
        page = r.get_data(as_text=True)
        self.assertFalse(re.search(r'\son\w+=|<script>|style=', page))
        r.close()

    def test_other_host_names_are_refused(self):
        self.assertEqual(self.c.get('/api/config', headers={'Host': 'evil.example'}).status_code, 400)
        self.assertEqual(self.c.get('/api/config', headers={'Host': 'localhost:5000'}).status_code, 200)

    def test_documents_escape_text_and_hold_no_names(self):
        out = self.add(offences=['debt'], officer='<img src=x onerror=1>')
        page = self.c.get('/doc/referral/' + out['record']['ref']).get_data(as_text=True)
        self.assertNotIn('<img', page)
        self.assertIn('OB entry required', page)
        consent = self.c.get('/doc/consent/' + self.add()['record']['ref']).get_data(as_text=True)
        self.assertNotIn('<input', consent)

    def test_guide_always_says_the_ob_comes_first(self):
        for r in (pdts.RULES, rules.load('/does/not/exist')):
            with mock.patch.object(pdts, 'RULES', r):
                page = self.c.get('/guide').get_data(as_text=True)
                self.assertIn('Every report goes in the Occurrence Book', page)
                self.assertIn('OB entry required', page)

    def test_documents_match_the_flag(self):
        for k, consent, referral in (({}, 200, 200), ({'offences': ['rape']}, 404, 404), ({'offences': ['bribery']}, 404, 404),
                                     ({'offences': ['drunk_disorderly']}, 404, 404), ({'offences': ['debt']}, 404, 200),
                                     ({'offences': ['minor_traffic']}, 404, 200), ({'age': 11}, 404, 200), ({'age': 13}, 404, 200)):
            ref = self.add(**k)['record']['ref']
            self.assertEqual(self.c.get('/doc/consent/' + ref).status_code, consent, k)
            self.assertEqual(self.c.get('/doc/referral/' + ref).status_code, referral, k)

    def test_child_letter_cites_the_right_section(self):
        page = self.c.get('/doc/referral/' + self.add(age=11)['record']['ref']).get_data(as_text=True)
        self.assertIn('221(1)', page)
        self.assertNotIn('224', page)

    def test_nothing_in_the_app_says_ob_no(self):
        for folder, _, files in os.walk(HERE):
            if any(x in folder for x in ('.git', 'tests', '__pycache__')):
                continue
            for f in files:
                if f.endswith(('.html', '.js', '.json', '.py')) and f != 'rules.py':
                    with open(os.path.join(folder, f), encoding='utf-8') as h:
                        self.assertIsNone(re.search(r'\bOB["\']?\s*[:=]\s*["\']?NO\b|refuses ADR|without an? OB', h.read(), re.I), f)

    @unittest.skipIf(os.name == 'nt', 'Windows uses per-user temp folders')
    def test_demo_folder_is_private(self):
        self.assertEqual(os.stat(demo.DEMO_DIR).st_mode & 0o777, 0o700)


if __name__ == '__main__':
    unittest.main()
