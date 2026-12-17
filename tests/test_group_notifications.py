import sqlite3
import time
import unittest
from unittest.mock import Mock, patch

import group_notifications as notices


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.execute('CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        self.db.execute('CREATE TABLE users (user_id INTEGER PRIMARY KEY, referrer_id INTEGER)')
        self.db.executemany('INSERT INTO users VALUES (?,NULL)', [(1,), (2,), (3,)])
        self.db.commit()
        notices.init_db(self.db)
        self.api = Mock(return_value={})
        self.worker = notices.Notifier(':memory:', self.api)
        self.message = {'chat': {'id': -100123}, 'message_id': 10, 'date': int(time.time())}

    def tearDown(self):
        self.db.close()

    def count(self):
        return self.db.execute('SELECT COUNT(*) FROM group_notice_outbox').fetchone()[0]

    def test_existing_users_receive_only_a_link_not_private_content(self):
        self.message['text'] = 'PRIVATE SECRET POST'
        notices.enqueue(self.db, self.message)
        self.assertEqual(self.count(), 3)
        while self.worker.tick(self.db):
            pass
        self.assertEqual(self.api.call_count, 3)
        self.assertNotIn('PRIVATE SECRET POST', str(self.api.call_args_list))
        self.assertIn('https://t.me/c/123/10', str(self.api.call_args_list))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM group_notice_outbox WHERE status='sent'").fetchone()[0], 3)

    def test_duplicate_updates_and_edits_do_not_notify_again(self):
        notices.enqueue(self.db, self.message)
        notices.enqueue(self.db, self.message)
        notices.enqueue(self.db, {**self.message, 'message_id': 11, '_edited': True})
        self.assertEqual(self.count(), 3)

    def test_album_is_one_announcement(self):
        notices.enqueue(self.db, {**self.message, 'media_group_id': 'album1'})
        notices.enqueue(self.db, {**self.message, 'message_id': 11, 'media_group_id': 'album1'})
        self.assertEqual(self.count(), 3)

    def test_old_posts_are_not_announced(self):
        notices.enqueue(self.db, {**self.message, 'date': int(time.time()) - 1000})
        self.assertEqual(self.count(), 0)

    def test_opt_out_is_respected_at_enqueue_and_delivery(self):
        notices.preference(self.db, 2, False)
        notices.enqueue(self.db, self.message)
        self.assertEqual(self.count(), 2)
        notices.preference(self.db, 1, False)
        while self.worker.tick(self.db):
            pass
        self.assertEqual([c.kwargs['chat_id'] for c in self.api.call_args_list], [3])

    def test_restart_migration_does_not_override_opt_out(self):
        notices.preference(self.db, 1, False)
        notices.init_db(self.db)
        self.assertFalse(notices.preference(self.db, 1))

    def test_new_starter_does_not_receive_older_post(self):
        self.db.execute('INSERT INTO users VALUES (4,NULL)'); self.db.commit()
        with patch.object(notices.time, 'time', return_value=self.message['date'] + 10):
            notices.preference(self.db, 4)
        notices.enqueue(self.db, self.message)
        self.assertEqual(self.count(), 3)

    def test_429_delays_all_recipients_then_retries(self):
        notices.enqueue(self.db, self.message)
        error = RuntimeError('rate limited')
        error.telegram_error = {'error_code': 429, 'parameters': {'retry_after': 15}}
        self.api.side_effect = error
        self.assertTrue(self.worker.tick(self.db, now=100))
        self.assertFalse(self.worker.tick(self.db, now=114))
        self.assertEqual(self.api.call_count, 1)
        self.api.side_effect = None
        self.assertTrue(self.worker.tick(self.db, now=116))
        self.assertEqual(self.api.call_count, 2)

    def test_blocked_user_is_disabled_and_does_not_stop_others(self):
        notices.enqueue(self.db, self.message)
        error = RuntimeError('blocked'); error.telegram_error = {'error_code': 403}
        self.api.side_effect = [error, {}, {}]
        while self.worker.tick(self.db):
            pass
        self.assertFalse(notices.preference(self.db, 1))
        self.assertEqual(self.api.call_count, 3)

    def test_ambiguous_network_failure_is_not_retried(self):
        notices.enqueue(self.db, self.message)
        self.api.side_effect = TimeoutError
        self.worker.tick(self.db)
        row = self.db.execute('SELECT status FROM group_notice_outbox WHERE user=1').fetchone()
        self.assertEqual(row[0], 'failed')
        self.worker.tick(self.db)
        self.assertEqual(self.api.call_args.kwargs['chat_id'], 2)

    def test_inflight_delivery_is_not_repeated_after_worker_restart(self):
        notices.enqueue(self.db, self.message)
        self.db.execute("UPDATE group_notice_outbox SET status='sending' WHERE user=1"); self.db.commit()
        another = notices.Notifier(':memory:', self.api)
        while another.tick(self.db):
            pass
        self.assertEqual([c.kwargs['chat_id'] for c in self.api.call_args_list], [2, 3])

    def test_pause_retains_pending_jobs(self):
        notices.enqueue(self.db, self.message)
        self.db.execute("INSERT INTO settings VALUES ('group_ai_notify_paused:-100123','1')"); self.db.commit()
        self.assertFalse(self.worker.tick(self.db))
        self.api.assert_not_called()
        self.db.execute("UPDATE settings SET value='0'"); self.db.commit()
        self.assertTrue(self.worker.tick(self.db))

    def test_multiple_posts_obey_per_recipient_spacing(self):
        notices.enqueue(self.db, self.message)
        notices.enqueue(self.db, {**self.message, 'message_id': 11})
        for _ in range(6):
            self.worker.tick(self.db, now=100)
        self.assertEqual(self.api.call_count, 3)
        for _ in range(3):
            self.worker.tick(self.db, now=102)
        self.assertEqual(self.api.call_count, 6)


if __name__ == '__main__':
    unittest.main()
