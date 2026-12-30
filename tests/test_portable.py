import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from seu_pulse.portable import activate, location, prepare
from seu_pulse.storage import Storage


class MigrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "旧 目录"
        self.src = self.root / "data/runtime"
        self.db = self.src / "seu-pulse.db"
        self.key = "a" * 32
        env = patch.dict(os.environ, LOCALAPPDATA=temp.name)
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(os.chdir, Path.cwd())
        db = Storage(self.db).connection
        try:
            db.execute("INSERT INTO sources VALUES ('test','{}')")
            db.execute("""INSERT INTO notices VALUES
                ('n','test','n','通知',NULL,NULL,'1','1',NULL,NULL,'测试','h','{}')""")
            db.commit()
        finally:
            db.close()

    def test_copy_and_reopen(self):
        before = self.db.read_bytes()
        for name in ("profile.json", "recommendations.json", "unrelated.json"):
            (self.src / name).write_text("{}", encoding="utf8")
        self.assertEqual(prepare(self.key, self.root)["notices"], 1)
        db = activate(self.key)
        self.assertEqual(db.read_bytes()[:16], before[:16])
        conn = sqlite3.connect(db)
        try:
            self.assertEqual(conn.execute("select title from notices").fetchone()[0], "通知")
        finally:
            conn.close()
        self.assertEqual(before, self.db.read_bytes())
        self.assertFalse((db.parent / "unrelated.json").exists())
        for name in ("profile.json", "recommendations.json"):
            self.assertEqual((db.parent / name).read_bytes(), b"{}")
        with self.assertRaises(FileExistsError):
            prepare(self.key, self.root)

    def test_corrupt_input_leaves_no_target(self):
        (self.src / "profile.json").write_bytes(b"[")
        with self.assertRaises(ValueError):
            prepare(self.key, self.root)
        self.db.write_bytes(b"broken")
        with self.assertRaises(sqlite3.DatabaseError):
            prepare(self.key, self.root)
        self.assertEqual(list(location(self.key).parent.iterdir()), [])

    def test_new_and_missing(self):
        with self.assertRaises(ValueError):
            prepare("../escape")
        self.assertEqual(prepare(self.key)["notices"], 0)
        db = activate(self.key)
        db.unlink()
        with self.assertRaises(FileNotFoundError):
            activate(self.key)
        self.assertFalse(db.exists())
