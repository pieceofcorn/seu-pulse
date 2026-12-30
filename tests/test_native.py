import json
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from seu_pulse.knowledge import Library


class NativeBackend(unittest.TestCase):
    def test_first_start_utf8(self):
        with tempfile.TemporaryDirectory(prefix="SEU 中文 ") as tmp:
            base = Path(tmp)
            shutil.copy("config.toml", base)
            env = dict(os.environ, PYTHONPATH=str(Path.cwd()), PYTHONIOENCODING="ascii")
            env.pop("DEEPSEEK_API_KEY", None)

            def invoke(**request):
                raw = subprocess.check_output(
                    [sys.executable, "-m", "seu_pulse.desktop"],
                    cwd=base,
                    env=env,
                    input=(json.dumps(request, ensure_ascii=False) + "\n").encode(),
                    timeout=30,
                )
                return json.loads(raw.decode("utf-8"))

            health = invoke(op="health")
            self.assertEqual(health["protocol"], 1)
            self.assertEqual(health["python"], ".".join(map(str, sys.version_info[:3])))
            self.assertTrue(all(health[k] for k in ("ai", "pdf", "office")))
            self.assertIn(health["ocr"], ("absent", "ready"))
            self.assertFalse((base / "data").exists())
            self.assertEqual(invoke(op="profile")["education"], {})
            self.assertFalse((base / "data/runtime/profile.json").exists())
            self.assertEqual(invoke(op="feed"), [])
            self.assertIn(
                "研究生院全部公告", [s["name"] for s in invoke(op="scope")["sources"]]
            )
            invoke(op="profile", change=dict(key="major", value="建筑设计"))
            self.assertEqual(invoke(op="profile")["education"]["major"], "建筑设计")

    def test_empty_queue_and_feed_imports(self):
        with tempfile.TemporaryDirectory(prefix="SEU 中文 ") as tmp:
            shutil.copy("config.toml", tmp)
            code = """
import sys
from seu_pulse.desktop import run_request
assert run_request({"op": "feed"}) == []
assert run_request({"op": "next"}) == {"processed": False}
assert not set(sys.modules).intersection({
    "pydantic", "pydantic_ai", "openai", "rapidocr_onnxruntime", "pypdfium2", "lxml"
})
"""
            subprocess.run(
                [sys.executable, "-X", "utf8", "-c", code], cwd=tmp,
                env=dict(os.environ, PYTHONPATH=str(Path.cwd())), check=True, timeout=15,
            )

    def test_dates_without_profile_or_model(self):
        from seu_pulse.desktop import feed
        from seu_pulse.models import CollectedNotice, convert_notice, utcnow
        from seu_pulse.service import PulseService

        with tempfile.TemporaryDirectory() as tmp:
            path = shutil.copy("config.toml", tmp)
            with PulseService.from_config(path) as service:
                item = CollectedNotice(
                    "测试", content="报名截止时间为2030年12月30日，活动日期为2031年1月2日。"
                )
                with service.storage.connection:
                    service.storage.upsert(*convert_notice(
                        item, service.config.sources[0].id, "活动", utcnow()
                    ))
                row = feed(service, [], [])[0]
                self.assertEqual(
                    [(n["name"], n["time"]["value"]) for n in row["matters"][0]["time_nodes"]],
                    [("报名截止", "2030-12-30"), ("活动开始", "2031-01-02")],
                )

    def test_text_survives_without_ocr(self):
        import pypdfium2 as pdf
        import io

        data = io.BytesIO()
        with pdf.PdfDocument.new() as doc:
            doc.new_page(100, 100).close()
            doc.save(data)
        with patch.dict(sys.modules, {"rapidocr_onnxruntime": None}):
            result = Library.pdf(None, data.getvalue())
        self.assertIn("OCR", result["warning"])
        self.assertEqual(result["pages"][0]["page"], 1)

    def test_quit_saves_completed_lists_and_skips_after_deadline(self):
        import threading
        from dataclasses import replace
        from seu_pulse import desktop
        from seu_pulse.config import Config
        from seu_pulse.service import PulseService
        from .test_webpages import DIRECT, LIST

        release, done = threading.Event(), threading.Event()
        sources = tuple(replace(DIRECT, id=f"list-{i}", interval_seconds=0) for i in range(3))

        def read(url, source):
            if source.id == "list-0":
                return LIST
            try:
                release.wait(5)
                return LIST
            finally:
                done.set()

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(Path(tmp) / "exit.db", sources=sources)
            try:
                # 隔离首次建表的磁盘耗时，退出采集仍只有 0.5 秒。
                with PulseService(cfg):
                    pass
                with patch.object(desktop, "EXIT_FETCH_SECONDS", 0.5), patch.object(
                    desktop.HttpClient, "get", side_effect=read
                ) as get:
                    totals = desktop.collect_hosts(cfg, {"op": "collect", "closing": True})
                self.assertEqual(get.call_count, 2)
                self.assertEqual(totals["successful_sources"], 1)
                self.assertEqual(totals["failed_sources"], 1)
                self.assertEqual(totals["skipped_sources"], 1)
                self.assertEqual(totals["inserted"], 3)
            finally:
                release.set()
            self.assertTrue(done.wait(2))
            with PulseService(cfg) as service:
                db = service.storage.connection
                self.assertEqual(db.execute("SELECT count(*) FROM runs WHERE finished_at IS NULL").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT count(*) FROM runs").fetchone()[0], 3)
                self.assertEqual(len(service.list_notices()), 3)
                self.assertEqual([r[0] for r in db.execute(
                    "SELECT error_category FROM source_runs ORDER BY source_id"
                )], [None, "exit_timeout", "exit_skipped"])

    def test_quit_interrupted_during_second_list(self):
        import sqlite3
        # 在真正的子进程中中断第二个列表，不能依赖 finally 清理。
        code = """
import os, sys
from dataclasses import replace
from pathlib import Path
from seu_pulse import desktop
from seu_pulse.config import Config
from tests.test_webpages import DIRECT, LIST
def read(self, url, source):
    if source.id == "list-1":
        os._exit(37)
    return LIST
desktop.HttpClient.get = read
sources = tuple(replace(DIRECT, id=f"list-{i}", interval_seconds=0) for i in range(2))
desktop.collect_hosts(Config(Path(sys.argv[1]), sources=sources), {"op":"collect","closing":True})
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "interrupt.db"
            proc = subprocess.run([sys.executable, "-X", "utf8", "-c", code, str(path)], timeout=15)
            self.assertEqual(proc.returncode, 37)
            db = sqlite3.connect(path)
            try:
                self.assertEqual(db.execute("SELECT count(*) FROM notices").fetchone(), (3,))
                self.assertEqual(db.execute("SELECT count(*), count(finished_at) FROM runs").fetchone(), (1, 1))
                self.assertEqual(db.execute("SELECT source_id FROM source_runs").fetchall(), [("list-0",)])
                self.assertEqual(db.execute("PRAGMA quick_check").fetchone(), ("ok",))
            finally:
                db.close()

    def test_parent_disconnect_terminates_job(self):
        code = (
            "from seu_pulse import desktop; import time; "
            "desktop.run_request=lambda req: time.sleep(45); desktop.main()"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            input=b'{"op":"feed","watch":true}\n',
            timeout=15,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 125, result.stderr)
