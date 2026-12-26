import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from seu_pulse.config import Config
from seu_pulse.desktop import LOCAL, dispatch
from seu_pulse.models import CollectedNotice, convert_notice
from seu_pulse.profile import consolidate, decide, facts_from, local_nodes, project
from seu_pulse.service import PulseService

from .test_models_storage import SOURCE

NOW = datetime(2030, 5, 1, 10, tzinfo=LOCAL)
PROFILE = {
    "education": {"enrollment_year": 2028},
    "highest": {"研究": ["SRTP", "AI", "科研"]},
    "high": {"交流": ["交换项目"]},
    "medium": {"人文": ["哲学", "讲座"]},
    "exclusions": ["喜报", "娱乐晚会", "活动回顾"],
    "registered_projects": [],
}


def row(title="哲学讲座", body="欢迎参加", hours=None, profile=PROFILE, previous=None):
    value = dict(
        id="a",
        title=title,
        content=body,
        status="valid",
        body=bool(body),
        matches=[],
        source="s",
        first_seen="1",
        revision_count=0,
        url="https://example.org",
        handling="pending",
        matters=[],
    )
    if hours is not None:
        value["matters"] = [
            {
                "time_nodes": [
                    {
                        "name": "预约截止",
                        "time": {
                            "value": (NOW + timedelta(hours=hours)).isoformat(),
                            "state": "known",
                        },
                    }
                ]
            }
        ]
    return decide(value, profile, NOW, previous)


class PolicyTests(unittest.TestCase):
    def test_independent_axes(self):
        r = row("AI科研项目申报指南", "邀请本科生申报，导师审核")
        self.assertEqual(len(r["facets"]), 6)
        self.assertIn("本科生", r["facets"]["参与属性"])
        self.assertIn("申报指南", r["facets"]["文档体裁"])
        self.assertEqual(r["level"], "L1")

    def test_urgency(self):
        for hours, expected in [
            (0, "未知"),
            (24, "极高"),
            (25, "高"),
            (72, "高"),
            (73, "中"),
            (168, "中"),
            (169, "低"),
        ]:
            r = row(hours=hours)
            self.assertEqual(r["urgency"], expected)
            self.assertEqual(r["importance"], "中")
            self.assertEqual(r["level"], "L0" if hours == 24 else "L2")

    def test_exclusion(self):
        for title in ["AI竞赛喜报", "科研活动回顾", "娱乐晚会"]:
            self.assertEqual(row(title, hours=2)["level"], "L3")
        self.assertEqual(row("音乐娱乐晚会", None)["decision"], "待核实")

    def test_humanities(self):
        self.assertEqual(row()["level"], "L2")
        self.assertEqual(row("AI讲座取消通知")["level"], "L0")

    def test_result(self):
        self.assertEqual(row("科研项目录取名单")["decision"], "待核实")
        self.assertEqual(row("科研获奖公示", "请补交证明")["level"], "L1")
        self.assertEqual(
            row("科研录取名单", profile=dict(PROFILE, registered_projects=["科研"]))[
                "level"
            ],
            "L1",
        )

    def test_grade(self):
        self.assertEqual(row("交换项目", "仅限2027级本科生报名")["level"], "L3")
        self.assertEqual(row("交换项目", "申请条件见附件")["decision"], "待核实")
        self.assertIn("匹配", row("交换项目", "仅限2028级本科生报名")["eligibility"])

    def test_credits(self):
        for label, raw in [
            ("SRTP学分", "课外研学认定"),
            ("文化素质学分", "文化素质教育学分"),
            ("第二课堂学分", "第二课堂学分"),
        ]:
            self.assertEqual(list(facts_from(raw)), [label])
        self.assertFalse(facts_from("讲座可得1学分"))

    def test_project(self):
        self.assertEqual(
            project("关于2030年度校院级SRTP项目申报通知"),
            project("2030年度校院级SRTP项目补充通知"),
        )
        self.assertNotEqual(project("2030年度SRTP"), project("2031年度SRTP"))

    def test_enriching_old_announcement_is_not_a_new_change(self):
        title="讲座时间调整公告"
        r=row(title, "新补入的官网摘要", previous={"title":title,"content":None})
        self.assertFalse(r["alerts"])
        self.assertNotEqual(r["level"],"L0")

    def test_change(self):
        r = row(
            body="地点：乙教室",
            previous={"title": "哲学讲座", "content": "地点：甲教室"},
        )
        self.assertEqual(r["level"], "L0")

    def test_conflict(self):
        a = row(hours=1)
        b = dict(row(body="另一来源", hours=2), source="other", id="b")
        self.assertTrue(
            all(
                r["decision"] == "待核实" and not r["alerts"]
                for r in consolidate([a, b])
            )
        )

    def test_dedup(self):
        self.assertEqual(len(consolidate([row(), dict(row(), id="b")])), 1)

    def test_dates(self):
        self.assertFalse(local_nodes("申请截止5月1日"))
        self.assertEqual(
            [
                n["name"]
                for n in local_nodes("申请截止2030年5月1日；学院审核截止2030年5月2日")
            ],
            ["申请截止", "学院审核截止"],
        )

    def test_lifecycle(self):
        with (
            TemporaryDirectory() as t,
            PulseService(
                Config(Path(t) / "data.db", "http://localhost", (SOURCE,))
            ) as s,
            patch(
                "seu_pulse.desktop.load_profile",
                return_value=dict(PROFILE, registered_projects=[]),
            ),
            patch("seu_pulse.desktop.utcnow", return_value=NOW),
        ):
            for room in ("甲", "乙", "乙"):
                i, n = convert_notice(
                    CollectedNotice(
                        "哲学讲座", url="https://example.org/1", content="地点：" + room
                    ),
                    SOURCE.id,
                    "活动",
                    NOW,
                )
                with s.storage.connection:
                    s.storage.upsert(i, n)
                if room == "甲":
                    dispatch(s, dict(op="ignored", id=n.id))
            r = dispatch(s, dict(op="feed"))[0]
            self.assertEqual(r["revision_count"], 1)
            self.assertEqual(r["handling"], "ignored")
            self.assertEqual(len(dispatch(s, dict(op="alerts"))), 1)
            self.assertEqual(dispatch(s, dict(op="alerts")), [])
