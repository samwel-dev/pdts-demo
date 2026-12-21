# PDTS: Pre-Arrest Diversion Tracking System

**A reporting tool for Kenyan police front desks.** It records every complaint at the first point of contact and flags the ones that appear suitable for a different channel, such as alternative dispute resolution (ADR) or a civil referral, so that the data can inform policy.

**PDTS does not decide cases and does not direct police action.** The existing procedure, including any Occurrence Book entry, carries on as normal. A flag is a recorded observation for review and statistics. The officer, the ODPP and the courts decide what happens to a case.

> **This is a public demo. All data in it is invented. Please do not enter real case information.**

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

At intake, an officer records the facts of a complaint. PDTS saves the record and **flags** how the case appears to fit existing policy. It also prepares draft referral or consent documents for the officer to use if they choose.

| Flag recorded | Condition | What the flag means |
|---|---|---|
| **Safeguard (Formal + Protection)** | Sexual offence, GBV, offence against a child, serious violent offence | Serious matter. Formal process continues, with a victim-protection referral noted. Diversion is not flagged. |
| **Child Protection** | Person under 12 years | Flagged for referral to the Children's Officer under the Children Act. |
| **Civil Referral** | Child support, land dispute, debt, boundary dispute | Appears to be a civil matter. The relevant office is noted. |
| **Community ADR** | Petty or economic offence, first-time, willing offender, willing complainant, value under statutory cap | Appears suitable for ADR. A 14-day follow-up is recorded. |
| **Traffic Department** | Minor traffic offence | Flagged as a minor traffic matter for the traffic register. |
| **Formal Process** | Resisted arrest, repeat offender, unwilling offender, complainant refuses ADR, unlisted offence, value above cap | Flagged as a formal-process matter. |

**What you get from the data:** a station dashboard, counts by offence and flag, follow-up tracking, and CSV exports for analysis.

---

## How it works at the front desk

1. **It runs alongside the Occurrence Book, not instead of it.** Reports are recorded in the OB under existing police procedure, and decisions stay with the officer, the ODPP and the courts. PDTS is a documentation aid at intake. It records non-identifying facts, flags the channel that appears to fit, and drafts the paperwork so the officer does not have to write referrals from scratch.
2. **Safeguard checks come first.** Before any diversion is flagged, PDTS checks for sexual offences, gender-based violence, offences against a child, serious violent offences, and a person under 12. These are flagged for formal process with victim protection, or for the Children's Officer. Diversion is not flagged for them.
3. **Suitability and vulnerability checks.** For petty or civil-linked matters (such as debt, family or boundary disputes), the officer records whether it is a first-time, low-value matter under the statutory cap, and whether the complainant and the person complained against are willing to resolve it. A vulnerability flag (elderly, disability, mental illness or psychosocial disability, a visible medical condition, or pregnancy) is also recorded, so that information is on the file for the officer and the prosecutor.
4. **Draft documents and a 14-day follow-up.** PDTS prepares draft consent or referral documents for the officer to review (for a chief, the Children's Officer, or the relevant civil office) and sets a 14-day follow-up date. Every record feeds a station dashboard of non-identifying counts, showing how many cases were flagged as potentially suitable for another channel. That is the data policy makers can use.

---

## Screenshots

All screenshots show invented sample data.

**Dashboard: cases flagged by channel**

![PDTS dashboard](dashboard.png)

**A recorded case and its flag**

![PDTS triage result](triage-result.png)

**Case log**

![PDTS case log](case-log.png)

**Sample referral letter (a draft for the officer to review)**

![PDTS sample referral letter](referral-letter.png)

---

## Legal framework

PDTS is designed around existing Kenyan law rather than proposing new policy:

- Article 159(2)(c) of the Constitution: alternative dispute resolution
- Article 50(9): the victim's right to be heard
- Children Act, 2022
- ODPP Diversion Policy and Guidelines (2019)
- Section 117, Traffic Act
- Mental Health Act, Cap. 248
- Data Protection Act, 2019

---

## Data protection

- The forms have **no fields** for complainant or suspect names, ID numbers, phone numbers or email addresses.
- The free-text description field is labelled "No names" and blocks phone-like numbers and email addresses. It cannot detect names, so officers are told not to enter identifiers.
- The officer's name or badge number is recorded for accountability.
- Exact age, date, station, sub-county and gender can together identify someone in small numbers. Small-cell suppression for exports is on the roadmap.
- **In this public demo**, every visitor gets a private temporary database filled with invented cases. It is deleted after a few hours. Exports, printing and backups that write to the server are disabled.

---

## Tech

Python (Flask), SQLite, HTML/CSS/JavaScript. The station build runs offline on a single Windows computer. This repository is the web demo.

---

## Run it locally

    pip install -r requirements.txt
    python app.py

Then open http://127.0.0.1:5000

## Host it

    export PDTS_SECRET="a-long-random-string"
    export PDTS_HTTPS=1
    gunicorn app:app --workers 1 --threads 4

Use one worker so each visitor's session stays with the same process.

---

## Roadmap

- Pilot at one station with a partner organisation
- A family-impact field in the vulnerability check (for example, primary breadwinner or caregiver)
- Small-cell suppression (k-anonymity) in exported data
- Browser-based printing and export for the hosted demo
- Technical documentation

---

## Author

**Samwel Kironget Simotwo**

This is a personal project. It is not an official product of, or endorsed by, any government agency.

## License

MIT. See [LICENSE](LICENSE).
