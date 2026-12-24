"""Station version tests with invented data. They need the packages in requirements-station.txt."""
import datetime
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ.setdefault('PDTS_DEVELOPER', '1')          # allows an unprotected key off Windows
import core
try:
    import station
    import vault
except ImportError as e:
    raise unittest.SkipTest('Station packages are not installed: %s' % e)

NO = dict.fromkeys(core.rules.ASKED, 'no')
PIN, PIN2 = '274916', '806153'
SETUP = {'station': 'Invented Station', 'code': 'inv', 'sub_county': 'Somewhere', 'county': 'Nowhere', 'name': 'Insp. A. Chief',
         'number': 'c 100', 'pin': PIN, 'permission': True}


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.data, self.usb = os.path.join(self.root, 'data'), os.path.join(self.root, 'usb')
        os.makedirs(self.usb)
        self.reopen()

    def reopen(self, folder=None):
        self.s = core.STORE = station.StationStore(folder or self.data)
        self.c = core.app.test_client()

    def post(self, path, status=200, c=None, method='post', /, **d):
        r = getattr(c or self.c, method)(path if path.startswith('/api') else '/api/station/' + path, json=d)
        self.assertEqual(r.status_code, status, r.json)
        return r.json

    def state(self, c=None):
        return (c or self.c).get('/api/station/state').json['state']

    def set_up(self):
        self.post('set-up', **SETUP)
        self.post('code', last=self.s.vault.code[-4:])
        self.assertEqual(self.state(), 'ready')

    def add_case(self, code=200, c=None, **k):
        return self.post('/api/records', code, c, station_id='INV', offences=['debt'], age=30, safeguards=NO, adr={}, **k)

    def officer(self, number='P200', role='officer'):
        """Adds someone and signs them in on another client."""
        first = self.post('officers', name='Cpl. B. Desk', number=number, role=role)['pin']
        c = core.app.test_client()
        self.post('sign-in', 200, c, number=number, pin=first)
        self.assertEqual(self.state(c), 'change_pin')
        self.assertTrue(self.add_case(401, c)['signed_out'])            # own PIN first
        self.post('pin', 200, c, pin=first, new_pin=PIN2)
        return c

    def actions(self):
        with self.s.connect() as conn:
            return [r[0] for r in conn.execute('SELECT action FROM audit ORDER BY id')]


class SettingUp(Base):
    def test_set_up_is_checked_and_happens_once(self):
        self.assertEqual(self.state(), 'setup')
        for bad in ({'permission': False}, {'permission': 'yes'}, {'station': ''}, {'code': 'A'}, {'code': 'A1'}, {'county': ' '}, {'name': ''},
                    {'number': ''}, {'pin': '12345'}, {'pin': '123456'}, {'pin': '000000'}, {'pin': 274916}, {'pin': 'abcdef'}, {'number': PIN}):
            with self.subTest(bad):
                self.post('set-up', 400, **{**SETUP, **bad})
                self.assertEqual(self.state(), 'setup')
        self.post('set-up', **SETUP)
        self.assertEqual(self.state(), 'show_code')                      # cannot be skipped past by accident
        self.post('code', 400, last='0000')
        self.post('code', last=self.s.vault.code[-4:].lower())
        self.assertEqual(self.state(), 'ready')
        self.post('set-up', 400, **SETUP)
        self.post('restore', 400, path='x', code='x')

    def test_no_demo_data_or_demo_wording(self):
        self.set_up()
        self.assertEqual(self.c.get('/api/records?station_id=INV').json['records'], [])
        page = self.c.get('/').get_data(as_text=True)
        for word in ('Public demo', 'Fill in a demo', 'Reset demo'):
            self.assertNotIn(word, page)
        ref = self.add_case()['record']['ref']
        self.assertEqual(ref, 'PDTS/INV/%d/001' % core.now().year)
        letter = self.c.get('/doc/referral/' + ref).get_data(as_text=True)
        self.assertNotIn('SAMPLE', letter)
        self.assertIn('OB entry required', letter)
        self.assertNotIn('invented', self.c.get('/api/export/register?station_id=INV').get_data(as_text=True))
        self.assertIn('OB entry required', self.c.get('/api/config').json['ob_notice'])

    def test_old_browser_gets_instructions(self):
        page = self.c.get('/', headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Trident/7.0; rv:11.0)'}).get_data(as_text=True)
        self.assertIn('WebView2', page)
        self.assertIn('Keep using the Occurrence Book', page)


class SigningIn(Base):
    def test_nothing_is_readable_or_changeable_without_signing_in(self):
        self.set_up()
        ref = self.add_case()['record']['ref']
        stranger = core.app.test_client()
        for rule in core.app.url_map.iter_rules():
            if rule.endpoint in station.OPEN or rule.endpoint == 'clear_records':
                continue
            url = str(rule).replace('<path:ref>', ref).replace('<int:user_id>', '1').replace('<kind>', 'referral')
            for method in rule.methods - {'HEAD', 'OPTIONS'}:
                r = stranger.open(url, method=method, json={} if method != 'GET' else None)
                self.assertEqual(r.status_code, 401, (method, url))
        self.assertEqual(self.post('browse', 403, stranger, kind='folder')['status'], 'error')
        self.assertNotIn('code', stranger.get('/api/station/state').json)

    def test_officer_name_comes_from_the_sign_in(self):
        self.set_up()
        c = self.officer()
        r = self.add_case(c=c, officer='Someone Else')['record']
        self.assertEqual(r['officer'], 'Cpl. B. Desk / P200')
        self.post('/api/records/' + r['ref'], 200, self.c, 'put', action='ob_made', ob_number=4, officer='Someone Else')
        with self.s.connect() as conn:
            who = conn.execute('SELECT officer FROM audit WHERE ref = ? ORDER BY id', (r['ref'],)).fetchall()
        self.assertEqual([w[0] for w in who], ['Cpl. B. Desk / P200', 'Insp. A. Chief / C100'])

    def test_only_a_commander_sees_totals_and_settings(self):
        self.set_up()
        c = self.officer()
        month = core.now().date().isoformat()[:7]
        for url in ('/api/export/register?station_id=INV', '/api/export/cases?station_id=INV',
                    '/report/monthly?station_id=INV&month=' + month, '/api/station/settings'):
            self.assertEqual((c.get(url).status_code, self.c.get(url).status_code), (403, 200), url)
        for path, d in (('officers', {'name': 'x', 'number': 'x', 'role': 'commander'}), ('code', {'pin': PIN2}), ('code', {'last': 'x'}),
                        ('backup', {'folder': self.usb}), ('browse', {'kind': 'folder'})):
            self.post(path, 403, c, **d)
        self.post('officers/1', 403, c, 'put', action='new_pin')

    def test_wrong_pins_make_the_account_wait(self):
        self.set_up()
        c = core.app.test_client()
        for _ in range(5):
            self.assertIn('wrong', self.post('sign-in', 400, c, number='C100', pin='999111')['message'])
        self.assertIn('Too many', self.post('sign-in', 400, c, number='C100', pin=PIN)['message'])
        later = core.now() + datetime.timedelta(minutes=16)
        with mock.patch.object(core, 'now', lambda: later):
            self.post('sign-in', 200, c, number='C100', pin=PIN)
        self.assertEqual(self.actions().count('WRONG_PIN'), 5)
        self.assertEqual(self.post('sign-in', 400, c, number='NOBODY', pin=PIN)['message'],
                         self.post('sign-in', 400, c, number='C100', pin='999111')['message'])
        for bad in (None, 5, [], {}):
            self.post('sign-in', 400, c, number='NOBODY', pin=bad)

    def test_idle_accounts_are_signed_out_and_page_refreshes_do_not_count(self):
        self.set_up()
        clock = [1000.0]
        with mock.patch.object(station.time, 'monotonic', lambda: clock[0]):
            self.post('sign-in', number='C100', pin=PIN)
            for _ in range(9):
                clock[0] += 60
                self.assertEqual(self.c.get('/api/records?station_id=INV&poll=1').status_code, 200)
            self.post('alive')                                        # someone is typing
            clock[0] += 9 * 60
            self.assertEqual(self.c.get('/api/records?station_id=INV&poll=1').status_code, 200)
            clock[0] += 61
            self.assertEqual(self.c.get('/api/records?station_id=INV&poll=1').status_code, 401)
        self.assertEqual(self.state(), 'sign_in')

    def test_closed_accounts_and_new_pins_take_effect_at_once(self):
        self.set_up()
        c = self.officer()
        self.post('officers', 400, name='Copy', number='p 200', role='officer')
        self.post('officers', 400, name='X', number='P201', role='boss')
        user = [u for u in self.c.get('/api/station/settings').json['users'] if u['number'] == 'P200'][0]
        self.assertFalse({'pin', 'salt'} & set(user))
        pin = self.post('officers/%d' % user['id'], 200, None, 'put', action='new_pin')['pin']
        self.add_case(401, c)
        self.post('sign-in', 400, c, number='P200', pin=PIN2)
        self.post('sign-in', 200, c, number='P200', pin=pin)
        self.post('officers/%d' % user['id'], 200, None, 'put', action='remove')
        self.assertEqual(self.state(c), 'sign_in')
        self.post('sign-in', 400, c, number='P200', pin=pin)
        self.post('officers/1', 400, None, 'put', action='remove')     # not your own account
        self.post('officers/%d' % user['id'], 400, None, 'put', action='x')

    def test_signing_out(self):
        self.set_up()
        self.post('sign-out')
        self.assertEqual(self.state(), 'sign_in')
        self.add_case(401)
        self.assertEqual(self.actions()[-1], 'SIGNED_OUT')

    def test_commander_can_reset_a_forgotten_pin_only_with_the_code(self):
        self.set_up()
        self.officer()
        code, c = self.s.vault.code, core.app.test_client()
        for d in ({'number': 'C100', 'code': 'x'}, {'number': 'C100', 'code': None}, {'number': 'P200', 'code': code}, {'number': 'Z', 'code': code}):
            self.post('reset-commander', 400, c, pin='551937', **d)
        self.post('reset-commander', 200, c, number='C100', code=code.lower(), pin='551937')
        self.assertEqual(self.state(), 'sign_in')                       # the old session ends too
        self.post('sign-in', 400, number='C100', pin=PIN)
        self.post('sign-in', number='C100', pin='551937')

    def test_recovery_code_needs_the_pin(self):
        self.set_up()
        self.post('code', 400, pin='999111')
        self.assertEqual(vault.clean_code(self.post('code', pin=PIN)['code']), self.s.vault.code)


class Storage(Base):
    def files(self):
        return [os.path.join(p, f) for p, _, fs in os.walk(self.root) for f in fs]

    def test_nothing_is_stored_in_readable_form(self):
        self.set_up()
        self.add_case(description='inventedsecretword')
        self.post('backup', folder=self.usb)
        for path in self.files():
            with open(path, 'rb') as f:
                raw = f.read()
            for word in (b'inventedsecretword', b'Invented Station', b'Chief', b'SQLite format', PIN.encode()):
                self.assertNotIn(word, raw, path)
        with self.assertRaises(sqlite3.DatabaseError):
            sqlite3.connect(self.s.vault.db).execute('SELECT * FROM logs')

    def test_cases_and_log_cannot_be_deleted_or_rewritten(self):
        self.set_up()
        self.add_case()
        for sql in ('DELETE FROM logs', 'DELETE FROM audit', "UPDATE audit SET officer = 'x'"):
            with self.assertRaises(station.sqlcipher3.Error), self.s.connect() as conn:
                conn.execute(sql)

    def test_records_are_there_after_reopening(self):
        self.set_up()
        self.add_case()
        self.reopen()
        self.assertEqual(self.state(), 'sign_in')
        self.post('sign-in', number='C100', pin=PIN)
        self.assertEqual(len(self.c.get('/api/records?station_id=INV').json['records']), 1)

    def test_restore_on_a_new_computer(self):
        self.set_up()
        self.add_case(description='inventedsecretword')
        self.post('backup', folder=self.usb)
        code, (name,) = self.s.vault.code, os.listdir(self.usb)
        copy = os.path.join(self.usb, name)
        with open(copy, 'rb') as f:
            raw = bytearray(f.read())
        raw[len(raw) // 2] ^= 1
        with open(os.path.join(self.root, 'damaged'), 'wb') as f:
            f.write(raw)
        self.reopen(os.path.join(self.root, 'new'))
        for d in ({'path': copy, 'code': vault.new_code()}, {'path': copy, 'code': 'short'}, {'path': copy, 'code': None},
                  {'path': os.path.join(self.root, 'damaged'), 'code': code}, {'path': 'missing', 'code': code}, {'path': 5, 'code': code}):
            with self.subTest(d):
                self.post('restore', 400, **d)
                self.assertEqual(self.state(), 'setup')
        self.post('restore', path=copy, code=code.lower().replace('-', ' '))
        self.post('sign-in', number='C100', pin=PIN)
        self.assertEqual(self.c.get('/api/records?station_id=INV').json['records'][0]['description'], 'inventedsecretword')
        with self.assertRaises(station.sqlcipher3.Error), self.s.connect() as conn:
            conn.execute('DELETE FROM logs')                            # protections come back too

    def test_lost_windows_key_needs_the_recovery_code(self):
        self.set_up()
        code = self.s.vault.code
        os.remove(self.s.vault.key)
        self.reopen()
        self.assertEqual(self.state(), 'locked')
        self.add_case(401)
        self.post('unlock', 400, code=vault.new_code())
        self.post('set-up', 400, **SETUP)                               # never writes over the records
        self.post('unlock', code=code)
        self.assertEqual(self.state(), 'sign_in')
        self.reopen()
        self.assertEqual(self.state(), 'sign_in')

    def test_interrupted_set_up_can_be_repeated(self):
        for name in ('pdts.db.new', 'pdts.key.new', 'pdts.key'):
            with open(os.path.join(self.data, name), 'wb') as f:
                f.write(b'half written')
        self.reopen()
        self.assertEqual(self.state(), 'setup')
        self.set_up()

    def test_a_missing_backup_drive_is_reported_and_recovers(self):
        self.set_up()
        self.assertIn('only on this computer', self.c.get('/api/station/state').json['warnings'][0])
        self.post('backup', 400, folder='relative')
        self.post('backup', 400, folder=os.path.join(self.root, 'none'))
        self.post('backup', folder=self.usb)
        self.assertEqual(self.s.back_up(only_if_changed=True), '')
        self.assertEqual(len(os.listdir(self.usb)), 1)                  # nothing changed, so no second copy
        shutil.rmtree(self.usb)
        self.add_case()
        self.assertIn('plugged in', self.s.back_up(only_if_changed=True))
        self.assertIn('failed', self.c.get('/api/station/state').json['warnings'][0])
        os.makedirs(self.usb)
        self.assertEqual(self.s.back_up(only_if_changed=True), '')
        self.assertEqual(len(os.listdir(self.usb)), 1)

    def test_only_the_oldest_pdts_backups_are_removed(self):
        self.set_up()
        with open(os.path.join(self.usb, 'PDTS_INV_holiday.pdtsbackup'), 'w') as f:
            f.write('not a PDTS backup name')
        when = datetime.datetime(2026, 1, 1, tzinfo=core.KENYA)
        with mock.patch.multiple(vault, KEEP_NEWEST=2, KEEP_DAYS=3):
            for hours in (0, 24, 25, 48, 49, 72, 73, 74):          # 1, 2, 2, then 3 copies a day
                self.s.vault.backup(self.usb, 'INV', when + datetime.timedelta(hours=hours))
        self.assertEqual(sorted(n[9:26] for n in os.listdir(self.usb)),
                         ['2026-01-02_010000', '2026-01-03_010000', '2026-01-04_010000', '2026-01-04_020000', 'holiday.pdtsbacku'])

    def test_wrong_clock_and_changed_rules_are_noticed(self):
        self.set_up()
        with mock.patch.object(core, 'now', lambda: datetime.datetime(2020, 1, 1, tzinfo=core.KENYA)):
            self.assertIn('clock', self.c.get('/api/station/state').json['warnings'][0])
        with mock.patch.object(core.RULES, 'version', 'changed'):
            self.reopen()
            self.assertEqual(self.actions()[-1], 'RULES_CHANGED')


class SelfTest(unittest.TestCase):
    def test_self_test_passes(self):
        ok, lines = station.self_test(with_window=False)
        self.assertTrue(ok, lines)


if __name__ == '__main__':
    unittest.main()
