"""
Encrypted storage for the station version: the case database, its key and backups.

One secret, the RECOVERY CODE, is made at set-up and written down by the station
commander. The database and every backup are encrypted with a key made from it.

    pdts.db     the encrypted database (SQLCipher)
    pdts.key    the recovery code, locked by Windows (DPAPI) to this Windows
                account on this computer, so that PDTS can open without asking
    backups/    encrypted copies, useless without the recovery code

If the computer breaks, a backup and the recovery code bring everything back.
If BOTH the computer and the recovery code are lost, nobody can.
"""
import ctypes
import hashlib
import os
import re
import secrets
import shutil
import sys
import threading

import sqlcipher3

LETTERS = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'       # no I, L, O or U, which are easy to misread
BACKUP_NAME = re.compile(r'^PDTS_[A-Z0-9]+_(\d{4}-\d{2}-\d{2})_\d{6}\.pdtsbackup$')
KEEP_NEWEST, KEEP_DAYS = 24, 60                    # the newest copies, and the last one of each day


class VaultError(Exception):
    """A problem to show to the person using PDTS."""


# --------------------------------------------------------------- recovery code
def new_code():
    code = ''.join(secrets.choice(LETTERS) for _ in range(32))      # 160 random bits
    return '-'.join(code[i:i + 4] for i in range(0, 32, 4))


def clean_code(text):
    if not isinstance(text, str):
        return ''
    text = re.sub(r'[^0-9A-Z]', '', text.upper()).replace('O', '0').replace('I', '1').replace('L', '1')
    return text if len(text) == 32 else ''


def key_of(code):
    # The code is long and random, so one hash is enough. A PIN would not be.
    return hashlib.sha256(b'PDTS database key 1:' + clean_code(code).encode()).hexdigest()


# ------------------------------------------------- locking the code to Windows
class _Blob(ctypes.Structure):
    _fields_ = [('size', ctypes.c_uint32), ('data', ctypes.POINTER(ctypes.c_char))]


def _dpapi(name, data):
    """Windows Data Protection: only this Windows account on this computer can undo it."""
    def blob(b):
        return _Blob(len(b), ctypes.cast(ctypes.create_string_buffer(b, len(b)), ctypes.POINTER(ctypes.c_char)))
    source, extra, out = blob(data), blob(b'PDTS station key'), _Blob()
    ui_forbidden = 1
    if not getattr(ctypes.windll.crypt32, name)(ctypes.byref(source), None, ctypes.byref(extra), None, None,
                                                ui_forbidden, ctypes.byref(out)):
        raise VaultError('Windows could not lock or unlock the key.')
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free(ctypes.cast(out.data, ctypes.c_void_p))


def _lock(data):
    if sys.platform == 'win32':
        return _dpapi('CryptProtectData', data)
    if os.environ.get('PDTS_DEVELOPER') == '1':
        return data                                # tests only: NOT protected
    raise VaultError('The station version runs on Windows only.')


def _unlock(data):
    return _dpapi('CryptUnprotectData', data) if sys.platform == 'win32' else data


def _write(path, data):
    """Written in full under another name first, so a power cut cannot leave half a file."""
    fd = os.open(path + '.new', os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, 'O_BINARY', 0), 0o600)
    with os.fdopen(fd, 'wb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + '.new', path)


# -------------------------------------------------------------------- database
def open_db(path, code):
    """Raises VaultError if the code is wrong or the file is damaged."""
    if not os.path.exists(path):
        raise VaultError('The file was not found.')
    conn = sqlcipher3.connect(path, timeout=15, isolation_level=None)
    try:
        conn.execute('PRAGMA cipher_log_level = NONE')
        conn.execute('PRAGMA key = "x\'%s\'"' % key_of(code))
        conn.row_factory = sqlcipher3.Row
        conn.execute('PRAGMA synchronous = FULL')          # survive power cuts
        conn.execute('SELECT COUNT(*) FROM sqlite_master').fetchone()
    except sqlcipher3.Error:
        conn.close()
        raise VaultError('This recovery code does not open the file, or the file is damaged.')
    return conn


def check_db(path, code, schema_version):
    """Opens a file, looks for damage, and returns how many cases and log entries it holds."""
    conn = open_db(path, code)
    try:
        if conn.execute('PRAGMA cipher_integrity_check').fetchall() \
                or conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise VaultError('The file is damaged.')
        if conn.execute('PRAGMA user_version').fetchone()[0] != int(schema_version):
            raise VaultError('The file was made by a different version of PDTS.')
        return tuple(conn.execute('SELECT COUNT(*) FROM ' + t).fetchone()[0] for t in ('logs', 'audit'))
    except sqlcipher3.Error:
        raise VaultError('The file is not a PDTS database, or it is damaged.')
    finally:
        conn.close()


class Vault:
    def __init__(self, folder, schema_version):
        self.folder = folder
        self.schema_version = schema_version
        self.db = os.path.join(folder, 'pdts.db')
        self.key = os.path.join(folder, 'pdts.key')
        self.local_backups = os.path.join(folder, 'backups')
        self.busy = threading.Lock()
        self.code = ''
        os.makedirs(folder, mode=0o700, exist_ok=True)
        try:
            with open(self.key, 'rb') as f:
                self.unlock(_unlock(f.read()).decode(), save=False)
        except (OSError, ValueError, VaultError):
            pass                                   # state() says what is needed

    def state(self):
        if not os.path.exists(self.db):
            return 'setup'
        return 'ready' if self.code else 'locked'

    def unlock(self, code, save=True):
        """Opens an existing database with its recovery code."""
        open_db(self.db, code).close()
        if save:
            _write(self.key, _lock(clean_code(code).encode()))
        self.code = clean_code(code)

    def connect(self):
        if not self.code:
            raise VaultError('PDTS is locked.')
        return open_db(self.db, self.code)

    def create(self, schema, fill):
        """A new database. fill(conn) adds the first rows. Returns the recovery code."""
        if self.state() != 'setup':
            raise VaultError('PDTS is already set up.')
        code, part = new_code(), self.db + '.new'
        if os.path.exists(part):
            os.remove(part)                        # left by a set-up that did not finish
        conn = sqlcipher3.connect(part, isolation_level=None)
        try:
            conn.execute('PRAGMA key = "x\'%s\'"' % key_of(code))
            conn.row_factory = sqlcipher3.Row
            conn.executescript(schema)
            conn.execute('PRAGMA user_version = %d' % int(self.schema_version))
            fill(conn)
        finally:
            conn.close()
        self._install(part, code)
        return code

    def restore(self, path, code):
        """Puts a backup in place on a computer that has no PDTS database."""
        if self.state() != 'setup':
            raise VaultError('This computer already has a PDTS database. It was not replaced.')
        if not clean_code(code):
            raise VaultError('The recovery code has 32 letters and numbers.')
        counts = check_db(path, code, self.schema_version)
        part = self.db + '.new'
        shutil.copyfile(path, part)
        if check_db(part, code, self.schema_version) != counts:
            raise VaultError('The backup could not be copied in full.')
        self._install(part, code)

    def _install(self, part, code):
        _write(self.key, _lock(clean_code(code).encode()))
        os.replace(part, self.db)
        self.code = clean_code(code)

    # ---------------------------------------------------------------- backups
    def backup(self, folder, station_code, when):
        """Writes one encrypted copy, reads it back to check it, then removes the oldest ones."""
        with self.busy:
            if not os.path.isdir(folder):
                raise VaultError('The backup folder was not found. Is the drive plugged in?')
            name = 'PDTS_%s_%s.pdtsbackup' % (station_code, when.strftime('%Y-%m-%d_%H%M%S'))
            path = os.path.join(folder, name)
            part = path + '.new'
            conn = self.connect()
            try:
                if os.path.exists(part):
                    os.remove(part)
                conn.execute('ATTACH DATABASE ? AS copy KEY "x\'%s\'"' % key_of(self.code), (part,))
                conn.execute('BEGIN IMMEDIATE')    # nothing may change half way through
                conn.execute("SELECT sqlcipher_export('copy')")
                conn.execute('PRAGMA copy.user_version = %d' % int(self.schema_version))
                counts = tuple(conn.execute('SELECT COUNT(*) FROM main.' + t).fetchone()[0] for t in ('logs', 'audit'))
                conn.execute('COMMIT')
                conn.execute('DETACH DATABASE copy')
            except sqlcipher3.Error as e:
                raise VaultError('The backup could not be written. Is the drive full? (%s)' % e)
            finally:
                conn.close()
            if check_db(part, self.code, self.schema_version) != counts:
                raise VaultError('The backup did not match the database.')
            os.replace(part, path)
            old = sorted(n for n in os.listdir(folder) if BACKUP_NAME.match(n) and n.startswith('PDTS_%s_' % station_code))
            last_of_day = {BACKUP_NAME.match(n).group(1): n for n in old}
            keep = set(old[-KEEP_NEWEST:]) | {last_of_day[d] for d in sorted(last_of_day)[-KEEP_DAYS:]}
            for n in old:
                if n not in keep:
                    os.remove(os.path.join(folder, n))
            return path

    def same_disk(self, folder):
        try:
            return os.stat(folder).st_dev == os.stat(self.folder).st_dev
        except OSError:
            return False


def data_folder():
    """PDTS_DATA, or this Windows account's private application folder."""
    if os.environ.get('PDTS_DATA'):
        return os.environ['PDTS_DATA']
    base = os.environ.get('LOCALAPPDATA') or os.path.join(os.path.expanduser('~'), '.local', 'share')
    return os.path.join(base, 'PDTS')
