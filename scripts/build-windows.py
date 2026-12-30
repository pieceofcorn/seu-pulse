"""在 Windows x64 构建便携后端。只从受信任的独立 CPython 和锁定的 wheel 取件。"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
MODULES = """__init__ __main__ agent_tools analysis_models attachments campus_agent
chat cli collectors config desktop information_agent knowledge model_client model_settings models portable exchange
profile public_web recommend service storage webpages""".split()


def digest(path):
    with path.open("rb") as stream:
        return sha256(stream.read()).hexdigest()


def inventory(folder):
    private = {str(Path.home()), str(ROOT), os.environ.get("USERPROFILE", "")}
    needles = [v.encode() for x in private if len(x) > 4 for v in (x, x.replace("\\", "/"))]
    for path in sorted(folder.rglob("*")):
        if path.is_symlink():
            raise ValueError(path.name)
        if not path.is_file():
            continue
        rel = path.relative_to(folder)
        if (path.suffix.lower() in {".db", ".log", ".pyc", ".sqlite", ".sqlite3", ".key", ".pth"}
                or path.name.lower().startswith(".env")
                or path.name in {"profile.json", "data.json", "direct_url.json", "recommendations.json"}
                or rel.parts[0] == "data"
                or path.suffix.lower() == ".exe" and rel.as_posix() != "runtime/python.exe"):
            raise ValueError(str(rel))
        data = path.read_bytes()
        if any(n in data for n in needles) or re.search(rb"(?<![\w-])sk-[A-Za-z0-9_-]{24,}", data):
            raise ValueError("疑似本地信息 " + str(rel))
        yield path


def build(opts, edition):
    base = opts.python.resolve().parent
    label = "SEU-Pulse-" + edition
    lock = ROOT / "scripts" / ("windows-" + edition + ".lock")
    archive = opts.out / (label + "-win-x64.zip")
    if archive.exists():
        raise FileExistsError("请选用新的构建输出目录")
    with tempfile.TemporaryDirectory(dir=opts.out) as tmp:
        folder = Path(tmp) / label
        rt = folder / "runtime"
        rt.mkdir(parents=True)
        for name in ("python.exe", "python3.dll", "python311.dll", "vcruntime140.dll",
                     "vcruntime140_1.dll", "LICENSE.txt", "BUILD"):
            shutil.copyfile(base / name, rt / name)
        shutil.copytree(base / "DLLs", rt / "DLLs", ignore=shutil.ignore_patterns(
            "_test*", "_ctypes_test*", "_tkinter*", "tk86*", "tcl86*"))
        shutil.copytree(base / "Lib", rt / "Lib", ignore=shutil.ignore_patterns(
            "__pycache__", "site-packages", "ensurepip", "idlelib", "tkinter", "turtledemo",
            "*.pyc", "venv"))
        # 不启用 site，忽略系统包、用户目录、PYTHONPATH 和工作目录。
        (rt / "python311._pth").write_text("Lib\nDLLs\npackages\napp\n", encoding="ascii")
        wheels = Path(tmp) / "wheels"
        subprocess.run([str(opts.uv), "pip", "install", "--no-config", "--quiet",
                        *(["--offline"] if opts.offline else []), "--python", str(opts.python),
                        "--target", str(wheels), "--link-mode", "copy", "--only-binary", ":all:",
                        "--require-hashes", "-r", str(lock)], check=True)
        for item in wheels.iterdir():
            if item.name not in {"bin", ".lock", "Scripts", "__pycache__"}:
                (rt / "packages").mkdir(exist_ok=True)
                item.rename(rt / "packages" / item.name)
        if edition == "full":
            # RapidOCR 的 wheel 仅声明 Apache-2.0，复用锁定依赖附带的完整授权文本。
            license_text = next((rt / "packages").glob("flatbuffers-*.dist-info/**/LICENSE")).read_text("utf8")
            if "Apache License" not in license_text or "END OF TERMS AND CONDITIONS" not in license_text:
                raise ValueError("缺少 Apache-2.0 授权文本")
            (folder / "OCR-NOTICES.txt").write_text(
                "RapidOCR (rapidocr-onnxruntime) https://github.com/RapidAI/RapidOCR\n"
                "PP-OCR models https://github.com/PaddlePaddle/PaddleOCR\n"
                "Apache-2.0\n\n" + license_text, encoding="utf8")
        app = rt / "app" / "seu_pulse"
        app.mkdir(parents=True)
        for module in MODULES:
            shutil.copyfile(ROOT / "seu_pulse" / (module + ".py"), app / (module + ".py"))
        for name in ("LICENSE", "config.toml"):
            shutil.copyfile(ROOT / name, folder / name)
        shutil.copyfile(lock, folder / "dependencies.txt")
        info = dict(protocol=1, storage=1, edition=edition, python="3.11.18",
                    build=(base / "BUILD").read_text().strip(), executable_sha256=digest(rt / "python.exe"),
                    lock_sha256=digest(lock))
        (folder / "seu-pulse.json").write_text(json.dumps(info, indent=2), encoding="utf8")
        shutil.copyfile(ROOT / "docs" / "installation.md", folder / "使用说明.md")
        plugin = folder / "插件" / "seu-pulse"
        plugin.mkdir(parents=True)
        for filename in ("main.js", "manifest.json", "styles.css"):
            shutil.copyfile(ROOT / "plugins" / "obsidian" / filename, plugin / filename)
        health = subprocess.run([rt / "python.exe", "-I", "-B", "-X", "utf8", "-m",
                                 "seu_pulse.desktop"], cwd=folder, input=b'{"op":"health"}\n',
                                stdout=subprocess.PIPE, check=True, timeout=45)
        result = json.loads(health.stdout)
        expected = dict(protocol=1, python="3.11.18", ai=True, pdf=True, office=True,
                        ocr="ready" if edition == "full" else "absent")
        if result != expected or (folder / "data").exists():
            raise ValueError(result)
        staged = Path(tmp) / archive.name
        with ZipFile(staged, "w", ZIP_DEFLATED, compresslevel=6) as out:
            for path in inventory(folder):
                out.write(path, path.relative_to(tmp))
        with ZipFile(staged) as z:
            if z.testzip() is not None:
                raise ValueError("ZIP 校验失败")
        staged.rename(archive)
        print(archive.name, archive.stat().st_size, digest(archive), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--python", type=Path, required=True, help="独立 Windows CPython 3.11.18 x64 的 python.exe")
    parser.add_argument("--uv", type=Path, required=True)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    for edition in ("lite", "full"):
        build(args, edition)
