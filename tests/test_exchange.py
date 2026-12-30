import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch
from seu_pulse.knowledge import Library
from seu_pulse.config import SourceConfig
from seu_pulse.campus_agent import Turn

QUESTION = "汇总2026年暑期的所有国际交流项目，排除超过一个月的项目，并告诉我校内啥时候截止报名"
FIRST = """<a href="/2026/1220/c1a1/page.htm">2027年暑期交流</a>
<a href="https://other.example/gjjl/list2.htm">下一页</a>
<a href="/gjjl/list2.htm">下一页</a>"""
SECOND = """<a href="/2026/0413/c1a2/page.htm">2026年暑期项目报名通知</a>
<a href="/2026/0413/c1a3/page.htm">公示2026年暑期项目名单</a>"""
ARTICLE = """<div class="wp_articlecontent">7月27日至8月9日。
4月22日前，校内申请。4月24日学院审核。外方报名5月1日。</div>"""


def answer(text):
    return NS(choices=[NS(message=NS(content=text, tool_calls=[]))])


class Exchange(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        service = MagicMock()
        service.config.sources = [SourceConfig("jwc-international", "交流", "webplus",
                                                "https://jwc.seu.edu.cn/gjjl/list.psp")]
        self.http = MagicMock()
        self.http.get.side_effect = [x.encode() for x in (FIRST, SECOND, ARTICLE)]
        self.lib = Library(service, Path(temp.name), self.http)
        self.turn = Turn(service, {"question": QUESTION}, self.lib)

    def test_archive_and_deadline(self):
        model = MagicMock(side_effect=[answer("校内截止5月1日 [1]"), answer("校内截止4月22日前 [1]")])
        result = self.turn.loop(model)
        self.assertEqual(model.call_count, 2)
        self.assertIn("4月22日", result["answer"])
        self.assertIn("2 页", result["answer"])
        self.assertEqual(len(result["sources"]), 1)
        self.assertEqual(self.http.get.call_args_list[1].args[0], "https://jwc.seu.edu.cn/gjjl/list2.psp")
        self.assertEqual(self.http.get.call_count, 3)
        self.assertIn("原文不符", model.call_args.kwargs["messages"][-1]["content"])

    def test_scope(self):
        self.lib.scope.online = False
        self.turn.loop(lambda **kw: answer("没有材料"))
        self.http.get.assert_not_called()

    def test_failed_page_keeps_results(self):
        self.http.get.side_effect = [(FIRST + SECOND).encode(), OSError(), ARTICLE.encode()]
        result = self.turn.loop(lambda **kw: answer("4月22日前 [1]"))
        self.assertIn("第2页读取失败", result["answer"])
        self.assertEqual(len(result["sources"]), 1)

    def test_absolute_pdf_and_blank_page(self):
        self.http.get.side_effect = [
            b'<div class="wp_articlecontent"><a href="https://jwc.seu.edu.cn/_upload/table.pdf?v=2">table.pdf</a></div>',
            b"%PDF-test"]
        ref = self.lib.add("汇总表", "https://jwc.seu.edu.cn/2026/1112/c1a1/page.htm", source="jwc-international")
        self.turn.refs.add(ref)
        with patch.object(self.turn.web, "read", side_effect=OSError()), patch.object(self.lib, "pdf", return_value={"truncated":False,
                          "pages":[{"page":1,"text":"  ","method":"PDF"}]}):
            doc = self.turn.execute("read_document", {"ref":ref})
        self.assertFalse(doc["attachments"][0]["already_read"])
        self.assertEqual(doc["pages"], [])
        self.assertFalse(self.turn.evidence(self.lib.read[ref]))

    def test_cached_pdf_recovery(self):
        ref = self.lib.add("年度汇总表", "https://jwc.seu.edu.cn/2026/1112/c1a1/page.htm",
                           origin="jwc-international", attachments=["https://jwc.seu.edu.cn/_upload/old.pdf"],
                           pages=[{"page":0, "method":"网页", "text":"表格.pdf"}])
        self.turn.refs.add(ref)
        pages = [{"page":i, "text":"报名时间仅供参考", "method":"PDF"} for i in range(1,6)]
        with patch.object(self.turn.web, "get", return_value=("https://jwc.seu.edu.cn/_upload/old.pdf", {}, b"%PDF-test")), patch.object(self.lib, "pdf", return_value={"truncated":False, "pages":pages}):
            doc = json.loads(self.turn.observe("read_document", json.dumps({"ref":ref})))
        self.assertEqual(len(doc["attachment_content"]["pages"]), 5)
        self.assertEqual(doc["attachment_content"]["cite"], "[2]")
        self.assertTrue(self.turn.trace[-1]["ok"])

    def test_calendar_month_and_multiple_sessions(self):
        from seu_pulse.exchange import periods
        values = periods([{"text":"7月27日 –2026年8月9日，7月1日至31日，7月1日到8月1日"}], 2026)
        self.assertEqual([v["含首尾天数"] for v in values], [14,31,32])
        self.assertEqual([v["超过一个自然月"] for v in values], [False,False,True])

    def test_campus_referrals_require_discovery(self):
        from email.message import Message
        html = ('<a href="https://ee.seu.edu.cn/notice.htm">2026暑期交流项目</a>'
                '<a href="https://other.example/notice.htm">2026暑期外部项目</a>').encode()
        self.http.get.side_effect = [html]
        headers = Message()
        headers["Content-Type"] = "text/html"
        with patch.object(self.turn.web, "get", return_value=(
                "https://ee.seu.edu.cn/notice.htm", headers, ARTICLE.encode())) as get:
            result = self.turn.loop(lambda **kw: answer("校内截止4月22日前 [1]"))
        self.assertEqual(get.call_count, 1)
        self.assertIn("外部项目", result["answer"])
        self.assertEqual(len(result["sources"]), 1)
        self.lib.scope.discover = False
        turn = Turn(None, {"question":QUESTION}, self.lib)
        with patch.object(turn.web, "get") as get:
            turn.loop(lambda **kw: answer("无"))
            get.assert_not_called()

    def test_large_result_is_valid_json_and_omitted_pages_are_not_evidence(self):
        ref = self.lib.add("长文", "https://jwc.seu.edu.cn/2026/1112/c1a1/page.htm",
                           pages=[{"page":i,"method":"PDF","text":"暑期项目"*650} for i in range(1,16)])
        self.turn.refs.add(ref)
        result = json.loads(self.turn.observe("read_document",json.dumps({"ref":ref})))
        self.assertTrue(result["truncated"])
        self.assertEqual(self.lib.read[ref]["shown"],result["pages"])
