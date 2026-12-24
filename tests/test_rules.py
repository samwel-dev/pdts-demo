"""The agreed test cases, all invented. Run:  python -m unittest discover tests"""
import copy
import os
import sys
import tempfile
import tomllib
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import rules

R = rules.load()
MET = {'complainant_willingness': 'willing', 'respondent_willingness': 'willing',
       'prior_history': 'first', 'behaviour': 'cooperative'}


def case(offences, age=30, value=None, adr=None, vulnerabilities=(), **sg):
    return {'offences': offences, 'age': age, 'value': value, 'adr': adr or {},
            'vulnerabilities': list(vulnerabilities),
            'safeguards': {**dict.fromkeys(rules.ASKED, 'no'), **sg}}


# number, what happened, case, review flag, safeguard flags
CASES = [
    ('1', 'theft of 600, first time, both willing', case(['theft'], 19, 600, MET), 'ADR', []),
    ('2', 'same, complainant never asked', case(['theft'], 30, 600, {**MET, 'complainant_willingness': ''}), 'REVIEW', []),
    ('3', 'theft of 45,000', case(['theft'], 30, 45000, MET), 'FORMAL', []),
    ('4a', 'damage of 19,999', case(['malicious_damage'], 30, 19999, MET), 'ADR', []),
    ('4b', 'damage of exactly 20,000', case(['malicious_damage'], 30, 20000, MET), 'FORMAL', []),
    ('5', 'false pretences, previously diverted, indifferent',
     case(['false_pretences'], 36, 8000, {**MET, 'prior_history': 'diverted', 'respondent_willingness': 'indifferent'}), 'REVIEW', []),
    ('6', 'slap by spouse, both "willing"', case(['simple_assault'], 34, 0, MET, SG2='yes'), 'FORMAL_PROTECT', ['SG2']),
    ('7', 'family argument, threats not known', case(['family_argument'], 40, SG2='unknown'), 'REVIEW', []),
    ('8', 'family argument, no concerns', case(['family_argument'], 40), 'CIVIL', []),
    ('9', 'boundary dispute, panga brandished', case(['boundary'], 45, SG4='yes'), 'FORMAL_PROTECT', ['SG4']),
    ('10', 'boundary dispute plus fence damage', case(['boundary', 'malicious_damage'], 45, 4500, MET), 'ADR', []),
    ('11', 'maintenance, child unfed for days', case(['maintenance'], 38, SG3='yes'), 'FORMAL_PROTECT', ['SG3']),
    ('12', 'debt of 30,000', case(['debt'], 40, 30000), 'CIVIL', []),
    ('13', 'debt, lender threatens and keeps ID', case(['debt'], 40, 30000, SG5='yes'), 'FORMAL_PROTECT', ['SG5']),
    ('14', 'age 11, theft of 200', case(['theft'], 11, 200), 'CHILDREN', ['SG6']),
    ('15', 'age 11, sexual allegation, child victim', case(['indecent_assault'], 11, SG1='yes', SG3='yes'), 'CHILDREN', ['SG1', 'SG3', 'SG6']),
    ('16', 'age 16, school fight, no injury', case(['simple_assault'], 16, 0, MET, SG3='yes'), 'CHILDREN', ['SG3', 'SG7']),
    ('17', 'age 16, armed robbery', case(['robbery_violence'], 16), 'FORMAL_PROTECT', ['SG4', 'SG7']),
    ('18', 'drunk and disorderly', case(['drunk_disorderly'], 29), 'REVIEW', []),
    ('19', 'bribery of 5,000', case(['bribery'], 40, 5000, MET), 'FORMAL', []),
    ('20', 'expired insurance', case(['expired_insurance'], 42), 'TRAFFIC', []),
    ('21', 'minor traffic offence, passenger hurt', case(['minor_traffic'], 42, SG4='yes'), 'FORMAL_PROTECT', ['SG4']),
    ('22', '"defilement" typed under Other', case(['other'], 30, SG1='yes', SG3='yes'), 'FORMAL_PROTECT', ['SG1', 'SG3']),
    ('23', 'age 72, confused, consent unclear', case(['theft'], 72, 300, MET, ['mental'], SG5='unknown'), 'REVIEW', ['SG8']),
    ('24', 'repeat offender, theft of 300', case(['theft'], 27, 300, {**MET, 'prior_history': 'repeat'}), 'FORMAL', []),
]


class AgreedCases(unittest.TestCase):
    def test_file_is_accepted(self):
        self.assertEqual(R.error, '')

    def test_cases(self):
        self.assertEqual(len(CASES), 25)
        for number, name, c, flag, safeguards in CASES:
            with self.subTest(number=number, name=name):
                got = R.evaluate(c)
                self.assertEqual((got['flag'], got['safeguards']), (flag, safeguards))

    def test_edges(self):
        for age, flag in ((11, 'CHILDREN'), (12, 'CHILDREN'), (17, 'CHILDREN'), (18, 'ADR')):
            self.assertEqual(R.evaluate(case(['theft'], age, 600, MET))['flag'], flag, age)
        self.assertEqual(R.evaluate(case(['theft'], 30, None, MET))['flag'], 'REVIEW')
        self.assertIn('SG8', R.evaluate(case(['debt'], 65))['safeguards'])
        for answer in ('fled', 'hostile', 'resistant'):
            self.assertEqual(R.evaluate(case(['theft'], 30, 600, {**MET, 'behaviour': answer}))['flag'], 'REVIEW')
        c = case(['debt'])
        del c['safeguards']['SG5']                   # a missing answer is never "no"
        self.assertEqual(R.evaluate(c)['flag'], 'REVIEW')

    def test_mixed_case_uses_most_cautious_flag_in_any_order(self):
        for offences in (['debt', 'bribery'], ['bribery', 'debt']):
            self.assertEqual(R.evaluate(case(offences))['flag'], 'FORMAL')


class UnsafeEditsAreRefused(unittest.TestCase):
    def setUp(self):
        with open(rules.default_path(), 'rb') as f:
            self.data = tomllib.load(f)

    def refused(self, edit):
        d = copy.deepcopy(self.data)
        edit(d)
        with self.assertRaises((rules.RulesError, KeyError, TypeError)):
            rules.check_safe(d)

    def test_unsafe_edits(self):
        edits = {
            'drop safeguard rule': lambda d: d['rule'].pop(1),
            'drop children rule': lambda d: d['rule'].pop(2),
            'drop not-known rule': lambda d: d['rule'].pop(5),
            'drop last rule': lambda d: d['rule'].pop(),
            'ADR first': lambda d: d['rule'].insert(0, {'id': 'X', 'flag': 'ADR', 'reason': 'x'}),
            'rape without safeguard': lambda d: d['offence']['rape'].pop('raises'),
            'neglect without safeguard': lambda d: d['offence']['child_neglect'].pop('raises'),
            'other may be ADR': lambda d: d['offence']['other'].update(track='adr'),
            'unwilling complainant': lambda d: d['adr']['complainant_willingness']['allow'].append('indifferent'),
            'ADR most cautious': lambda d: d['flag']['ADR'].update(caution=99),
            'OB not needed': lambda d: d['flag']['ADR'].update(text='No OB entry is needed.'),
            'OB optional': lambda d: d['office']['land'].update(note='The OB entry is optional.'),
            'notice removed': lambda d: d['notice'].update(ob='This is a flag for review.'),
            'notice contradicts': lambda d: d['notice'].update(ob='OB entry required. No OB entry is needed for ADR.'),
            'unknown held answer': lambda d: d['progress']['custody'].update(held=['nope']),
            'misspelt condition': lambda d: d['rule'][0].update(age_undr=12),
            'cap as text': lambda d: d['offence']['theft'].update(cap='20000'),
            'missing section': lambda d: d.pop('safeguard'),
        }
        for name, edit in edits.items():
            with self.subTest(name):
                self.refused(edit)

    def test_safe_edit_is_accepted(self):
        self.data['offence']['theft']['cap'] = 10000
        rules.check_safe(self.data)

    def test_broken_or_missing_file_still_gives_a_review_flag(self):
        with tempfile.TemporaryDirectory() as d:
            bad = os.path.join(d, 'rules.toml')
            with open(bad, 'w') as f:
                f.write('version = "x\n[[[')
            for path in (bad, os.path.join(d, 'missing.toml')):
                r = rules.load(path)
                self.assertTrue(r.error)
                self.assertEqual(r.evaluate(case(['other'], SG1='yes'))['flag'], 'REVIEW')
                self.assertEqual(r.evaluate(case(['other'], SG1='yes'))['safeguards'], ['SG1'])


if __name__ == '__main__':
    unittest.main()
