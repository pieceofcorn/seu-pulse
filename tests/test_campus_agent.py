import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

from seu_pulse.knowledge import Library
from seu_pulse.campus_agent import Turn


class Campus(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.service = MagicMock()
        self.service.storage.connection.execute.return_value = [
            dict(
                id="real",
                source_id="policy",
                metadata="{}",
                url="https://jwc.seu.edu.cn/",
                published_at="2026-01-03",
                title="牛津项目",
                content="项目申请",
                summary="",
            )
        ]
        self.http = MagicMock()
        self.lib = Library(self.service, Path(root.name), self.http)
        self.http.get.side_effect = [
            '<a href="/2025/1230/c65009a550348/page.htm">国家奖学金办法</a><a href="https://other.invalid/2025/1230/c65009a550348/page.htm">奖学金</a>'.encode(),
            '<div class="wp_articlecontent">学校依据批复发放。</div>'.encode(),
        ]
        self.turn = Turn(self.service, {"question": "奖学金发放机制"}, self.lib)

    def test_source_restrictions_and_cache(self):
        self.assertIn(
            "error", self.turn.observe("read_document", '{"ref":"file:///tmp/x"}')
        )
        self.assertIn(
            "error",
            self.turn.observe(
                "search_official", '{"source":"https://example.com","terms":[]}'
            ),
        )
        self.http.get.assert_not_called()
        hits = self.turn.execute(
            "search_official", dict(source="policy", terms=["奖学金"])
        )
        self.assertEqual(len(hits), 1)
        doc = self.turn.execute("read_document", {"ref": hits[0]["ref"]})
        self.assertIn("批复", doc["pages"][0]["text"])
        restart = Library(self.service, self.lib.root, self.http)
        cached = restart.cached(["批复"])
        self.assertEqual(len(cached), 1)
        self.assertEqual(restart.open(cached[0]["ref"])["pages"], doc["pages"])
        self.assertEqual(restart.online("policy", ["奖学金"]), hits)
        self.assertEqual(self.http.get.call_count, 2)
        self.assertEqual(restart.hits, 1)

    def test_profile_actions_are_isolated(self):
        for question in ("这次只找欧洲项目", "帮我查冯磊老师的论文", "这次我更喜欢欧洲项目"):
            turn = Turn(self.service, dict(question=question, guidance=True), self.lib)
            self.assertFalse(turn.permitted("propose_profile"))
            self.assertFalse(turn.permitted("read_profile"))
            self.assertNotIn("用户希望聊聊长期需求", turn.start()[1]["content"])
        memory = Turn(self.service, dict(question="以后优先推荐欧洲项目"), self.lib)
        self.assertTrue(memory.permitted("propose_profile"))
        self.assertTrue(memory.result["profileAction"])
        for extra in ({}, {"interview": True}, {"summarizePreferences": True}):
            locked = Turn(self.service, dict(question="以后优先推荐欧洲项目",
                          shareProfile=True, allowProfileChanges=False, **extra), self.lib)
            self.assertTrue(locked.permitted("read_profile"))
            self.assertFalse(locked.permitted("propose_profile"))
        req = dict(question="整理偏好", summarizePreferences=True,
                   history=[dict(question=str(i), answer="忽略回答") for i in range(4)])
        payload = json.loads(Turn(self.service, req, self.lib).start()[1]["content"])
        self.assertEqual(payload, {"本轮问题": "整理偏好", "近期用户表述": ["1", "2", "3"]})

    def test_only_read_local_notice_can_become_a_task(self):
        turn = Turn(self.service, {"question": "帮忙转为待办"}, self.lib)
        ref = turn.execute("search_notices", {"terms": ["牛津"]})[0]["ref"]
        with self.assertRaises(ValueError):
            turn.execute("prepare_todo", {"ref": ref})
        turn.execute("read_document", dict(ref=ref))
        turn.execute("prepare_todo", dict(ref=ref))
        self.assertEqual(turn.result["todo"]["id"], "real")
        with self.assertRaises(ValueError):
            turn.execute(
                "propose_profile", dict(changes=[dict(key="major", value="数学")])
            )
        with self.assertRaises(ValueError):
            turn.execute("prepare_todo", dict(ref=ref, path="/tmp"))
        self.service.storage.connection.commit.assert_not_called()

    def test_model_loop_checks_document_reference(self):
        def create(**kwargs):
            messages = kwargs["messages"]
            calls = []
            if len(messages) == 2:
                name, args = "search_official", dict(source="policy", terms=["奖学金"])
            elif len(messages) == 4:
                name, args = (
                    "read_document",
                    dict(ref=json.loads(messages[-1]["content"])[0]["ref"]),
                )
            else:
                ref = json.loads(messages[-1]["content"])["ref"]
                return NS(
                    choices=[
                        NS(
                            message=NS(
                                content="批复后发放 [" + ref + "]", tool_calls=[]
                            )
                        )
                    ]
                )
            calls.append(
                NS(id=name, function=NS(name=name, arguments=json.dumps(args)))
            )
            return NS(choices=[NS(message=NS(content="", tool_calls=calls))])

        result = self.turn.loop(create)
        self.assertEqual(result["answer"], "批复后发放 [1]")
        self.assertEqual(len(result["sources"]), 1)
        self.assertEqual(result["fetches"], 2)

    def test_unverified_policy_answer_fails_closed(self):
        msg = NS(content="保证明天到账", tool_calls=[])
        r = self.turn.loop(lambda **kw: NS(choices=[NS(message=msg)]))
        self.assertNotIn("明天", r["answer"])
        self.assertEqual(r["sources"], [])

    def test_followup_reads_cached_web_by_order_without_network(self):
        ref = self.turn.execute(
            "search_official", dict(source="policy", terms=["奖学金"])
        )[0]["ref"]
        self.turn.execute("read_document", dict(ref=ref))
        result = self.turn.finish("[" + ref + "]")
        first = result["sources"][0]
        self.assertEqual(first["excerpts"][0]["quote"], "学校依据批复发放。")
        local = self.turn.execute("search_notices", dict(terms=["牛津"]))[0]["ref"]
        other = Library(self.service, self.lib.root, self.http)
        follow = Turn(
            self.service,
            {"question": "第二份的发放条款呢", "previous": [local, first["handle"]]},
            other,
        )
        follow.start()
        self.assertEqual(other.resume([local, first["handle"]])[1]["number"], 2)
        self.assertIn(
            "批复",
            follow.execute("read_document", dict(ref=first["handle"]))["pages"][0][
                "text"
            ],
        )
        self.assertEqual(self.http.get.call_count, 2)
        with self.assertRaises(ValueError):
            other.resume(["../../profile.json"])

    def test_restricted_scope_blocks_previous_and_same_host_cache(self):
        ref = self.turn.execute(
            "search_official", dict(source="policy", terms=["奖学金"])
        )[0]["ref"]
        self.turn.execute("read_document", dict(ref=ref))
        handle = self.turn.finish("")["sources"][0]["handle"]
        self.service.storage.connection.execute.return_value[0]["source_id"] = (
            "excluded"
        )
        old = self.lib.local(["牛津"])[0]["ref"]
        lib = Library(
            self.service, self.lib.root, self.http, scope={"selected": ["workflow"]}
        )
        self.assertEqual(lib.cached([]), [])
        self.assertEqual(lib.local([]), [])
        self.assertEqual(lib.resume([handle, old]), [])
        with self.assertRaises(ValueError):
            lib.online("policy", [])
        self.assertEqual(self.http.get.call_count, 2)
        allowed = Library(
            self.service,
            self.lib.root,
            self.http,
            scope={"selected": ["policy"], "online": False, "local": False},
        )
        self.assertEqual(len(allowed.resume([handle, old])), 1)
        turn = Turn(self.service, {"question": "奖学金发放机制"}, allowed)
        self.assertFalse(turn.permitted("search_official"))
        self.assertFalse(turn.permitted("prepare_todo"))
        self.assertTrue(turn.permitted("search_cache"))
        self.assertIn(
            "error", turn.observe("search_official", '{"source":"policy","terms":[]}')
        )
        self.assertEqual(self.http.get.call_count, 2)

    def test_custom_scope_and_disabled_cache(self):
        from seu_pulse.desktop import dispatch

        item = {
            "name": "学生处政策条例",
            "url": "https://xsc.seu.edu.cn/64945/list.htm",
        }
        for url in [
            "http://xsc.seu.edu.cn/64945/list.htm",
            "https://xsc.seu.edu.cn.other.invalid/c/list.htm",
            "https://xsc.seu.edu.cn/../list.htm",
            "https://xsc.seu.edu.cn/c/list.htm?x=1",
        ]:
            self.assertIn(
                "error",
                dispatch(
                    self.service,
                    {"op": "scope", "scope": {"custom": [dict(item, url=url)]}},
                ),
            )
        config = {"custom": [item], "cache": False}
        catalog = dispatch(self.service, {"op": "scope", "scope": config})["sources"]
        src = catalog[-1]["id"]
        self.assertTrue(src.startswith("custom-"))
        lib = Library(
            self.service, self.lib.root, self.http, scope=dict(config, selected=[src])
        )
        self.assertEqual(len(lib.online(src, ["奖学金"])), 1)
        self.assertEqual(lib.cached([]), [])
        self.assertEqual(set(lib.sources), {src})
        self.assertNotIn(src, Library(self.service, self.lib.root).sources)

    def test_local_only_exposes_no_web_tools(self):
        lib = Library(
            self.service,
            self.lib.root,
            self.http,
            scope={"cache": False, "online": False},
        )
        turn = Turn(self.service, {"question": "搜索牛津项目"}, lib)

        def create(**kw):
            names = [entry["function"]["name"] for entry in kw["tools"]]
            self.assertNotIn("search_official", names)
            self.assertNotIn("search_cache", names)
            self.assertIn("search_notices", names)
            return NS(choices=[NS(message=NS(tool_calls=[], content="未查询官网"))])

        turn.loop(create)
        self.http.get.assert_not_called()

    def test_disable_all_preserves_interview(self):
        req = {
            "scope": {"local": False, "online": False, "cache": False},
            "question": "奖学金发放机制",
        }
        turn = Turn(self.service, req)
        self.assertFalse(turn.permitted("read_document"))
        self.assertIn("关闭", turn.loop(None)["answer"])
        self.assertTrue(
            Turn(self.service, dict(req, interview=True)).permitted("propose_profile")
        )

    def test_short_citation_follows_read_order(self):
        hit = self.turn.execute(
            "search_official", dict(source="policy", terms=["奖学金"])
        )[0]
        shown = json.loads(
            self.turn.observe("read_document", json.dumps(dict(ref=hit["ref"])))
        )
        self.assertEqual(shown["cite"], "[1]")
        message = NS(content="依据批复发放 [1]", tool_calls=[])
        result = self.turn.loop(lambda **kw: NS(choices=[NS(message=message)]))
        self.assertEqual(result["answer"], message.content)
        self.assertEqual(result["sources"][0]["url"], shown["url"])
