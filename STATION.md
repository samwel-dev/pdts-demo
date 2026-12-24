# PDTS station version

An offline program for **one Windows computer** at a police station. It records cases alongside the Occurrence Book (OB). It never replaces the OB, and it never decides what happens to a case.

## Before any real case is recorded

Do not skip these. The set-up screen asks the commander to confirm permission.

- [ ] Written permission from the police service to run the pilot.
- [ ] A Kenyan lawyer has checked the rules, the value limits and the legal references in `rules.toml`. References marked `source_checked = false` print as "to be confirmed".
- [ ] The Data Protection Act, 2019 has been considered: who is responsible for the data, how long it is kept, and whether an assessment or registration is needed.
- [ ] An IT or security person has looked at PDTS and at the computer. PDTS has not had an independent security review.
- [ ] Officers have practised on the web demo with invented cases.

## The computer

- Windows 10 or 11, 64-bit. The internet is not needed.
- The Microsoft Edge WebView2 Runtime. Windows 11 has it. If it is missing, PDTS says so.
- One Windows account used only for PDTS, with a password. PDTS records open only in the Windows account that set it up.
- Turn on BitLocker if this edition of Windows has it.
- Set Windows to lock the screen after a few minutes.
- Two USB drives for backups.

## Install

1. Copy `PDTS-station.zip` to the computer. Right-click it, choose **Extract All**, and put the `PDTS` folder somewhere permanent, such as `C:\PDTS`.
2. Only an administrator should be able to change that folder, because it holds the rules.
3. Open `PDTS.exe`. The program is not signed, so Windows may warn about an unknown publisher. Check first that the file came from you: its SHA-256 code must match the one published with the build.
4. The commander fills in the set-up screen.
5. **Write the recovery code on paper**, seal it in an envelope and lock it in the station safe.
6. Under **Settings**, choose the USB drive for backups and press **Save folder and back up now**.
7. Under **Settings**, add each officer. PDTS gives a first PIN, and the officer chooses their own when they sign in.

To check a computer without touching any records, run this in the `PDTS` folder. It uses invented data and shows a message when it finishes:

```
PDTS.exe --self-test
```

## Every day

- Make the OB entry first, then record the case in PDTS.
- Sign in with your own service number and PIN. Sign out when you leave the desk. PDTS signs you out after 10 minutes without use.
- After 5 wrong PINs an account waits 15 minutes.
- If PDTS or the power is off, carry on with the OB and enter the case afterwards.

| | Officer | Station commander |
|---|---|---|
| Record and update cases, print letters | Yes | Yes |
| See the station's cases | Yes | Yes |
| Exports and monthly report | No | Yes |
| Officers, backups, recovery code, activity log | No | Yes |

## Backups

PDTS makes an encrypted copy when it opens, when it closes, and every hour if something changed. Each copy is read back and checked. The newest 24 are kept, plus the last one of each day for the last 60 days it was used. If the USB drive is missing, everyone sees a warning.

**A backup cannot be opened without the recovery code.** If the computer and the code are both lost, nobody can recover the records.

Practise a restore once before the pilot starts.

| Problem | What to do |
|---|---|
| Computer broken or replaced | Install PDTS, choose **Restore from a backup instead**, pick the newest `.pdtsbackup` file and enter the recovery code. |
| "Enter the recovery code" appears | Windows was reinstalled, or this is a different Windows account. Enter the code. |
| Officer forgot their PIN | The commander gives a new one under Settings. |
| Commander forgot their PIN | On the sign-in screen choose **I am the commander** and use the recovery code. |

## How records are protected, and the limits

- The database and backups are encrypted (SQLCipher, AES-256). The key is locked by Windows to one Windows account on one computer.
- PDTS listens only to its own computer, never to a network.
- Cases and log entries cannot be deleted in PDTS, and every change carries the name of the person signed in.
- **Limits:** someone who can use that Windows account, or an administrator of the computer, could get at the key. PINs control who uses PDTS; they do not replace the Windows password. Anyone who shares a PIN makes the log unreliable.
- Exported files and printouts are **not** encrypted. Look after them.
- There is no automatic deletion yet. Agree how long to keep records before the pilot.

Records are in `%LOCALAPPDATA%\PDTS`. Do not copy or edit those files by hand.

## Changing the rules

Edit `rules.toml` beside `PDTS.exe`, change its `version`, and reopen PDTS. An unsafe file is refused, and cases are then marked "Officer to review". The activity log shows when the rules changed, and each case keeps the version used.

## Building it yourself

GitHub builds and tests the program on a Windows machine after each change: open the repository's **Actions** tab, choose the newest **Station version (Windows)** run with a green tick, and download **PDTS-station** under Artifacts. You need to be signed in to GitHub.

Or, on a Windows computer with Python 3.13 and the internet, double-click `build_station.bat`. Never put a station's database, key or backups in the project folder or on GitHub.
