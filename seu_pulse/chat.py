"""Read-only DeepSeek chat. Apply only explicitly confirmed, bounded profile changes."""

import hashlib
import json
import os
import tempfile
from pathlib import Path

from .profile import PROFILE_PATH

EDUCATION = {"university", "college", "major", "grade", "degree", "enrollment_year"}
BANDS = ("highest", "high", "medium")
LABELS = {
    "highest": "极高",
    "high": "高",
    "medium": "一般",
    "university": "学校",
    "college": "学院",
    "major": "专业",
    "grade": "年级",
    "degree": "学历",
    "enrollment_year": "入学年份",
    "goals": "个人目标",
    "preferences": "长期偏好",
    "exclusions": "屏蔽词",
    "registered_projects": "已报名项目",
}


def term(value):
    if (
        not isinstance(value, str)
        or not 0 < len(value.strip()) <= 60
        or not value.isprintable()
    ):
        raise ValueError("无效画像值")
    return value.strip()


def apply(data, change):
    key = change["key"]
    value = term(change["value"])
    if key in EDUCATION and set(change) == {"key", "value"}:
        if key == "enrollment_year":
            if not value.isdecimal() or not 1900 <= int(value) <= 2200:
                raise ValueError("无效年份")
            value = int(value)
        before = data["education"].get(key, "未设置")
        data["education"][key] = value
        return f"{LABELS[key]} · {before} → {value}"
    if key in BANDS and set(change) == {"key", "group", "value", "op"}:
        group = term(change["group"])
        words = data[key].get(group, [])
        label = LABELS[key] + " / " + group
        if change["op"] == "move":
            old = [b for b in BANDS if group in data[b] and b != key]
            if len(old) != 1 or group in data[key] or value != group:
                raise ValueError("无法移动该分组")
            data[key][group] = data[old[0]].pop(group)
            return f"{group}（整组） · {LABELS[old[0]]} → {LABELS[key]}"
        if change["op"] == "add":
            data[key][group] = words
    elif key in ("exclusions", "registered_projects", "goals", "preferences") and set(
        change
    ) == {
        "key",
        "value",
        "op",
    }:
        words = data.setdefault(key, [])
        label = LABELS[key]
    else:
        raise ValueError("不支持的画像字段")
    if change["op"] == "add" and value not in words:
        words.append(value)
        return f"{label} · 添加「{value}」"
    if change["op"] == "remove" and value in words:
        words.remove(value)
        return f"{label} · 移除「{value}」"
    raise ValueError("无可应用的变更")


QUESTIONS = {
    "education": "你在哪所大学、学院就读？可以告诉我专业、学历、入学年份和当前年级，只答愿意分享的部分。",
    "goals": "接下来一年，你最希望通过学校通知获得哪些机会或完成哪些目标？",
    "highest": "最值得优先提醒你的方向是什么？可以举几个具体项目、关键词或研究主题。",
    "high": "还有哪些值得重点看的次要方向？比如工程创新、讲座或资助。请说出自己的偏好。",
    "medium": "哪些活动想偶尔浏览？人文、实践、学分等均可，也可跳过。",
    "exclusions": "哪些通知你希望静默处理？请提供能在标题中出现的词，如喜报或回顾。",
    "registered_projects": "有没有已报名、需要跟踪名单或后续变更的项目？只需项目名，不要填学号。",
}


def interview(data):
    answered = set(data.get("skipped", []))
    for key in QUESTIONS:
        if data.get(key) and (
            key != "education" or all(data[key].get(k) for k in EDUCATION)
        ):
            answered.add(key)
    missing = [key for key in QUESTIONS if key not in answered]
    step = missing[0] if missing else None
    question = QUESTIONS.get(
        step, "画像访谈完成。可以让我按画像推荐通知，或继续补充兴趣。"
    )
    if step == "education" and data.get("education"):
        question = (
            "还可以补充"
            + "、".join(
                LABELS[k] for k in sorted(EDUCATION) if not data["education"].get(k)
            )
            + "。不想填写可以跳过。"
        )
    return {
        "step": step,
        "question": question,
        "completed": len(QUESTIONS) - len(missing),
        "total": len(QUESTIONS),
    }


def preferences(
    change=None, path=PROFILE_PATH, *, preview=False, revision=None, skip=None
):
    original = path.read_bytes() if path.exists() else b""
    version = hashlib.sha256(original).hexdigest()
    if revision is not None and version != revision:
        raise ValueError("画像已变更，请重新提出修改")
    data = (
        json.loads(original)
        if original
        else {
            "education": {},
            "goals": [],
            **{b: {} for b in BANDS},
            "exclusions": [],
            "registered_projects": [],
        }
    )
    if skip is not None:
        if skip != interview(data)["step"] or change is not None:
            raise ValueError("步骤已更新")
        data.setdefault("skipped", []).append(skip)
    if change is not None:
        changes = change if isinstance(change, list) else [change]
        if not 1 <= len(changes) <= 48 or any(not isinstance(c, dict) for c in changes):
            raise ValueError("修改数量无效")
        labels = [apply(data, c) for c in changes]
        if preview:
            return {"changes": changes, "labels": labels, "revision": version}
    if change is not None or skip is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(json.dumps(data, ensure_ascii=False, indent=2).encode())
        try:
            if original != (path.read_bytes() if path.exists() else b""):
                raise ValueError("画像已变更")
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return {
        **{k: data.get(k) for k in QUESTIONS},
        "preferences": data.get("preferences", []),
        "interview": interview(data),
    }


def answer(service, req):
    from .campus_agent import run

    return run(service, req)
