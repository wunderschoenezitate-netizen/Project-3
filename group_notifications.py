"""Durable, rate-limited notices for owner posts; never copy private post content."""
import logging
import sqlite3
import threading
import time
from contextlib import closing

log = logging.getLogger(__name__)
SEND_INTERVAL = 0.075


def init_db(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS group_notice_preferences (
            user INTEGER PRIMARY KEY, enabled INTEGER NOT NULL, started INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS group_notice_posts (
            chat TEXT NOT NULL, event TEXT NOT NULL, post INTEGER NOT NULL,
            PRIMARY KEY(chat,event));
        CREATE TABLE IF NOT EXISTS group_notice_outbox (
            chat TEXT NOT NULL, event TEXT NOT NULL, user INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending', retry_at REAL NOT NULL DEFAULT 0,
            PRIMARY KEY(chat,event,user));
        CREATE INDEX IF NOT EXISTS group_notice_pending ON group_notice_outbox(status,retry_at);
    ''')
    # Existing users are people who started the main bot before this feature existed.
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'").fetchone():
        db.execute('INSERT OR IGNORE INTO group_notice_preferences '
                   'SELECT user_id,1,0 FROM users')
    db.commit()


def preference(db, user, enabled=None):
    with db:
        db.execute('INSERT OR IGNORE INTO group_notice_preferences VALUES (?,1,?)', (user, int(time.time())))
        if enabled is not None:
            db.execute('UPDATE group_notice_preferences SET enabled=? WHERE user=?', (int(enabled), user))
    return bool(db.execute('SELECT enabled FROM group_notice_preferences WHERE user=?', (user,)).fetchone()[0])


def enqueue(db, message):
    if message.get('_edited') or message.get('date', time.time()) < time.time() - 300:
        return
    chat = str(message['chat']['id'])
    if not chat.startswith('-100') or not chat[4:].isdigit():
        return
    event = 'album:' + str(message['media_group_id']) if message.get('media_group_id') else str(message['message_id'])
    with db:
        fresh = db.execute('INSERT OR IGNORE INTO group_notice_posts VALUES (?,?,?)',
                           (chat, event, message['message_id'])).rowcount
        if fresh:
            db.execute('INSERT OR IGNORE INTO group_notice_outbox (chat,event,user) '
                       'SELECT ?,?,p.user FROM group_notice_preferences p JOIN users u ON u.user_id=p.user '
                       'WHERE p.enabled=1 AND p.started<=?', (chat, event, int(message.get('date', time.time()))))


class Notifier:
    def __init__(self, path, api):
        self.path, self.api = path, api

    def start(self):
        threading.Thread(target=self._worker, name='post-notifications', daemon=True).start()

    def _worker(self):
        while True:
            try:
                with closing(sqlite3.connect(self.path, timeout=10)) as db:
                    sent = self.tick(db)
                time.sleep(SEND_INTERVAL if sent else 1)
            except Exception as exc:
                log.warning('Post notification worker failed (%s)', type(exc).__name__)
                time.sleep(1)

    def tick(self, db, now=None):
        now = time.time() if now is None else now
        db.execute('BEGIN IMMEDIATE')
        try:
            # A global retry deadline obeys Telegram's 429 backoff across recipients.
            row = db.execute("SELECT value FROM settings WHERE key='group_notice_retry_at'").fetchone()
            if row and float(row[0]) > now:
                db.rollback()
                return False
            row = db.execute('SELECT o.chat,o.event,o.user,p.post FROM group_notice_outbox o '
                             'JOIN group_notice_posts p ON p.chat=o.chat AND p.event=o.event '
                             "WHERE o.status='pending' AND o.retry_at<=? ORDER BY o.rowid LIMIT 1", (now,)).fetchone()
            if not row:
                db.rollback()
                return False
            chat, event, user, post = row
            paused = db.execute('SELECT value FROM settings WHERE key=?',
                                (f'group_ai_notify_paused:{chat}',)).fetchone()
            if paused and paused[0] == '1':
                db.rollback()
                return False
            enabled = db.execute('SELECT enabled FROM group_notice_preferences WHERE user=?', (user,)).fetchone()
            last = db.execute('SELECT value FROM settings WHERE key=?', (f'group_notice_user_retry:{user}',)).fetchone()
            if enabled and enabled[0] and last and float(last[0]) > now:
                db.execute('UPDATE group_notice_outbox SET retry_at=? WHERE chat=? AND event=? AND user=?',
                           (float(last[0]), chat, event, user))
                db.commit()
                return True
            status = 'sending' if enabled and enabled[0] else 'skipped'
            db.execute('UPDATE group_notice_outbox SET status=? WHERE chat=? AND event=? AND user=?',
                       (status, chat, event, user))
            db.commit()
        except Exception:
            db.rollback()
            raise
        if status == 'skipped':
            return True
        try:
            self.api('sendMessage', chat_id=user,
                     text='A new jailbreak or unlock has been posted in the private group.\n'
                          'Active group access is required to open it.\n\n'
                          'Notifications: /notifications off',
                     reply_markup={'inline_keyboard': [[{'text': 'Open new post',
                         'url': f'https://t.me/c/{chat[4:]}/{post}'}]]},
                     link_preview_options={'is_disabled': True})
            status = 'sent'
        except Exception as exc:
            error = getattr(exc, 'telegram_error', {})
            code = error.get('error_code')
            if code == 429:
                retry_at = now + max(1, int(error.get('parameters', {}).get('retry_after', 60)))
                with db:
                    db.execute("UPDATE group_notice_outbox SET status='pending',retry_at=? "
                               'WHERE chat=? AND event=? AND user=?', (retry_at, chat, event, user))
                    db.execute("INSERT OR REPLACE INTO settings VALUES ('group_notice_retry_at',?)", (str(retry_at),))
                return True
            if code == 403:
                preference(db, user, False)
            # Never retry an uncertain delivery, which could send a duplicate DM.
            status = 'failed'
            log.warning('Post notification failed for recipient %s (%s)', user, type(exc).__name__)
        with db:
            db.execute('UPDATE group_notice_outbox SET status=? WHERE chat=? AND event=? AND user=?',
                       (status, chat, event, user))
            if status == 'sent':
                db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',
                           (f'group_notice_user_retry:{user}', str(now + 1.1)))
        return True
