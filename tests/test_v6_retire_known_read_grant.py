from datetime import timedelta
from unittest.mock import MagicMock
import unittest
from scripts.v6_retire_known_read_grant import eligible, retire_once, TOKEN_AT, LOCK_AT


class RetirementTests(unittest.TestCase):
    def snapshot(self):
        return (True, 1, 1, 1, TOKEN_AT, LOCK_AT, True,
                LOCK_AT + timedelta(minutes=12))

    def test_only_exact_expired_unchanged_snapshot_eligible(self):
        self.assertTrue(eligible(self.snapshot()))
        for index, changed in ((0,False),(1,2),(2,0),(3,0),
                               (4,TOKEN_AT+timedelta(seconds=1)),
                               (5,LOCK_AT+timedelta(seconds=1)),(6,False),
                               (7,LOCK_AT+timedelta(minutes=10))):
            row = list(self.snapshot())
            row[index] = changed
            self.assertFalse(eligible(tuple(row)))

    def test_default_off_never_connects(self):
        connect = MagicMock()
        self.assertEqual(retire_once(connect), 'DENIED_NOT_APPROVED')
        connect.assert_not_called()

    def connection(self, rows):
        connect = MagicMock()
        conn = connect.return_value
        conn.autocommit = False
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchone.side_effect = rows
        cur.rowcount = 1
        return connect, conn, cur

    def test_changed_snapshot_rolls_back_before_archive_or_delete(self):
        connect, conn, cur = self.connection([(True,True), tuple([False]+list(self.snapshot()[1:]))])
        self.assertEqual(retire_once(connect, approved=True), 'RETIREMENT_DENIED_OR_ROLLED_BACK')
        self.assertFalse(any(c.args[0].startswith(('CREATE','DELETE')) for c in cur.execute.call_args_list))
        conn.commit.assert_not_called()
        conn.rollback.assert_called_once()

    def test_failed_archive_copy_prevents_deletion(self):
        connect, conn, cur = self.connection([(True,True),self.snapshot(),(True,),(True,),(0,)])
        self.assertEqual(retire_once(connect, approved=True), 'RETIREMENT_DENIED_OR_ROLLED_BACK')
        self.assertFalse(any(c.args[0].startswith('DELETE') for c in cur.execute.call_args_list))
        conn.commit.assert_not_called()

    def test_commit_uncertainty_never_retries(self):
        connect, conn, cur = self.connection([(True,True),self.snapshot(),(True,),(True,),(1,)])
        conn.commit.side_effect = RuntimeError('synthetic lost acknowledgement')
        self.assertEqual(retire_once(connect, approved=True), 'RETIREMENT_UNKNOWN_NO_RETRY')
        self.assertEqual(connect.call_count, 1)
        self.assertEqual(conn.commit.call_count, 1)


if __name__ == '__main__':
    unittest.main()
