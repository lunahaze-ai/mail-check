"""Workspace queue ownership, browser evidence and durable intake history."""
import importlib
import importlib.util
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from mailcheck import db, native_sourcing as sheets, sourcing_filters
from tests.historical_row_seed import queued


def uid():
    return str(uuid4())


class HistoricalRowTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec("mailcheck.manual_applications"), "Missing workspace queue")
        self.q = importlib.import_module("mailcheck.manual_applications")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "workspace.sqlite"
        self.conn = db.connect(self.path)
        self.addCleanup(self.conn.close)
        self.a = db.add_account(self.conn, label="A", email="a@example.test")
        self.conn.execute("INSERT INTO bidders(name,created_at) VALUES('B','2026-01-01')")
        self.conn.execute("INSERT INTO bidder_assignments(bidder_id,account_id,account_label,start_date) VALUES(1,?,'A','2020-01-01')", (self.a,))
        self.conn.commit()
        book = sheets.create_book(self.conn, 1)
        self.tab_id = sheets.create_tab(self.conn, book, self.a, "A")
        self.tab = sheets.owned(self.conn, self.tab_id, {"role":"admin"})
    def queued(self):
        return queued(self.conn, self.a, self.tab_id)

    def test_manual_hold_and_authorized_release(self):
        key=self.queued()
        row_id=next(iter(self.q.row_statuses(self.conn,self.tab_id)))
        stamp=self.conn.execute("SELECT created_at FROM native_rows WHERE id=?",(row_id,)).fetchone()[0]
        opened=self.q.manual_open(self.conn,self.tab,row_id,stamp,uid(),"bidder:1")
        self.assertEqual(key,opened["queueItemId"])
        with self.assertRaises(self.q.QueueError):
            self.q.manual_open(self.conn,self.tab,row_id,stamp,uid(),"bidder:1")
        payload=dict(operationId=uid(),attemptId=opened["attemptId"],outcome="not_submitted",evidence="no_click_tab_closed")
        self.assertEqual("queued",self.q.manual_outcome(self.conn,self.tab,row_id,payload,"bidder:1")["status"])
