from datetime import datetime
from email.message import Message
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch
from seu_pulse.campus_agent import Turn
from seu_pulse.profile import expired
from seu_pulse.public_web import public_ip, normalize, SourceError
from seu_pulse.recommend import review, apply_review


class Assistant(TestCase):
    def test_last_event(self):
        def done(*nodes):
            return expired(
                [{"time_nodes": [dict(name=n, time=dict(value=v)) for n, v in nodes]}],
                datetime.fromisoformat("2026-12-26T12:00:00+08:00"),
            )

        old = ("申请截止", "2026-12-25")
        self.assertFalse(done(old, ("活动结束", "2026-12-26")))
        self.assertTrue(done(old, ("活动结束", "2026-12-26T04:00:00Z")))
        self.assertFalse(done(("发布时间", "2025-01-01"), ("申请开始", "2026-01-01")))
        self.assertTrue(done(old, ("审核截止", "2026-12-24")))
        self.assertFalse(done(old, ("活动时间", "2027-01-01")))

    def test_permissions(self):
        question = Turn(MagicMock(), {"question": "毕业以后奖学金还会发放吗"})
        self.assertFalse(question.interview)
        self.assertFalse(question.permitted("read_profile"))
        self.assertFalse(
            Turn(MagicMock(), {"question": "这次只查奖学金发放机制"}).interview
        )
        memory = Turn(MagicMock(), {"question": "以后我只想收到人文讲座"})
        self.assertTrue(memory.permitted("propose_profile"))
        self.assertFalse(memory.permitted("search_official"))
        with self.assertRaises(ValueError):
            normalize("https://user:pass@example.org/")
        with patch(
            "socket.getaddrinfo", return_value=[(0, 0, 0, 0, ("127.0.0.1", 80))]
        ):
            with self.assertRaises(ValueError):
                public_ip("example.org", 80)

    @patch("seu_pulse.public_web.time.sleep")
    @patch("seu_pulse.public_web.request")
    def test_web(self, get, sleep):
        t = Turn(
            MagicMock(),
            {"question": "总结网页", "approvedPages": ["https://example.org/"]},
        )
        self.assertFalse(t.permitted("propose_profile"))
        self.assertTrue(t.permitted("read_webpage"))
        h = Message()
        h["Content-Type"] = "text/html; charset=utf-8"
        get.side_effect = [
            (404, h, b""),
            (
                200,
                h,
                b'<main>Faculty<a href="/cv">CV</a><a href="https://other.org/">other</a></main>',
            ),
            (302, {"location": "https://other.org/"}, b""),
        ]
        with self.assertRaises(ValueError):
            t.web.read("https://other.org")
        data = t.web.read(next(iter(t.web.allowed)))
        self.assertEqual(len(data["links"]), 1)
        with self.assertRaises(SourceError):
            t.web.read(data["links"][0]["ref"])
        self.assertEqual(get.call_count, 3)

    def test_review(self):
        t = Turn(MagicMock(), {"question": "科研"})
        row = dict(
            source=next(iter(t.lib.sources)),
            id="n",
            version="1",
            content="LLM",
            important=False,
            level="L2",
            matches=[],
            handling="pending",
            gaps=[],
            published="2026-12-26",
        )
        p = {"goals": ["科研"]}
        with TemporaryDirectory() as d:
            path = Path(d) / "review.json"

            def run(req):
                return review(MagicMock(), [row], p, req, path, MagicMock())

            with self.assertRaises(ValueError):
                run({})
            with patch(
                "seu_pulse.recommend.classify",
                return_value=[dict(i=0, important=True, reason="提供科研岗位")],
            ) as model:
                run({"confirmed": True})
                run({"confirmed": True})
                model.assert_called_once()
            apply_review([row], {"goals": []}, {}, path)
            self.assertFalse(row["important"])
            row["expired"] = True
            apply_review([row], p, {}, path)
            self.assertFalse(row["important"])
            row["expired"] = False
            apply_review([row], p, {}, path)
            self.assertTrue(row["important"])
            row["version"] = "2"
            with patch(
                "seu_pulse.recommend.classify",
                return_value=[dict(i=0, important=False, reason="大一不符合")],
            ):
                run({"confirmed": True})
            apply_review([row], p, {}, path)
            self.assertTrue(row["important"])
            self.assertIn("待核实", row["matches"][-1])

    def test_discovery_and_attachment_privileges(self):
        t = Turn(MagicMock(), {"question": "找导师", "scope": {"discover": True}})
        h = Message()
        h["Content-Type"] = "text/html; charset=utf-8"
        html = '<meta charset="utf-8"><a href="https://cs.seu.edu.cn/a/">测试老师</a><a href="https://outside.org/">测试老师</a>'
        with patch.object(t.web, "get", side_effect=lambda u: (u, h, html.encode())):
            hits = t.execute("search_web", {"terms": ["测试老师"]})
        self.assertEqual([x["url"] for x in hits], ["https://cs.seu.edu.cn/a/"])
        self.assertFalse(t.lib.read)
        t.lib.scope.online = False
        self.assertFalse(t.permitted("search_web"))
        self.assertFalse(t.permitted("read_webpage"))

    def test_office(self):
        from io import BytesIO
        from zipfile import ZipFile
        from seu_pulse.attachments import office

        for name, body in [
            ("word/document.xml", "<p><t>研究计划</t></p>"),
            ("ppt/slides/slide1.xml", "<p><t>研究计划</t></p>"),
            ("xl/worksheets/sheet1.xml", "<row><c r='A1' t='s'><v>0</v></c></row>"),
        ]:
            f = BytesIO()
            with ZipFile(f, "w") as z:
                z.writestr(name, body)
                if name.startswith("xl/"):
                    z.writestr("xl/workbook.xml", "<workbook/>")
                    z.writestr("xl/sharedStrings.xml", "<si><t>研究计划</t></si>")
            self.assertIn("研究计划", office(f.getvalue())["pages"][0]["text"])

    def test_attachment_memory(self):
        from seu_pulse.knowledge import Library

        with TemporaryDirectory() as d:
            http = MagicMock()
            http.get.side_effect = [
                b'<div class="wp_articlecontent"><div pdfsrc="/_upload/f.pdf"></div><a href="/form.docx">form</a><a href="https://other.org/form.xlsx">bad</a></div>',
                b"%PDF-test",
            ]
            lib = Library(MagicMock(), Path(d), http, scope={"cache": False})
            ref = lib.add(
                "test",
                "https://xsc.seu.edu.cn/2025/1230/c65009a550348/page.htm",
                source="policy",
            )
            t = Turn(MagicMock(), {"question": "阅读附件"}, lib)
            t.refs.add(ref)
            with patch.object(
                lib,
                "pdf",
                return_value={
                    "truncated": False,
                    "pages": [{"method": "OCR", "text": "classified-test", "page": 1}],
                },
            ):
                result = t.execute("read_document", {"ref": ref})
            self.assertEqual(len(result["attachments"]), 2)
            self.assertTrue(result["attachments"][0]["already_read"])
            for file in Path(d).rglob("*"):
                if file.is_file():
                    self.assertNotIn(b"%PDF-test", file.read_bytes())
                    self.assertNotIn(b"classified-test", file.read_bytes())

    def test_department_directory(self):
        t = Turn(MagicMock(), {"question": "计软智主页", "scope": {"discover": True}})
        h = Message()
        h["Content-Type"] = "text/html; charset=utf-8"
        html = '<meta charset="utf-8"><a href="http://cs.seu.edu.cn">计算机科学与工程学院</a><a href="https://outside.org/">软件学院</a>'
        with patch.object(t.web, "get", side_effect=lambda u: (u, h, html.encode())):
            hits = t.execute("search_web", {"terms": ["计软智"]})
        self.assertEqual([x["url"] for x in hits], ["https://cs.seu.edu.cn/"])
        self.assertTrue(
            Turn(MagicMock(), {"question": "查网址"}).permitted("search_web")
        )

    def test_external_homepage_is_visible_but_not_granted(self):
        url = "https://cs.seu.edu.cn/example/main.htm"
        turn = Turn(MagicMock(), {"question": "老师个人主页", "approvedPages": [url]})
        ref = next(iter(turn.web.allowed))
        headers = Message()
        headers["Content-Type"] = "text/html"
        html = ('<meta charset="utf-8">' + '<a href="/menu">导航</a>' * 80
                + '<a href="https://example.github.io/"><b>个人主页</b></a>'
                + '<a href="https://example.org/?token=abc">个人主页</a>'
                + '<a href="javascript:void(0)">个人主页</a>'
                + '<a href="https://example.net/">其他链接</a>')
        with patch.object(turn.web, "get", return_value=(url, headers, html.encode())) as get:
            doc = turn.execute("read_webpage", {"ref":ref})
            site = doc["external_homepages"]
            self.assertEqual([x["url"] for x in site], ["https://example.github.io/"])
            self.assertNotIn(site[0]["url"], turn.web.allowed.values())
            self.assertEqual(turn.finish("介绍")["sources"][0]["external_homepages"], site)
            get.assert_called_once_with(url)

    def test_university_access(self):
        t = Turn(MagicMock(), {"question": "查建筑学院"})
        self.assertTrue(t.permitted("search_web"))
        self.assertFalse(
            Turn(
                MagicMock(), {"question": "查建筑学院", "scope": {"discover": False}}
            ).permitted("search_web")
        )
        self.assertFalse(
            Turn(
                MagicMock(), {"question": "查建筑学院", "scope": {"online": False}}
            ).permitted("search_web")
        )
        h = Message()
        h["Content-Type"] = "text/html; charset=utf-8"
        raw = '<meta charset="utf-8"><a href="http://power.seu.edu.cn/main.htm">能源与环境学院</a><a href="https://math.seu.edu.cn/">数学学院</a><a href="https://fake.seu.edu.cn.example.org">历史学院</a>'
        with patch.object(t.web, "get", side_effect=lambda u: (u, h, raw.encode())):
            hits = t.execute(
                "search_web", {"terms": ["能源与环境学院", "数学学院", "历史学院"]}
            )
        self.assertEqual(
            {x["url"] for x in hits},
            {"https://power.seu.edu.cn/main.htm", "https://math.seu.edu.cn/"},
        )

    def test_individual_profiles(self):
        from tests.test_profile import row, PROFILE

        for degree in ("本科生", "硕士研究生", "博士生"):
            profile = dict(
                PROFILE,
                education={"degree": degree},
                highest={"建筑": ["建筑设计"]},
                high={},
                medium={},
            )
            self.assertTrue(row("建筑设计研讨会", profile=profile)["important"])
            self.assertFalse(row("计算机竞赛", profile=profile)["important"])
            self.assertEqual(
                row("建筑设计研讨会", "仅限博士生报名", profile=profile)["important"],
                degree == "博士生",
            )
            self.assertTrue(
                row("建筑设计研讨会", "仅限本科生或博士生报名", profile=profile)[
                    "important"
                ]
            )

    def test_stop_includes_evidence(self):
        t = Turn(MagicMock(), {"question": "奖学金政策"})
        ref = t.lib.add(
            "政策", "https://example.org", text="提交申请", kind="通知正文", fetched=1
        )
        t.lib.open(ref)
        result = t.stopped("本轮已调用 16 次工具。")
        self.assertIn("16 次工具", result["answer"])
        self.assertIn("提交申请", result["answer"])
        self.assertNotIn(ref, result["answer"])
