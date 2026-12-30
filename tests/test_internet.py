import json
import os
import unittest
from email.message import Message
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

from seu_pulse.campus_agent import Turn, run
from seu_pulse.model_client import ModelError, load_api_key, DeepSeekClient
from seu_pulse.model_settings import ModelSettings, settings
from seu_pulse.public_web import SourceError, public_ip, request

PAGE = "https://cs.seu.edu.cn/person/"
HOME = "https://faculty.example.org/"
HTML = ('<meta charset="utf-8"><main>教师简介' + '<a href="/nav">栏目</a>' * 65
        + f'<a href="{HOME}">个人主页</a><a href="https://files.example.org/p.pdf">附件</a></main>').encode()


def turn(opened=True, **opts):
    return Turn(MagicMock(), {"question": "查看张老师个人主页和论文 Transformer",
                              "scope": {"internet": opened, **opts}})


class Internet(unittest.TestCase):
    @patch("seu_pulse.public_web.request", side_effect=TimeoutError())
    def test_robots_failure_is_counted_and_explained(self, get):
        t = Turn(MagicMock(), {"question": "读取网页", "approvedPages": [HOME]})
        args = json.dumps({"ref": next(iter(t.web.allowed))})
        call = NS(id="read", function=NS(name="read_webpage", arguments=args))
        model = MagicMock(side_effect=[
            NS(choices=[NS(message=NS(content="", tool_calls=[call]))]),
            NS(choices=[NS(message=NS(content="未知", tool_calls=[]))]),
        ])
        reply = t.loop(model)
        get.assert_called_once_with(HOME + "robots.txt")
        self.assertEqual(reply["fetches"], 1)
        self.assertEqual(reply["sources"], [])
        self.assertIn("robots.txt", reply["answer"])

    @patch("seu_pulse.public_web.request", return_value=(404, {}, b""))
    def test_robots_uses_last_request(self, get):
        t = turn()
        t.lib.request_limit = 1
        with self.assertRaisesRegex(ValueError, "预算"):
            t.web.get(HOME)
        get.assert_called_once_with(HOME + "robots.txt")

    @patch("seu_pulse.public_web.socket.create_connection")
    @patch("seu_pulse.public_web.socket.getaddrinfo")
    @patch("seu_pulse.public_web.http.client.HTTPSConnection")
    def test_connect_fallback_only_to_checked_ips(self, https, lookup, connect):
        lookup.return_value = [(0, 0, 0, 0, (ip, 443)) for ip in
                               ("1.1.1.1", "1.1.1.1", "8.8.8.8")]
        conn = https.return_value
        conn.request.side_effect = lambda *a, **kw: conn._create_connection(("faculty.example.org", 443), 7)
        conn.getresponse.return_value.read.return_value = b""
        connect.side_effect = [TimeoutError(), MagicMock()]
        request(HOME)
        self.assertEqual([c.args[0] for c in connect.call_args_list],
                         [("1.1.1.1", 443), ("8.8.8.8", 443)])
        self.assertEqual(conn.request.call_count, 1)
        connect.reset_mock()
        connect.side_effect = PermissionError()
        with self.assertRaises(PermissionError):
            request(HOME)
        self.assertEqual(connect.call_count, 1)
        lookup.return_value.append((0, 0, 0, 0, ("127.0.0.1", 443)))
        with self.assertRaises(ValueError):
            request(HOME)
        self.assertEqual(connect.call_count, 1)

    def test_modes(self):
        for t in (turn(False), turn(online=False)):
            self.assertFalse(t.permitted("search_academic"))
            self.assertFalse(t.permitted("search_internet"))
            with self.assertRaises(ValueError):
                t.execute("search_internet", {"terms":["论文"]})
        self.assertFalse(turn().permitted("search_internet"))
        self.assertTrue(turn().permitted("search_academic"))
        self.assertTrue(turn(search_url="https://search.example.org").permitted("search_internet"))
        with self.assertRaises(ValueError):
            turn(search_url="http://internal.local/")

    def test_follow_and_verify(self):
        h = Message()
        h["Content-Type"] = "text/html"
        t = turn()
        ref = t.web.register(PAGE)
        with patch.object(t.web, "get", side_effect=[(PAGE,h,HTML),(HOME,h,b"<main>Transformer research</main>")]):
            data = t.execute("read_webpage", {"ref":ref})
            site = data["links"][0]
            self.assertEqual(t.web.allowed[site["ref"]], HOME)
            self.assertEqual(t.execute("extract_links", {"ref":ref,"terms":["个人主页"]}), [site])
            with self.assertRaises(ValueError):
                t.execute("read_attachment", {"ref":site["ref"]})
            t.execute("read_webpage", {"ref":site["ref"]})
            for quote, expected in [("Transformer",True), ("unrelated",False)]:
                out=t.execute("verify_evidence", {"ref":site["ref"],"quote":quote})
                self.assertEqual(out["exact_match"],expected)
            self.assertNotIn("external_homepages",t.finish("ok")["sources"][0])
            self.assertGreater(t.lib.request_limit,10)

    @patch("seu_pulse.public_web.request")
    def test_public_search(self, get):
        t=turn(search_url="https://search.example.org/")
        get.return_value=(200,{},json.dumps({"results":[{"title":"Research","url":HOME},
                           {"title":"reject","url":"file:///x"}]}).encode())
        a={"terms":["Transformer"]}
        for _ in range(2):
            self.assertEqual(len(t.execute("search_internet",a)),1)
        get.assert_called_once_with("https://search.example.org/search?q=Transformer&format=json")
        self.assertFalse(t.lib.read)
        with self.assertRaises(ValueError):
            t.execute("search_internet",{"terms":["hidden-profile"]})
        get.return_value=(200,{},b'{"message":{"items":[{"title":["Paper"],"URL":"https://doi.org/10.1/ab"}]}}')
        self.assertEqual(t.execute("search_academic",a)[0]["title"],"Paper")
        self.assertTrue(get.call_args.args[0].startswith("https://api.crossref.org/works?"))
        get.return_value=(403,{},b"")
        with self.assertRaises(SourceError):
            t.execute("search_academic",{"terms":["论文"]})

    @patch("seu_pulse.public_web.time.sleep")
    @patch("seu_pulse.public_web.request")
    def test_redirect_rechecks_robots(self,get,sleep):
        get.side_effect=[(404,{},b""),(302,{"location":HOME},b""),
                         (200,{},b"User-agent: *\nDisallow: /")]
        with self.assertRaises(SourceError):
            turn().web.get(PAGE)
        self.assertEqual(get.call_args.args[0],HOME+"robots.txt")
        self.assertEqual(get.call_count,3)

    @patch("seu_pulse.public_web.socket.getaddrinfo")
    def test_internal_ip(self,lookup):
        for addr in ["127.0.0.1","169.254.169.254","192.168.1.1","10.0.0.1","::1"]:
            lookup.return_value=[(None,None,None,None,(addr,443))]
            with self.assertRaises(ValueError):
                public_ip("example.org",443)

    def test_custom_model_no_fallback(self):
        cfg=ModelSettings.parse({"url":"https://models.example.org/v1","model":"example"},None)
        token=settings.set(cfg)
        try:
            with patch.dict(os.environ,{"DEEPSEEK_API_KEY":"fixture"}):
                with self.assertRaises(ModelError):
                    load_api_key()
            self.assertEqual(DeepSeekClient().model,"example")
            self.assertEqual(cfg.options,{})
        finally:
            settings.reset(token)
        self.assertTrue(settings.get().native)
        for url in ["http://example.org","https://x:y@example.org","https://example.org/?key=x"]:
            with self.assertRaises(ValueError):
                ModelSettings.parse({"url":url,"model":"example"},None)

    @patch("openai.OpenAI")
    def test_tool_probe(self,api):
        token=settings.set(ModelSettings("https://models.example.org/v1","example","fixture"))
        self.addCleanup(settings.reset,token)
        create=api.return_value.__enter__.return_value.chat.completions.create
        create.return_value=NS(choices=[NS(message=NS(tool_calls=[NS(function=NS(name="ping"))]))])
        result=run(None,{"question":"测试","connectionTest":True,"history":["private"]})
        self.assertTrue(result["tools"])
        self.assertNotIn("private",str(create.call_args))
        self.assertNotIn("extra_body",create.call_args.kwargs)
        self.assertEqual(create.call_args.kwargs["model"],"example")
        self.assertEqual(api.call_args.kwargs["base_url"],"https://models.example.org/v1")

    @patch("urllib.request.proxy_bypass", return_value=False)
    @patch("urllib.request.getproxies", return_value={"https":"http://proxy.example:8080","all":"socks5://proxy.example:1080"})
    def test_https_proxy(self, proxies, bypass):
        self.assertEqual(ModelSettings().transport_options(),{"proxy":"http://proxy.example:8080"})
        bypass.return_value=True
        self.assertEqual(ModelSettings().transport_options(),{"trust_env":False})

    def test_homepage_followup_and_interruption(self):
        t = turn()
        ref = t.web.register(PAGE)
        h = Message()
        h["Content-Type"] = "text/html"
        with patch.object(t.web, "get", return_value=(PAGE,h,HTML)):
            t.execute("read_webpage", {"ref":ref})
        model = MagicMock(side_effect=[NS(choices=[NS(message=NS(content="只有学院页 [1]",tool_calls=[]))]),
                                      TimeoutError()])
        reply = t.loop(model)
        self.assertEqual(model.call_count,2)
        self.assertIn("核对已发现的个人主页",model.call_args.kwargs["messages"][-1]["content"])
        self.assertIn("模型连接中断",reply["answer"])
        self.assertEqual(reply["sources"][0]["external_homepages"][0]["url"],HOME)

    def test_compatible_sdk_request(self):
        import httpx2
        requests = []
        def handle(r):
            requests.append(r)
            return httpx2.Response(200,json={"id":"fixture","created":1,"model":"test-model",
                "object":"chat.completion","choices":[{"index":0,"finish_reason":"stop",
                "message":{"role":"assistant","content":"测试成功"}}]})
        make_client = httpx2.Client
        token=settings.set(ModelSettings("https://models.example.org/v1","test-model","fixture"))
        self.addCleanup(settings.reset,token)
        class LocalClient(make_client):
            def __init__(self, **kwargs):
                super().__init__(transport=httpx2.MockTransport(handle),trust_env=False)
        with patch("httpx2.Client", LocalClient):
            result=run(MagicMock(),{"question":"你好"})
        self.assertEqual(result["answer"],"测试成功")
        self.assertEqual(str(requests[0].url),"https://models.example.org/v1/chat/completions")
        payload=json.loads(requests[0].content)
        self.assertNotIn("thinking",payload)
        self.assertEqual(payload["model"],"test-model")
        self.assertIn("tools",payload)
