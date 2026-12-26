import tempfile
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from evaluation.run import measure, summarize
from seu_pulse.agent_tools import AgentLimits
from seu_pulse.analysis_models import (
    AnalysisValidationError,
    strict_json,
    validate_analysis,
)
from seu_pulse.config import Config
from seu_pulse.desktop import dispatch, feed, process_one, temporal
from seu_pulse.information_agent import analyze
from seu_pulse.model_client import DeepSeekClient, ModelError
from seu_pulse.models import CollectedNotice, convert_notice
from seu_pulse.service import PulseService
from seu_pulse.webpages import parse_direct_list

from .test_models_storage import NOW, SOURCE

BODY = "报名截至北京时间2026年10月21日08:00"
NODE = dict(
    name="申请截止", time=dict(raw=BODY, state="known", value="2026-10-21T08:00+08:00")
)
ITEM = dict(
    name="报名",
    category="other",
    tags=["活动"],
    description="提交报名",
    time_nodes=[NODE],
    evidence_refs=["报名"],
)
OUTPUT = dict(matters=[ITEM], matches=[])


def client(*parts):
    responses = iter(parts)

    async def respond(messages, info):
        return ModelResponse(
            parts=[next(responses)], model_name="fixture", finish_reason="tool_call"
        )

    return DeepSeekClient(
        agent_model=FunctionModel(respond, model_name="fixture"), timeout=2
    )


def final(value=OUTPUT):
    return ToolCallPart("notice_analysis", deepcopy(value))


class Desktop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        log = patch("seu_pulse.desktop.Path", return_value=root)
        log.start()
        self.addCleanup(log.stop)
        self.s = PulseService(Config(root / "test.db", "http://localhost", (SOURCE,)))
        self.addCleanup(self.s.close)
        self.n = self.insert(BODY)
        self.detail = ToolCallPart("get_notice_detail", {"notice_id": self.n.id})

    def insert(self, body):
        identity, n = convert_notice(
            CollectedNotice("报名", url="https://example.edu/n", content=body),
            SOURCE.id,
            "活动",
            NOW,
        )
        with self.s.storage.connection:
            self.s.storage.upsert(identity, n)
        return n

    def test_desktop_does_not_share_user_settings(self):
        with patch("seu_pulse.desktop.process_one", return_value={}) as process:
            dispatch(self.s, {"op":"next", "focus":["private"], "registered":["private"]})
            process.assert_called_once_with(self.s, [])

    def test_read_tools_and_feedback(self):
        trace = {}
        result = analyze(
            self.n,
            ["申请"],
            client(
                self.detail,
                ToolCallPart("get_user_preferences", {}),
                final(dict(OUTPUT, matches=["申请"])),
            ),
            trace=trace,
        )
        self.assertEqual(result["requests"], 3)
        self.assertEqual([c["feedback_request"] for c in trace["tool_calls"]], [2, 3])

    def test_no_tool_if_loaded(self):
        trace = {}
        result = analyze(self.n, [], client(final()), initial_detail=True, trace=trace)
        self.assertEqual(result["requests"], 1)
        self.assertFalse(trace["tool_calls"])

    def test_tool_timeout(self):
        import asyncio
        import time

        from seu_pulse.agent_tools import bounded_read

        with self.assertRaises(asyncio.TimeoutError):
            asyncio.run(bounded_read(lambda: time.sleep(0.1), 0.005))

    def test_wrong_notice(self):
        with self.assertRaises(ModelError) as e:
            analyze(
                self.n,
                [],
                client(ToolCallPart("get_notice_detail", {"notice_id": "other"})),
            )
        self.assertEqual(e.exception.code, "tool_arguments")

    def test_budget(self):
        with self.assertRaises(ModelError) as e:
            analyze(
                self.n, [], client(self.detail), limits=AgentLimits(max_tool_calls=0)
            )
        self.assertEqual(e.exception.code, "tool_call_limit")

    def test_repair(self):
        result = analyze(self.n, [], client(self.detail, final({}), final()))
        self.assertEqual(result["requests"], 3)

    def test_pair(self):
        case = dict(
            llm=measure(self.n, False, client(final())),
            agent=measure(self.n, True, client(self.detail, final())),
        )
        report = summarize([case])
        self.assertEqual(report["valid_pairs"], 1)
        self.assertEqual(report["agent"]["tool_feedback"], 1)
        self.assertEqual(report["llm"]["requests"], 1)

    def test_single_request(self):
        r = measure(self.n, False, client(final({}), final()))
        self.assertNotEqual(r["status"], "valid")
        self.assertEqual(r["requests"], 1)

    def test_new_unchanged_changed(self):
        self.assertEqual(
            process_one(self.s, [], client(self.detail, final()))["status"], "valid"
        )
        self.insert(BODY)
        self.assertFalse(process_one(self.s, [])["processed"])
        self.insert("新正文")
        self.assertFalse(process_one(self.s, [])["processed"])
        row = feed(self.s, [], [])[0]
        self.assertEqual((row["status"], row["matters"]), ("stale", []))

    def test_no_automatic_retry(self):
        process_one(self.s, [], client(ToolCallPart("shell", {})))
        self.assertEqual(feed(self.s, [], [])[0]["status"], "failed")
        self.assertFalse(process_one(self.s, [])["processed"])

    def test_sparse_output_without_repair(self):
        sparse = {
            "name": "报名", "category": None, "description": "",
            "tags": None, "evidence_refs": [],
            "facets": {"沟通行为": ["邀请"], "学科主题": None},
            "facts": [{"field": "费用", "quote": "未提及"},
                      {"field": "申请条件", "quote": "报名"}],
            "time_nodes": [{"name": "截止", "time": {"raw": BODY, "state": "known"}},
                           {"time": None}],
        }
        result = analyze(self.n, [], client(self.detail, final({"matters":[sparse]})))
        self.assertEqual(result["requests"], 2)
        item = result["matters"][0]
        self.assertEqual(item["facets"]["沟通行为"], ["邀请"])
        self.assertEqual(item["facets"]["学科主题"], [])
        self.assertEqual(item["facts"], [{"field":"申请条件", "quote":"报名"}])
        self.assertEqual(len(item["time_nodes"]), 1)
        self.assertEqual(item["time_nodes"][0]["time"]["state"], "unresolved")
        self.assertIsNone(item["time_nodes"][0]["time"]["value"])
        self.assertEqual(result["matches"], [])

    def test_no_identifiable_matter_is_valid(self):
        result = process_one(self.s, [], client(self.detail, final({"matters": []})))
        self.assertEqual(result["status"], "valid")
        self.assertEqual(feed(self.s, [], [])[0]["matters"], [])

    def test_missing(self):
        with self.s.storage.connection as db:
            db.execute("UPDATE notices SET content=NULL")
        self.assertEqual(process_one(self.s, [])["status"], "missing_content")
        self.insert(BODY)
        self.assertEqual(
            process_one(self.s, [], client(self.detail, final()))["status"], "valid"
        )

    def test_preference_and_user_state(self):
        process_one(self.s, [], client(self.detail, final()))
        row = feed(self.s, ["报名"], [], NOW)[0]
        self.assertTrue(row["important"])
        self.assertFalse(feed(self.s, [], [])[0]["important"])
        self.assertFalse(feed(self.s, ["报名"], ["报名"]))
        with self.assertRaises(ValueError):
            dispatch(self.s, dict(op="tags", id=self.n.id, tags=["我"]))
        dispatch(self.s, dict(op="ignored", id=self.n.id))
        self.insert(BODY)
        row = feed(self.s, ["报名"], [])[0]
        self.assertFalse(row["important"])
        self.assertEqual(row["matters"][0]["tags"], ["活动"])

    def test_time_24h(self):
        item = deepcopy(ITEM)
        temporal(item, NOW, True)
        self.assertTrue(item["matter_time"]["urgent"])
        temporal(item, NOW + timedelta(days=1), True)
        self.assertIsNone(item["matter_time"])
        item = deepcopy(ITEM)
        temporal(item, NOW, False)
        self.assertNotIn("urgent", item["matter_time"])

    def test_range(self):
        raw = "2026年8月29日9:00-8月30日10:00"
        self.check_time(raw, "2026-08-30T10:00")

    def check_time(self, raw, value, state="known"):
        out = deepcopy(OUTPUT)
        out["matters"][0]["time_nodes"][0]["time"] = dict(
            raw=raw, value=value, state=state
        )
        validate_analysis(out, {"notice": {"content": "报名" + raw}})

    def test_no_guessed_zone(self):
        with self.assertRaises(AnalysisValidationError):
            self.check_time("2026年10月21日08:00", "2026-10-21T08:00+08:00")

    def test_unknown(self):
        for state in ("conflict", "pending", "relative", "unresolved"):
            self.check_time("待定", None, state)
        with self.assertRaises(AnalysisValidationError):
            self.check_time("待定", "2026-10-21", "pending")

    def test_evidence(self):
        with self.assertRaises(AnalysisValidationError):
            validate_analysis(OUTPUT, {"notice": {"content": "其他"}})
        with self.assertRaises(AnalysisValidationError):
            strict_json('{"a":1,"a":2}')

    def test_webplus_redesign(self):
        html = b'<div class="news-list-wrap"><div class="news-list-item"><a href="/2026/1224/c21682a595169/page.htm">News</a><div>2026-12-24</div></div></div>'
        item = parse_direct_list(
            html,
            replace(SOURCE, collector="webplus", list_container_class="news-list-wrap"),
        )[0]
        self.assertEqual(item.metadata["raw_published_at"], "2026-12-24")

class Diagnostics(unittest.TestCase):
    def test_separate_calendar_entries(self):
        from seu_pulse.analysis_models import supported_dates
        text = "2026年12月30日(周三)19:00 2027年1月21日17:00 2027 年 2 月 2 日"
        self.assertEqual(supported_dates(text), {"2026-12-30","2027-01-21","2027-02-02"})
        self.assertFalse(supported_dates("2月22日前"))

    def test_diagnostic_paths_are_redacted(self):
        c = DeepSeekClient()
        bad = deepcopy(OUTPUT)
        bad["matters"][0]["private_input"] = "private_input"
        context = {"notice":{"content":BODY}}
        def diagnose(payload):
            return c.diagnose(ModelResponse(parts=[final(payload)]),context,1)
        schema = diagnose(bad)
        self.assertEqual(schema["errors"][0]["path"],["matters",0,"?"])
        self.assertNotIn("private_input",str(schema))
        bad = deepcopy(OUTPUT)
        bad["matters"][0]["evidence_refs"]=["sensitive quote"]
        bad["matters"][0]["time_nodes"][0]["time"]["value"]="2029-01-01"
        reason=diagnose(bad)["reason"]
        self.assertIn("matters[0].evidence_refs[0]",reason)
        self.assertIn("time_nodes[0].time.value",reason)
        self.assertNotIn("sensitive",reason)
