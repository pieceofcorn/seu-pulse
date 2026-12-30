"""仅用于本机便携版。每个笔记库使用独立的数据目录。"""
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import tempfile
from contextlib import closing


def location(key):
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError("数据目录编号无效")
    base = Path(os.environ["LOCALAPPDATA"])
    if not base.is_absolute():
        raise ValueError("本机数据目录不可用")
    return base / "SEU-Pulse" / key


def check_plain(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024:
        raise ValueError("不接受链接目录或文件")


def prepare(key, previous=None):
    """在新目录验证副本后一次性切换。绝不覆盖已有数据。"""
    target = location(key)
    if target.exists():
        raise FileExistsError("目标数据已存在")
    target.parent.mkdir(parents=True, exist_ok=True)
    check_plain(target.parent)
    stage = Path(tempfile.mkdtemp(prefix="import-", dir=target.parent))
    try:
        dst = stage / "data/runtime"
        dst.mkdir(parents=True)
        count = 0
        if not previous:
            from .storage import Storage
            Storage(dst / "seu-pulse.db").connection.close()
        if previous:
            root = Path(previous)
            if not root.is_absolute() or (os.name == "nt" and not re.fullmatch("[A-Za-z]:", root.drive)):
                raise ValueError("请选择本地旧版目录")
            src = root / "data/runtime"
            for folder in (root, root / "data", src):
                check_plain(folder)
            db = src / "seu-pulse.db"
            check_plain(db)
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=3)) as old, \
                    closing(sqlite3.connect(dst / db.name)) as copy:
                old.backup(copy)
                if copy.execute("PRAGMA quick_check").fetchone()[0] != "ok" or copy.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("旧库校验未通过")
                count = copy.execute("SELECT count(*) FROM notices").fetchone()[0]
                for table in ("sources", "inbox", "source_runs", "user_state", "runs", "revisions"):
                    copy.execute(f"SELECT * FROM {table} LIMIT 0")
            for name in ("profile.json", "recommendations.json"):
                file = src / name
                if file.exists():
                    check_plain(file)
                    raw = file.read_bytes()
                    if not isinstance(json.loads(raw), dict):
                        raise ValueError("旧版配置损坏")
                    (dst / name).write_bytes(raw)
        (stage / "ready").write_text("1", encoding="ascii")
        stage.rename(target)
        return {"prepared": True, "notices": count}
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def activate(key):
    path = location(key)
    for folder in (path.parent, path, path / "data", path / "data/runtime"):
        check_plain(folder)
    if (path / "ready").read_text(encoding="ascii") != "1":
        raise ValueError("数据目录未就绪")
    check_plain(path / "data/runtime/seu-pulse.db")
    os.chdir(path)
    return path / "data/runtime/seu-pulse.db"
