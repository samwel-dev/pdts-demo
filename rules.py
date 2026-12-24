"""
Reads rules.toml, checks it is safe, and works out the flags for a case.

The rules themselves live in rules.toml. This file holds only the engine and the
limits that no edit to rules.toml may cross (see check_safe).
"""
import hashlib
import itertools
import os
import re
import sys
import tomllib

ASKED = ['SG1', 'SG2', 'SG3', 'SG4', 'SG5']       # safeguard questions
DIVERTING = {'ADR', 'CIVIL', 'TRAFFIC'}           # flags a safeguard must always beat
ANSWERS = ('yes', 'no', 'unknown')
TRACKS = {'formal', 'adr', 'civil', 'traffic', 'review'}
CONDITIONS = {'age_under', 'any_safeguard', 'track', 'safeguard_not_known',
              'adr_blocked', 'adr_met'}
OB_NOT_NEEDED = re.compile(
    r'\b(no|without|skip|avoid|instead of)\b[^.]{0,20}\b(OB|occurrence book)\b'
    r'|\b(OB|occurrence book)\b[^.]{0,20}\b(no|not|optional|unnecessary)\b', re.I)

# Used only when rules.toml is missing, damaged or unsafe, so that cases can
# still be recorded. Everything is marked for an officer to review.
FALLBACK = {
    'version': 'none',
    'category': {'other': {'label': 'Other'}},
    'offence': {'other': {'category': 'other', 'label': 'Describe the offence', 'track': 'review'}},
    'safeguard': {
        'SG1': {'label': 'Sexual element', 'question': 'Is there any sexual element?'},
        'SG2': {'label': 'Partner or family violence', 'question': 'Is there partner or family violence, threats or control?'},
        'SG3': {'label': 'Child victim or child at risk', 'question': 'Is anyone under 18 the victim or at risk?'},
        'SG4': {'label': 'Injury, weapon or threat to life', 'question': 'Was there an injury, weapon or threat to life?'},
        'SG5': {'label': 'Pressure or fear', 'question': 'Is anyone under pressure, afraid or unable to agree freely?'},
        'SG6': {'label': 'Under 12'}, 'SG7': {'label': 'Aged 12 to 17'}, 'SG8': {'label': 'Vulnerable person'},
    },
    'vulnerability': {}, 'adr': {}, 'office': {}, 'children': {}, 'progress': {},
    'notice': {'ob': 'OB entry required. This is a flag for review, not a decision.', 'ob_source': ''},
    'flag': {'REVIEW': {'label': 'Officer to review', 'caution': 1, 'follow_up_days': 14,
                        'text': 'The rules file could not be used, so an officer needs to look at this case.'}},
    'rule': [{'id': 'R0', 'flag': 'REVIEW', 'reason': 'The rules file could not be used.'}],
}


class RulesError(Exception):
    pass


def default_path():
    """Beside the .exe in a PyInstaller build (so it can be edited), else beside this file."""
    if os.environ.get('PDTS_RULES'):
        return os.environ['PDTS_RULES']
    base = sys.executable if getattr(sys, 'frozen', False) else __file__
    return os.path.join(os.path.dirname(os.path.abspath(base)), 'rules.toml')


class Rules:
    def __init__(self, data, digest='', error=''):
        self.data = data
        self.error = error
        self.version = data['version'] + ('+' + digest if digest else '')

    # ------------------------------------------------------------ evaluation
    def evaluate(self, case):
        """case: offences, age, value, safeguards, vulnerabilities, adr -> flags."""
        d = self.data
        answers = {k: case.get('safeguards', {}).get(k, 'unknown') for k in ASKED}
        flags = {k for k, v in answers.items() if v == 'yes'}
        for o in case['offences']:
            flags.update(d['offence'][o].get('raises', []))
        age = case['age']
        if age < 12:
            flags.add('SG6')
        elif age < 18:
            flags.add('SG7')
        if case.get('vulnerabilities') or age >= 65:
            flags.add('SG8')

        results = [self._one(o, case, flags, 'unknown' in answers.values())
                   for o in case['offences']]
        best = max(results, key=lambda r: d['flag'][r['flag']]['caution'])
        return {'flag': best['flag'], 'rule': best['rule'], 'reasons': best['reasons'],
                'safeguards': sorted(flags), 'rules_version': self.version,
                'follow_up_days': d['flag'][best['flag']].get('follow_up_days', 0)}

    def _one(self, offence_id, case, flags, not_known):
        offence = self.data['offence'][offence_id]
        blocked, missing = self._adr(offence, case)
        for rule in self.data['rule']:
            if 'age_under' in rule and not case['age'] < rule['age_under']:
                continue
            if 'any_safeguard' in rule and not flags & set(rule['any_safeguard']):
                continue
            if 'track' in rule and offence['track'] != rule['track']:
                continue
            if rule.get('safeguard_not_known') and not not_known:
                continue
            if rule.get('adr_blocked') and not blocked:
                continue
            if rule.get('adr_met') and (blocked or missing):
                continue
            reasons = [rule['reason']]
            if rule.get('adr_blocked'):
                reasons += blocked
            elif offence['track'] == 'adr' and rule['flag'] == 'REVIEW':
                reasons += missing
            return {'flag': rule['flag'], 'rule': rule['id'], 'reasons': reasons}
        raise RulesError('No rule matched')      # check_safe makes this unreachable

    def _adr(self, offence, case):
        """Returns (conditions that block ADR, conditions not yet met)."""
        if offence['track'] != 'adr':
            return [], []
        blocked, missing = [], []
        for key, cond in self.data['adr'].items():
            answer = case.get('adr', {}).get(key, '')
            line = cond['label'].rstrip('?') + ': ' + cond['options'].get(answer, 'not recorded')
            if answer in cond['block']:
                blocked.append(line)
            elif answer not in cond['allow']:
                missing.append(line)
        if 'cap' in offence:
            value = case.get('value')
            if value is None:
                missing.append('Value: not recorded')
            elif value >= offence['cap']:
                blocked.append('Value is at or above the KES {:,} limit'.format(offence['cap']))
        return blocked, missing


# ------------------------------------------------------------------- checking
def _require(ok, message):
    if not ok:
        raise RulesError(message)


def _strings(node):
    if isinstance(node, dict):
        for v in node.values():
            yield from _strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v)
    elif isinstance(node, str):
        yield node


def check_safe(data):
    """Refuse a rules file that is incomplete or crosses a fixed limit."""
    for part in ('category', 'offence', 'safeguard', 'vulnerability', 'adr', 'flag', 'office', 'children', 'notice', 'progress'):
        _require(isinstance(data.get(part), dict) and data[part], 'Missing section: ' + part)
    _require(isinstance(data.get('version'), str) and data['version'], 'Missing version')
    _require(isinstance(data.get('rule'), list) and data['rule'], 'Missing rules')
    for sg in ASKED + ['SG6', 'SG7', 'SG8']:
        _require('label' in data['safeguard'].get(sg, {}), 'Missing safeguard ' + sg)
    for sg in ASKED:
        _require(data['safeguard'][sg].get('question'), 'Missing question for ' + sg)

    for name, o in data['offence'].items():
        _require(o.get('label') and o.get('category') in data['category'], 'Unknown category in offence ' + name)
        _require(o.get('track') in TRACKS, 'Unknown track in offence ' + name)
        _require(set(o.get('raises', [])) <= set(ASKED), 'Unknown safeguard in offence ' + name)
        _require('office' not in o or o['office'] in data['office'], 'Unknown office in offence ' + name)
        _require('cap' not in o or (type(o['cap']) is int and o['cap'] > 0), 'Bad cap in offence ' + name)
        if o['category'] == 'sexual':
            _require('SG1' in o.get('raises', []), name + ' must raise SG1')
        if o['category'] == 'child_protection':
            _require('SG3' in o.get('raises', []), name + ' must raise SG3')
    _require(data['offence'].get('other', {}).get('track') == 'review', '"other" must stay on review')

    for key in ('complainant_willingness', 'respondent_willingness'):
        cond = data['adr'].get(key, {})
        _require(cond.get('allow') == ['willing'], 'ADR needs willing answers from both sides')
    for key, cond in data['adr'].items():
        _require(cond.get('label') and cond.get('allow') and 'block' in cond and cond.get('options'),
                 'Incomplete ADR condition ' + key)
        _require(set(cond['allow'] + cond['block']) <= set(cond['options']), 'Unknown answer in ' + key)
    for name, f in data['flag'].items():
        _require(f.get('label') and f.get('text') and type(f.get('caution')) is int, 'Incomplete flag ' + name)
    for r in data['rule']:
        _require(r.get('id') and r.get('reason') and r.get('flag') in data['flag'], 'Incomplete rule')
        _require(set(r) - {'id', 'flag', 'reason'} <= CONDITIONS, 'Unknown condition in rule ' + r['id'])
    for name, office in data['office'].items():
        _require({'name', 'basis', 'note', 'source_checked'} <= set(office), 'Incomplete office ' + name)
    for key in ('office', 'under_12', 'under_14', 'from_12', 'notify', 'privacy', 'care', 'source_checked'):
        _require(key in data['children'], 'Missing children text: ' + key)
    _require(data['notice'].get('ob', '').startswith('OB entry required.') and 'ob_source' in data['notice'],
             'notice.ob must start with "OB entry required."')
    for key in ('custody', 'held_reason', 'family', 'referral'):
        _require(data['progress'].get(key, {}).get('label') and data['progress'][key].get('options'),
                 'Incomplete progress question ' + key)
    _require(set(data['progress']['custody'].get('held', ['?'])) <= set(data['progress']['custody']['options']),
             'Unknown answer in progress.custody held')
    for text in _strings(data):
        _require(not OB_NOT_NEEDED.search(text), 'Text suggests an OB entry is not needed: ' + text)

    # Try every offence against every safeguard, with everything else in favour of ADR.
    engine = Rules(data)
    best = {k: c['allow'][0] for k, c in data['adr'].items()}
    all_no = dict.fromkeys(ASKED, 'no')
    for o in data['offence']:
        def flag(age=30, **sg):
            return engine.evaluate({'offences': [o], 'age': age, 'value': 0, 'adr': best,
                                    'safeguards': {**all_no, **sg}})['flag']
        for sg, answer in itertools.product(ASKED, ('yes', 'unknown')):
            _require(flag(**{sg: answer}) not in DIVERTING, '%s with %s=%s must not be diverted' % (o, sg, answer))
        for age in (1, 11, 12, 17):
            _require(flag(age) not in DIVERTING, '%s at age %d must not be diverted' % (o, age))
        if data['offence'][o].get('raises'):
            _require(flag() not in DIVERTING, o + ' raises a safeguard and must not be diverted')
        for key in best:
            for answer in [''] + [a for a in data['adr'][key]['options'] if a not in data['adr'][key]['allow']]:
                got = engine.evaluate({'offences': [o], 'age': 30, 'value': 0, 'safeguards': all_no,
                                       'adr': {**best, key: answer}})['flag']
                _require(got != 'ADR', 'ADR flagged although %s is "%s"' % (key, answer))
    order = {n: f['caution'] for n, f in data['flag'].items()}
    _require(all(c > max(order[d] for d in DIVERTING if d in order)
                 for n, c in order.items() if n not in DIVERTING),
             'ADR, CIVIL and TRAFFIC must have the lowest caution numbers')


def load(path=None):
    path = path or default_path()
    try:
        with open(path, 'rb') as f:
            raw = f.read().replace(b'\r\n', b'\n')
        data = tomllib.loads(raw.decode('utf-8-sig'))
        check_safe(data)
        return Rules(data, hashlib.sha256(raw).hexdigest()[:8])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RulesError) as e:
        return Rules(FALLBACK, error=str(e) or type(e).__name__)


if __name__ == '__main__':
    r = load(sys.argv[1] if len(sys.argv) > 1 else None)
    print('REFUSED: ' + r.error if r.error else 'OK: rules version ' + r.version)
    sys.exit(bool(r.error))
