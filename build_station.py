"""
Builds the station version into dist/PDTS and checks the result.

    python build_station.py

Run it on Windows (build_station.bat does everything, including the set-up).
"""
import hashlib
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'dist', 'PDTS')
EXE = os.path.join(OUT, 'PDTS.exe' if os.name == 'nt' else 'PDTS')


def step(title, *command):
    print('\n== ' + title, flush=True)
    if subprocess.run(command, cwd=HERE).returncode:
        sys.exit('STOPPED: "%s" failed. Do not use this build.' % title)


def main():
    step('Check the rules file', sys.executable, 'rules.py')
    step('Run the tests', sys.executable, '-m', 'unittest', 'discover', 'tests')
    step('Build', sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--log-level', 'WARN',
         '--onedir', '--windowed', '--name', 'PDTS', '--specpath', 'build',
         '--add-data', os.path.join(HERE, 'templates') + os.pathsep + 'templates',
         '--add-data', os.path.join(HERE, 'static') + os.pathsep + 'static',
         '--exclude-module', 'app', 'station.py')
    for name in ('rules.toml', 'STATION.md', 'LICENSE'):      # beside the .exe, so the rules can be edited
        shutil.copy(os.path.join(HERE, name), OUT)

    print('\n== Test the finished program', flush=True)
    report = os.path.join(HERE, 'build', 'self-test.txt')
    if os.path.exists(report):
        os.remove(report)
    try:
        ok = subprocess.run([EXE, '--self-test', '--report', report], timeout=180).returncode == 0
    except subprocess.TimeoutExpired:
        ok = False
    if os.path.exists(report):
        with open(report, encoding='utf-8') as f:
            print(f.read())
    if not ok:
        sys.exit('STOPPED: the finished program failed its self-test. Do not use this build.')

    archive = shutil.make_archive(os.path.join(HERE, 'dist', 'PDTS-station'), 'zip', os.path.join(HERE, 'dist'), 'PDTS')
    with open(archive, 'rb') as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    with open(archive + '.sha256.txt', 'w', encoding='utf-8') as f:
        f.write('%s  PDTS-station.zip\n' % digest)
    print('Ready: %s\nSHA-256: %s' % (archive, digest))


if __name__ == '__main__':
    main()
