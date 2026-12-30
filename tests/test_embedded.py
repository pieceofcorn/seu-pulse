from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.request import Request

from seu_pulse.collectors import HttpClient, PublicRedirects, SourceError
from seu_pulse.webpages import parse_article, parse_direct_list
from .test_webpages import LIST, DIRECT


class EmbeddedTests(TestCase):
    def test_filename_is_not_the_lecture_body(self):
        page = ('<div class="wp_articlecontent"><span pdfsrc="/_upload/main.pdf"></span>'
                '<a href="/_upload/guide.pdf"><span>活动指南.pdf</span></a></div>')
        item = parse_direct_list(LIST, DIRECT)[0]
        client = Mock()
        with patch("seu_pulse.webpages.embedded_text", return_value=("讲座时间", False)):
            article = parse_article(page.encode(), item, DIRECT, client=client)
        self.assertEqual(article.content, "讲座时间")
        self.assertEqual(len(article.metadata["attachments"]), 2)
        client.get.assert_called_once_with("https://example.edu.cn/_upload/main.pdf", DIRECT)

    def test_pdf_and_failure(self):
        item = parse_direct_list(LIST, DIRECT)[0]
        page = b'<div class="wp_articlecontent"><span pdfsrc="/_upload/article/a.pdf"></span></div>'
        client = Mock()
        with patch("seu_pulse.webpages.embedded_text", return_value=("报名截止", True)):
            article = parse_article(page, item, DIRECT, client=client)
        pdf = "https://example.edu.cn/_upload/article/a.pdf"
        client.get.assert_called_once_with(pdf, DIRECT)
        self.assertEqual(article.content, "报名截止")
        self.assertTrue(article.metadata["partial"])
        client.get.return_value = b"<html>login</html>"
        failed = parse_article(page, item, DIRECT, client=client)
        self.assertIsNone(failed.content)
        self.assertEqual(failed.metadata["detail_status"], "failed")
        self.assertEqual(failed.metadata["attachments"], [pdf])

    def test_limit_paths_and_preserve_html(self):
        item = parse_direct_list(LIST, DIRECT)[0]
        client = Mock()
        for path in ("//example.org/a.pdf", "/_upload/../private.pdf", "/_upload/a.pdf?key=1"):
            page = f'<div class="wp_articlecontent"><span pdfsrc="{path}"></span></div>'
            with self.assertRaises(SourceError):
                parse_article(page.encode(), item, DIRECT, client=client)
        page = b'<div class="wp_articlecontent">body<span pdfsrc="/_upload/doc.pdf"></span></div>'
        self.assertEqual(parse_article(page, item, DIRECT, client=client).content, "body")
        client.get.assert_not_called()

    def test_only_exact_https_sibling(self):
        url = "https://jwc.seu.edu.cn/2026/1221/c21681a594896/page.htm"
        sibling = url.replace("https:", "http:").replace(".htm", ".psp")
        redirects = PublicRedirects()
        for target in (sibling + "?login=1", sibling.replace("1221", "1222"), sibling.replace("jwc.", "x.")):
            with self.assertRaises(SourceError) as ctx:
                redirects.redirect_request(Request(url), None, 301, "", {}, target)
            self.assertEqual(ctx.exception.category, "access_control")
        with self.assertRaises(SourceError) as ctx:
            redirects.redirect_request(Request(url), None, 301, "", {}, sibling)
        client = HttpClient()
        client._request = Mock(side_effect=[(b"", None), ctx.exception, (b"article", None)])
        self.assertEqual(client.get(url, DIRECT), b"article")
        self.assertEqual([x.args[0] for x in client._request.call_args_list],
                         ["https://jwc.seu.edu.cn/robots.txt", url, url[:-3] + "psp"])
