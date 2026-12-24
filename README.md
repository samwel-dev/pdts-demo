# PDTS: Pre-Arrest Diversion Tracking System

**A reporting tool for Kenyan police front desks.** It records every complaint at the first point of contact and flags the ones that appear suitable for a different channel, such as alternative dispute resolution (ADR) or a civil referral, so that the data can inform policy.

**PDTS does not decide cases and does not direct police action.** An Occurrence Book (OB) entry is required in every case, whatever PDTS flags. A flag is a recorded observation for review and statistics. The officer, the ODPP and the courts decide what happens to a case.

> **This is a public demo. All data in it is invented, and records are deleted after a few hours. Do not enter real cases in it.** The offline version for a police station is described in [STATION.md](STATION.md), with what must be in place before it holds real cases.

---

## Why it exists

Kenya's remand facilities are heavily overcrowded, and many of the cases behind that are petty matters that national policy already says should be considered for diversion. What is missing is data: how many cases enter the system, of what kind, and how many could have gone down another route.

- About **70%** of cases processed through the criminal justice system were petty offences, according to the National Council on the Administration of Justice's 2018 audit ([Nation report](https://nation.africa/kenya/gender/alarm-as-jails-swarm-with-young-men-and-women--3400288), [ICJ Kenya summary](https://decrimpovertystatus.org/its-time-for-kenya-to-decriminalise-petty-offences/)).
- Prisons held a daily average of about **60,700 people in 2025**, and **40.3%** of them were unconvicted remand prisoners ([KNBS Economic Survey 2026, as reported by The Star](https://www.the-star.co.ke/news/2026-05-02-death-row-convicts-double-as-prisons-strain-with-inmates)). Official capacity is about 34,000, so the prisons hold roughly 1.8 times their capacity ([World Prison Brief](https://www.prisonstudies.org/country/kenya)).
- In an ODPP remand case review, about **two-thirds of remandees interviewed had dependants** ([Kenya News Agency, 2018](https://www.kenyanews.go.ke/preliminary-report-on-remand-case-review-action/)).
- Clean Start Africa, which supports formerly imprisoned women, reports that about **90% of imprisoned women in Kenya are mothers** ([Vance Center, 2025](https://www.vancecenter.org/?p=8780)). This is the organisation's figure, not an official statistic.

PDTS creates a consistent record at the first point of contact, so that policy makers, the ODPP, researchers and partners can see reporting trends and where diversion could be considered.

---

## What PDTS does

An officer records the facts of a complaint. PDTS keeps three things apart:

- **Offence category:** what is alleged. A mixed case can have up to five offences.
- **Safeguard flags:** any number. Five safety questions are asked in every case: sexual element, partner or family violence, child victim, injury or weapon, and pressure or fear. Age and vulnerability are added automatically.
- **Review flag:** exactly one, worked out from the rules below. The first match wins. If a case has several offences, the most cautious flag wins.

| Rule | Condition | Review flag |
|---|---|---|
| R1 | Person complained against is under 12 | Children's Officer review |
| R2 | Sexual element, partner or family violence, injury or weapon, or pressure | Formal process + protection |
| R3 | Person complained against is 12 to 17 | Children's Officer review |
| R4 | A child is the victim or at risk | Formal process + protection |
| R5 | Offence that is always formal, such as bribery or forgery | Formal process |
| R6 | Any safeguard question answered "Not known" | Officer to review |
| R7 | Traffic matter | Traffic register |
| R8 | Civil, family or land matter | May suit civil referral |
| R9 | ADR declined, repeat offender, resisted arrest, or value at or above the limit | Formal process |
| R10 | Every ADR condition is met | May suit ADR |
| R11 | Anything else | Officer to review |

Someone who may be at risk is never asked about ADR: once a safety question is answered "Yes", or the person complained against is under 18, the willingness questions disappear.

Each result says why the flag was given and shows whether the OB entry is **Made** or **Pending**. Marking it as made needs the OB number and date. Pending entries stay on a reminder list until then. An officer who disagrees with a flag can escalate the case; the original flag stays on record.

### What happened next

Later, an officer can use **Update** to record:

| Field | Why it matters |
|---|---|
| Was the person held, and how far did it go | Shows custody in cases that looked suitable for another route |
| Main reason held | Shows what stood in the way, such as no surety or no mediator available |
| Main earner or carer (yes, no, not known) | Shows the effect on families, with no names or details |
| Result of the ADR or referral | Shows whether agreements are kept |
| Date of each step | Shows how long each route takes |

The main figure in the commander's view is **how many people were held in cases that may have suited ADR or civil referral, and why**. These answers never change the flag. PDTS does not say that holding anyone was wrong.

### Checking against the Occurrence Book

- **Compare with the Occurrence Book:** choose a day to list the OB numbers PDTS holds. A complaint in the book that is not on the list is missing from PDTS. PDTS cannot see the book, so a person makes this comparison.
- PDTS points out any OB number used for more than one case. A wrong number can be corrected, and the change is logged.

### Printouts

- **Monthly report:** one page of station totals for a chosen month, to print or save as PDF. It opens on the last finished month and has the same small-count protection as the exports. In the demo, choose Nakuru Central to see a full month of invented cases.
- **Officer guide:** one page for the front desk, at `/guide`. Its questions and flag wording come from `rules.toml`.

### Made for a busy front desk

- Type what is alleged in English or Kiswahili ("stolen phone", "wizi", "deni") and pick the match, or use the full list.
- Only the questions a case needs are shown.
- If something is missing, everything still needed is listed at once and marked on the form.
- Pressing Enter never saves a case by accident, and unsaved work is not cleared without asking.

---

## Changing the rules

All categories, questions, answer lists, search words, value limits, rules and legal text are in one file: **`rules.toml`**.

1. Edit `rules.toml` in a text editor and change `version`.
2. Check it: `python rules.py`
3. Restart PDTS. Each record stores the rules version used.

PDTS refuses a file that would let ADR, civil referral or the traffic register override a safeguard, or that says an OB entry is not needed. If the file is refused or damaged, cases can still be recorded and are all marked "Officer to review".

**Provisional:** the value limits (KES 20,000 and 50,000) are screening limits chosen for PDTS. The Children Act, the ODPP Diversion Guidelines and the Police Standing Orders were checked, and none of them sets a figure. The Kiswahili search words should be checked by officers who will use them. Legal text marked `source_checked = false` still needs a Kenyan lawyer, and printed letters say so.

---

## Screenshots

All screenshots show invented sample data.

**Dashboard: cases flagged by channel**

![PDTS dashboard](dashboard.png)

**Recording a case**

![PDTS intake form](intake.png)

**A recorded case and its flag**

![PDTS triage result](triage-result.png)

**Recording what happened next**

![PDTS update form](update-case.png)

**Case log**

![PDTS case log](case-log.png)

**Monthly report (invented figures)**

![PDTS monthly report](monthly-report.png)

**Officer guide**

![PDTS officer guide](officer-guide.png)

**Sample referral letter (a draft for the officer to review)**

![PDTS sample referral letter](referral-letter.png)

---

## Legal framework

PDTS is designed around existing Kenyan law rather than proposing new policy:

- Article 159(2)(c) of the Constitution: alternative dispute resolution
- Article 50(9): the victim's right to be heard
- Children Act (Cap. 141), sections 8, 32, 110, 111, 144, 145, 218, 220, 221 and 227
- National Police Service Standing Orders (Legal Notice 100 of 2017): Chapter 59 paragraph 18 and Appendix 41(a) paragraph 4 (Occurrence Book), Chapter 22 paragraph 7 (interviewing victims), Chapter 42 paragraph 3 (P3 and Post-Rape Care forms)
- ODPP Diversion Policy and Guidelines (2019):
  - Only the Public Prosecutor can offer diversion (paragraph 7). Police may ask for it (paragraph 10). A PDTS flag is neither.
  - Diversion must be considered for petty offences, children and vulnerable people (paragraphs 34, 35 and 44).
  - Felonies, repeat offenders and people diverted before need exceptional circumstances (paragraph 48). PDTS does not flag repeat offenders for ADR, and sends people diverted before to an officer to review. It does **not** sort offences into felonies and misdemeanours. A lawyer should confirm which offences that may be flagged for ADR, theft in particular, are felonies.
- Section 117, Traffic Act
- Mental Health Act, Cap. 248
- Data Protection Act, 2019

---

## Data protection

- There are **no fields** for the names, ID numbers, phone numbers or email addresses of complainants or people complained against. Consent forms print with blank lines, filled in by hand.
- Text fields refuse phone numbers, ID numbers, vehicle registrations and email addresses. They warn about possible names, but **cannot catch every name**, so officers must not type them.
- The officer's name or badge number is recorded for accountability. "End shift" clears it. The demo has no login, so there it is not proof of who made an entry. The station version has personal PINs.
- No drafts are kept in the browser.
- OB numbers can lead back to a person in the book, so they are shown on screen only and never appear in exports, reports or letters. Exports leave out references, exact ages, dates and descriptions. Custody and family answers appear only as station totals, never on a case line. Counts below 5 are hidden, along with others that would reveal them. Case lines are hidden step by step until at least five look alike. Someone who compares several exports or monthly reports over time, or already knows a lot about a case, could still learn something, so share exports with care.
- Every change is written to an audit log with the server's time. The app cannot edit or delete that log.
- **In this public demo**, each visitor gets a private temporary database, deleted about three hours after last use.

---

## Tech

Python (Flask), SQLite, HTML/CSS/JavaScript. Python 3.11 or later. Nothing is loaded from the internet.

| File | What it holds |
|---|---|
| `rules.toml`, `rules.py` | The rules, and the engine that checks and applies them |
| `core.py`, `privacy.py` | Everything both versions share: cases, flags, exports, reports, letters |
| `app.py` | The public web demo: invented data in temporary databases |
| `station.py`, `vault.py` | The station version: window, PINs, encrypted storage, backups |

---

## Run it locally

    pip install -r requirements.txt
    python app.py

Then open http://127.0.0.1:5000

Run the tests (invented cases only):

    python -m unittest discover tests

The station tests are skipped unless `requirements-station.txt` is installed.

## Host it

    export PDTS_SECRET="a-long-random-string"
    export PDTS_HTTPS=1
    export PDTS_HOSTS="your-demo-address.example"
    gunicorn app:app --workers 1 --threads 4

Use one worker so each visitor's session stays with the same process.

---

## Roadmap

- Pilot at one station with a partner organisation
- Independent security review of the station version
- A rule for how long records are kept
- Legal review of the value limits and references
- Technical documentation

---

## Author

**Samwel Kironget Simotwo**

This is a personal project. It is not an official product of, or endorsed by, any government agency.

## License

MIT. See [LICENSE](LICENSE).
