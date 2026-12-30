"""解压到临时目录，在最小 PATH 中验证便携后端，绝不打开现用数据库。"""
from pathlib import Path
import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import subprocess
import sys
import tempfile
import zipfile

CHECK = r"""
import io, sys, os, importlib.metadata as metadata
from pathlib import Path
import zipfile
from seu_pulse.attachments import office
from seu_pulse.knowledge import Library
from types import SimpleNamespace
import seu_pulse, pypdfium2, openai, httpx2, pydantic_ai, lxml.etree
root = Path.cwd().resolve()
assert sys.flags.isolated and sys.flags.no_user_site
assert all(Path(p).resolve().is_relative_to(root) for p in sys.path), sys.path
assert all(Path(m.__file__).resolve().is_relative_to(root) for m in
           (seu_pulse,pypdfium2,openai,httpx2,pydantic_ai,lxml.etree))
assert metadata.version('pydantic-ai-slim') == '2.54.0'
data=io.BytesIO()
with zipfile.ZipFile(data,'w') as z:
    z.writestr("word/document.xml","<doc><p><t>校园通知</t></p></doc>")
assert '校园通知' in str(office(data.getvalue()))
for part, xml in [
    ("ppt/slides/slide1.xml", "<slide><p><t>校园通知</t></p></slide>"),
    ("xl/worksheets/sheet1.xml", "<sheet><row><c><t>校园通知</t></c></row></sheet>"),
]:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        if part.startswith("xl/"):
            z.writestr("xl/workbook.xml","<workbook/>")
        z.writestr(part, xml)
    assert "校园通知" in str(office(data.getvalue()))
if sys.argv[1] == 'full':
    from PIL import Image,ImageDraw,ImageFont
    img=Image.new("RGB",(1150,240),"white")
    font = Path(os.environ["SystemRoot"])/"Fonts"/"msyh.ttc"
    ImageDraw.Draw(img).text((45,60),"东南大学研究生院校园通知",font=ImageFont.truetype(str(font),65),fill="black")
    pdf=io.BytesIO()
    img.save(pdf,format="PDF")
    page=Library.pdf(SimpleNamespace(ocr=None),pdf.getvalue())["pages"][0]
    assert page["method"]=="OCR" and page["text"]=="东南大学研究生院校园通知", page
print("隔离导入、Office 和可选 OCR 检查成功")
"""


def check_collection(cwd, run):
    """仅使用本机模拟站点，覆盖真实管道、HTTP、解析、SQLite 与正常退出。"""
    state = {"revision": 1, "slow": False}
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/robots.txt":
                content = "User-agent: *\nAllow: /"
            elif self.path == "/list":
                if state["slow"]:
                    release.wait(10)
                    return
                content = '<li><a href="/2026/1224/c21682a595169/page.htm">测试通知</a></li>'
            elif self.path.endswith("page.htm"):
                content = ('<meta charset="utf-8"><h1 class="arti_title">测试通知</h1>'
                           '<div class="wp_articlecontent"><p>报名截止2030年1月1日。修订版'
                           + str(state["revision"]) + '</p></div>')
            else:
                self.send_error(503)
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(content.encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        port = server.server_port
        config = "".join(
            f'[[sources]]\nid="{name}"\nname="{name}"\ncollector="webplus"\n'
            f'url="http://127.0.0.1:{port}/{name}"\nretries=0\nrequest_interval_seconds=0\n'
            for name in ("list", "unavailable")
        )
        (cwd / "config.toml").write_text(config, encoding="utf8")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            first = run("collect")
            assert first["inserted"] == 1 and first["failed_sources"] == 1, first
            assert run("collect")["unchanged"] == 1
            state["revision"] = 2
            assert run("collect")["updated"] == 1
            rows = run("feed")
            assert len(rows) == 1 and "修订版2" in rows[0]["content"]
            state["slow"] = True
            closing = run("collect", closing=True)
            assert closing["failed_sources"] >= 1
            from contextlib import closing as close_db
            with close_db(sqlite3.connect(cwd / "data/runtime/seu-pulse.db")) as db:
                assert db.execute("SELECT count(*) FROM runs WHERE finished_at IS NULL").fetchone()[0] == 0
                assert db.execute("SELECT count(*) FROM revisions").fetchone()[0] == 1
        finally:
            release.set()
            server.shutdown()


def verify(archive, edition):
    with tempfile.TemporaryDirectory(prefix="东大 临时验收 ") as tmp:
        with zipfile.ZipFile(archive) as z:
            z.extractall(tmp)
        cwd = Path(tmp) / ("SEU-Pulse-" + edition)
        plugin = cwd / "插件" / "seu-pulse"
        if edition == "full":
            assert "END OF TERMS AND CONDITIONS" in (cwd / "OCR-NOTICES.txt").read_text("utf8")
        for asset in ("main.js", "manifest.json", "styles.css"):
            assert (plugin / asset).read_bytes() == (Path(__file__).resolve().parents[1] / "plugins" / "obsidian" / asset).read_bytes()
        assert {f.name for f in plugin.iterdir()} == {"main.js", "manifest.json", "styles.css"}
        assert json.loads((plugin / "manifest.json").read_text("utf8"))["id"] == "seu-pulse"
        env = {k: os.environ[k] for k in ("SystemRoot", "TEMP", "TMP", "WINDIR") if k in os.environ}
        env.update(PATH=str(Path(env["SystemRoot"]) / "System32"), PYTHONPATH="Z:\\missing",
                   PYTHONHOME="Z:\\missing")
        command = [cwd / "runtime/python.exe", "-I", "-B", "-X", "utf8"]

        def run(op, **extra):
            raw = subprocess.check_output(
                command + ["-m", "seu_pulse.desktop"], cwd=cwd, env=env, timeout=45,
                input=(json.dumps({"op": op, **extra}) + "\n").encode())
            return json.loads(raw.decode("utf8"))

        # 模拟插件。发送请求后保持管道打开，直至子进程结束。
        with subprocess.Popen(command + ["-m", "seu_pulse.desktop"], cwd=cwd, env=env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
            child.stdin.write(b'{"op":"health","watch":true}\n')
            child.stdin.flush()
            try:
                assert child.wait(timeout=30) == 0
                info = json.loads(child.stdout.read().decode("utf8"))
            finally:
                if child.poll() is None:
                    child.kill()
        assert info == dict(protocol=1, python="3.11.18", ai=True, pdf=True, office=True,
                            ocr="ready" if edition == "full" else "absent"), info
        assert not (cwd / "data").exists()
        assert run("profile")["education"] == {}
        assert run("feed") == []
        assert len(run("scope")["sources"]) >= 8
        assert len(run("scope", scope={"internet": True, "search_url": "https://search.example.org"})["sources"]) >= 8
        assert run("next", modelConfig={"url":"https://model.example.org/v1","model":"test"},
                   modelKey="fixture") == {"processed": False}
        assert run("next") == {"processed": False}
        assert (cwd / "data/runtime/seu-pulse.db").is_file()
        subprocess.run(command + ["-c", CHECK, edition], cwd=cwd, env=env, timeout=60, check=True)
        env["NO_PROXY"] = "127.0.0.1"
        check_collection(cwd, run)
        # 从临时旧库导入修订过的通知，再用独立子进程读取并检查历史。
        from contextlib import closing
        env["LOCALAPPDATA"] = str(Path(tmp) / "本机 数据")
        key = "a" * 32
        assert json.loads((cwd / "seu-pulse.json").read_text("utf8"))["storage"] == 1
        assert run("prepareStorage", storageKey=key, previous=str(cwd)) == {
            "prepared": True, "notices": 1}
        db = Path(env["LOCALAPPDATA"]) / "SEU-Pulse" / key / "data/runtime/seu-pulse.db"
        assert db.is_file()
        with closing(sqlite3.connect(db)) as conn:
            assert conn.execute("SELECT count(*) FROM revisions").fetchone()[0] == 1
        rows = run("feed", storageKey=key)
        assert len(rows) == 1 and "修订版2" in rows[0]["content"]
        other = "b" * 32
        assert run("prepareStorage", storageKey=other)["notices"] == 0
        assert run("feed", storageKey=other) == []
        assert len(run("feed", storageKey=key)) == 1
        assert len(run("feed")) == 1
        print(edition, "OK", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("请勿关闭断言")
    for name in ("lite", "full"):
        verify(Path(sys.argv[1]) / f"SEU-Pulse-{name}-win-x64.zip", name)
