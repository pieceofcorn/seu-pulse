"""Read only approved public pages. Validate and pin a public IP for every GET."""

from __future__ import annotations

import http.client
import json
import ipaddress
import re
import socket
import time
from urllib.parse import urlsplit, urljoin, urlunsplit, quote, urlencode
from urllib.robotparser import RobotFileParser

from .collectors import HttpClient, HtmlTree, SourceError
from .knowledge import clean, key, rank
from .attachments import office
from .webpages import html_tree


def normalize(url):
    if not isinstance(url, str) or len(url) > 1800 or re.search(r"[\x00-\x20\\]", url):
        raise ValueError("网页地址无效")
    parts = urlsplit(url)
    if (
        parts.scheme not in ("https", "http")
        or parts.username is not None
        or parts.password is not None
        or not parts.hostname
        or parts.port not in (None, 443 if parts.scheme == "https" else 80)
    ):
        raise ValueError("仅支持标准端口的公开 HTTP 或 HTTPS 网页")
    host = parts.hostname.encode("idna").decode()
    if (
        "." not in host
        or not re.fullmatch(r"[a-z0-9.-]+", host)
        or host.endswith((".local", ".internal", ".localhost", "."))
    ):
        raise ValueError("不支持该主机")
    if re.search(
        r"(?:[?&](?:token|access_token|key|signature|password|auth|session|code)=|/login\b|/sso\b|/logout\b)",
        url,
        re.I,
    ):
        raise ValueError("不接受登录或携带凭据的地址")
    return urlunsplit(
        (
            parts.scheme,
            host,
            quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~"),
            quote(parts.query, safe="=&?%:+,/@"),
            "",
        )
    )


def _public_ips(host, port):
    ips = [
        ipaddress.ip_address(r[4][0])
        for r in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    ]

    # Campus split DNS returns 10/8 for university HTTPS sites. Certificate verification is mandatory.
    def permitted(ip):
        if (
            port == 443
            and host.endswith(".seu.edu.cn")
            and ip in ipaddress.ip_network("10.0.0.0/8")
        ):
            return True
        return (
            ip.is_global
            and not ip.is_multicast
            and not ip.is_reserved
            and not getattr(ip, "ipv4_mapped", None)
        )

    if not ips or not all(permitted(ip) for ip in ips):
        raise ValueError("仅允许公网网站")
    return list(dict.fromkeys(str(ip) for ip in sorted(ips, key=lambda ip: ip.version)))


def public_ip(host, port):
    return _public_ips(host, port)[0]


def _connect(addresses, port, timeout, source_address=None):
    # Only retry TCP connection setup, never a sent request or a failed TLS check.
    deadline = time.monotonic() + timeout
    candidates = addresses[:3]
    for i, addr in enumerate(candidates):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("连接超时")
        try:
            sock = socket.create_connection(
                (addr, port), remaining / (len(candidates) - i), source_address
            )
        except PermissionError:
            raise
        except OSError:
            if i + 1 == len(candidates):
                raise
            continue
        sock.settimeout(timeout)
        return sock


def request(url):
    parts = urlsplit(normalize(url))
    tls = parts.scheme == "https"
    addresses = _public_ips(parts.hostname, 443 if tls else 80)
    cls = http.client.HTTPSConnection if tls else http.client.HTTPConnection
    conn = cls(parts.hostname, timeout=7)
    # Keep the original hostname for SNI, certificate checks and Host, connect to the validated IP.
    conn._create_connection = lambda target, *args, **kwargs: _connect(
        addresses, target[1], *args, **kwargs
    )
    try:
        conn.request(
            "GET",
            parts.path + ("?" + parts.query if parts.query else ""),
            headers={
                "User-Agent": HttpClient.USER_AGENT,
                "Accept-Encoding": "identity",
            },
        )
        response = conn.getresponse()
        data = response.read(HttpClient.MAX_BYTES + 1)
        if len(data) > HttpClient.MAX_BYTES:
            raise ValueError("单份材料超过 5 MiB")
        return response.status, response.headers, data
    finally:
        conn.close()


def attachment_urls(nodes, url):
    urls = []
    for n in nodes:
        href = n.attrs.get("pdfsrc") or (
            n.attrs.get("href")
            if n.tag == "a"
            else n.attrs.get("src") or n.attrs.get("data")
        )
        if not href:
            continue
        address = urljoin(url, href)
        if (
            re.search(r"\.(pdf|docx|xlsx|pptx|txt)$", urlsplit(address).path, re.I)
            and address not in urls
        ):
            urls.append(address)
    return urls[:24]


def external_homepages(nodes, source):
    """保留校内页面明确标出的个人站点，仅展示，不分配读取权限。"""
    if not urlsplit(source).hostname.endswith(".seu.edu.cn"):
        return []
    found = {}
    for node in nodes:
        if node.tag != "a" or not node.attrs.get("href"):
            continue
        label = " ".join([node.text(), node.attrs.get("title") or "",
                          node.attrs.get("aria-label") or ""])
        if not re.search(r"个人(?:主[页頁]|网[站页])|(?:personal|academic)(?:home(?:page)?|website)|homepage",
                         re.sub(r"\s+", "", label), re.I):
            continue
        try:
            url = normalize(urljoin(source, node.attrs["href"]))
            dest = urlsplit(url)
            if (dest.scheme != "https" or dest.query or dest.hostname.endswith(".seu.edu.cn")
                    or dest.hostname == "seu.edu.cn" or not re.search(r"\.[a-z]{2,}$", dest.hostname)):
                continue
        except ValueError:
            continue
        found[url] = {"url": url, "title": "个人主页", "status": "仅发现链接，未读取"}
        if len(found) == 5:
            break
    return list(found.values())


class PublicWeb:
    def __init__(self, library, urls):
        self.library = library
        self.explicit = False
        self.internet = library.scope.online and library.scope.internet
        self.queries = {}
        self.search_count = 0
        self.allowed = {}
        self.robots = {}
        self.last = {}
        if not isinstance(urls, list) or len(urls) > 24:
            raise ValueError("最多授权24个访问入口")
        for url in urls:
            self.register(normalize(url))

    def register(self, url):
        ref = "W" + key(url.encode())[:12]
        self.allowed[ref] = url
        return ref

    def attachments(self, doc):
        scope = self.library.scope
        source = self.library.sources.get(doc.get("origin") or doc.get("source"))
        if not scope.online or not source:
            return []
        result = []
        for address in doc.get("attachments", [])[:24]:
            try:
                url = normalize(address)
            except ValueError:
                continue
            parts = urlsplit(url)
            if (
                parts.scheme != "https"
                or (not self.internet and parts.netloc != urlsplit(source.url).netloc)
                or not re.search(r"\.(pdf|docx|xlsx|pptx|txt)$", parts.path, re.I)
            ):
                continue
            result.append(
                dict(
                    ref=self.register(url),
                    title=parts.path.split("/")[-1],
                    already_read=bool(
                        doc.get("pdf") == url and any(
                            p.get("page") and p.get("text", "").strip()
                            for p in doc.get("pages", [])
                        )
                    ),
                )
            )
        return result

    def links(self, nodes, url, campus=False):
        result = {}
        origin = urlsplit(url)
        for n in nodes:
            href = n.attrs.get("pdfsrc") or (
                n.attrs.get("href") if n.tag == "a" else None
            )
            if not href and n.tag in ("iframe", "embed", "object"):
                src = n.attrs.get("src") or n.attrs.get("data") or ""
                if re.search(r"\.pdf(?:$|[?#])", src, re.I):
                    href = src
            if not href:
                continue
            try:
                child = normalize(urljoin(url, href))
            except ValueError:
                continue
            dest = urlsplit(child)
            if child == url:
                continue
            if (
                campus
                and dest.hostname.endswith(".seu.edu.cn")
                and origin.hostname.endswith(".seu.edu.cn")
            ):
                if dest.scheme == "http":
                    child = normalize(
                        "https://"
                        + dest.netloc
                        + dest.path
                        + ("?" + dest.query if dest.query else "")
                    )
                if child == url:
                    continue
            elif self.internet and dest.scheme == "https":
                if dest.hostname.endswith(".seu.edu.cn") and not self.library.scope.discover:
                    if dest.netloc != origin.netloc:
                        continue
            elif (dest.netloc, dest.scheme) != (origin.netloc, origin.scheme):
                continue
            attachment = bool(
                re.search(r"\.(pdf|docx|xlsx|pptx|txt)$", dest.path, re.I)
                or n.attrs.get("pdfsrc")
            )
            label = clean(n.attrs.get("title") or n.text() or dest.path.split("/")[-1])[
                :100
            ]
            if not label:
                continue
            ref = self.register(child)
            result[ref] = dict(ref=ref, title=label, attachment=attachment)
            if self.internet:
                result[ref]["host"] = dest.hostname
            if len(result) >= 800:
                break
        def priority(item):
            if re.search(r"个人主页|个人网站|home\s*page|personal website", item["title"], re.I):
                return 0
            return 1 if item["attachment"] else 2
        return sorted(result.values(), key=priority)

    def discover(self, terms, ref=""):
        terms = [t.strip() for t in terms if t.strip()]
        if any("计软智" in t for t in terms):
            terms = [*terms, "计算机科学与工程学院", "软件学院", "人工智能学院"]
        if ref:
            if ref not in self.allowed:
                raise ValueError("请输入已授权的网页编号")
            roots = [self.allowed[ref]]
        else:
            roots = list(self.library.scope.websites)
            if self.library.scope.discover:
                directory = "https://www.seu.edu.cn/yxsz/list.htm"
                home = "https://www.seu.edu.cn/"
                graduate = "https://seugs.seu.edu.cn/"
                teaching = "https://jwc.seu.edu.cn/"
                query = "".join(terms)
                if re.search("学院|院系|学部|书院|专业|计软智", query):
                    roots = [directory, *roots, home, graduate, teaching]
                elif re.search("硕士|博士|研究生|学位|研[一二三]", query):
                    roots = [graduate, *roots, directory, home, teaching]
                elif re.search("本科|教务|选课|学籍", query):
                    roots = [teaching, *roots, directory, home, graduate]
                else:
                    roots = [*roots, directory, home, graduate, teaching]
                if re.search(
                    "计算机|计软智|人工智能学院|软件学院", query
                ) and re.search("老师|教授|导师|教师|师资", query):
                    roots.insert(0, "https://cse.seu.edu.cn/49355/list.htm")
        hits = {}
        failures = 0
        for url in roots[:4]:
            try:
                entry = self.register(normalize(url))
                self.read(entry, discovering=True)
                links = self.library.docs[entry]["links"]
            except (ValueError, SourceError, OSError, http.client.HTTPException):
                failures += 1
                continue
            for link in links:
                title = re.sub(r"\s", "", link["title"])
                score = rank(terms, title)
                if title.endswith(("学院", "学部", "书院")) and any(
                    title in t or t == title[:-2] for t in terms
                ):
                    score += 30
                if any(len(title) >= 2 and title in t for t in terms):
                    score += 10
                if score >= 1:
                    hits[link["ref"]] = (
                        score,
                        dict(**link, url=self.allowed[link["ref"]]),
                    )
            if any(score >= 10 for score, _ in hits.values()):
                break
        if failures and not hits:
            raise ValueError("部分入口访问失败，未找到匹配链接")
        return [v for _, v in sorted(hits.values(), key=lambda x: -x[0])[:12]]

    def search(self, terms, question, academic=False):
        """只向固定检索服务发出本轮用户问题中出现的短词，不接受模型填写的地址。"""
        if (not self.library.scope.online or not self.internet
                or (not academic and not self.library.scope.search_url)):
            raise ValueError("搜索服务未开启")
        words = list(dict.fromkeys(t.strip() for t in terms if t.strip()))
        query = " ".join(words)
        if (not query or len(query) > 96 or len(words) > 6
                or any(w.casefold() not in question.casefold() for w in words)
                or not re.fullmatch(r"[\w .+\-·]+", query)
                or re.search(r"\d{7}|sk-|password|token|密钥|口令|密码", query, re.I)):
            raise ValueError("仅可使用本轮问题中的公开短关键词，不得发送个人资料、链接或凭据")
        cache_key = (academic, query.casefold())
        if cache_key in self.queries:
            return self.queries[cache_key]
        if self.search_count >= 4 or self.library.requests >= self.library.request_limit:
            raise ValueError("本轮搜索预算已用完，请整理已有结果")
        if academic:
            url = "https://api.crossref.org/works?" + urlencode({
                "query.bibliographic": query, "rows": 8, "select": "title,DOI,URL"})
        else:
            base = normalize(self.library.scope.search_url).rstrip("/")
            url = (base if base.endswith("/search") else base + "/search") + "?" + urlencode(
                {"q": query, "format": "json"})
        self.search_count += 1
        self.library.requests += 1
        status, _, body = request(url)
        if status != 200:
            raise SourceError("search", f"检索服务 HTTP {status}，请改用其他来源")
        try:
            data = json.loads(body)
            items = data["message"]["items"] if academic else data["results"]
            if not isinstance(items, list):
                raise TypeError
        except (ValueError, TypeError, KeyError):
            raise SourceError("search", "检索服务未返回有效 JSON，请检查服务配置") from None
        found = {}
        for item in items[:30]:
            try:
                address = normalize(item["URL" if academic else "url"])
                title = item["title"]
                if isinstance(title, list):
                    title = title[0]
                if not isinstance(title, str) or not title.strip() or not address.startswith("https://"):
                    continue
            except (KeyError, IndexError, TypeError, ValueError):
                continue
            ref = self.register(address)
            found[ref] = dict(ref=ref, title=clean(title)[:180], url=address, status="仅索引，需读取原文")
            if len(found) >= 8:
                break
        self.queries[cache_key] = list(found.values())
        return self.queries[cache_key]

    def get(self, url):
        if not self.library.scope.online:
            raise ValueError("未授权联网")
        seen = set()
        for _ in range(4):
            if url in seen:
                raise ValueError("网页循环跳转")
            seen.add(url)
            if self.library.requests >= self.library.request_limit:
                raise ValueError("已达联网预算")
            origin = urlsplit(url)
            base = origin.scheme + "://" + origin.hostname
            if base not in self.robots:
                self.library.requests += 1
                try:
                    status, _, data = request(base + "/robots.txt")
                except PermissionError:
                    raise
                except OSError as exc:
                    raise SourceError("robots_network", "无法连接网站检查 robots.txt，尚未请求正文") from exc
                if status not in (200, 404, 410):
                    raise SourceError("robots", "未能确认网站访问许可")
                robot = RobotFileParser()
                robot.parse(data.decode(errors="replace").splitlines() if status == 200 else [])
                self.robots[base] = robot
                self.last[base] = time.monotonic()
            robot = self.robots[base]
            if not robot.can_fetch(HttpClient.USER_AGENT, url):
                raise SourceError("robots", "网站禁止抓取")
            if self.library.requests >= self.library.request_limit:
                raise ValueError("已达联网预算")
            delay = robot.crawl_delay(HttpClient.USER_AGENT) or 1
            if delay > 10:
                raise ValueError("网站访问间隔过长")
            time.sleep(max(0, delay + self.last[base] - time.monotonic()))
            self.last[base] = time.monotonic()
            self.library.requests += 1
            status, headers, data = request(url)
            if status in (301, 302, 303, 307, 308):
                url = normalize(urljoin(url, headers.get("location", "")))
                target = urlsplit(url)
                if ((target.scheme, target.hostname) != (origin.scheme, origin.hostname)
                        and not (self.internet and target.scheme == "https")):
                    raise SourceError("redirect", "跨站或协议变化需另行授权")
                continue
            if status != 200:
                raise SourceError("http", "网页返回 HTTP " + str(status))
            return url, headers, data
        raise ValueError("重定向次数超限")

    def read(self, ref, focus="", discovering=False):
        if ref not in self.allowed:
            raise ValueError("仅可访问已授权入口及其同站链接")
        url = self.allowed[ref]
        links = []
        if ref not in self.library.docs:
            url, headers, data = self.get(url)
            title = urlsplit(url).hostname
            if data.startswith(b"%PDF"):
                doc = self.library.pdf(data)
                doc["pdf"] = url
            elif data.startswith(b"PK"):
                doc = office(data)
                title = urlsplit(url).path.split("/")[-1]
            elif headers.get_content_type() in (
                "text/html",
                "application/xhtml+xml",
                "text/plain",
            ):
                try:
                    tree = html_tree(data)
                except SourceError:
                    tree = HtmlTree(
                        data.decode(
                            headers.get_content_charset() or "gb18030", errors="replace"
                        )
                    )
                nodes = list(tree.root.walk())
                if any(n.attrs.get("type") == "password" for n in nodes):
                    raise ValueError("登录页面不读取")
                title = next(
                    (
                        clean(n.text())[:140]
                        for n in nodes
                        if n.tag == "title" and clean(n.text())
                    ),
                    title,
                )
                main = next(
                    (n for n in nodes if n.tag in ("article", "main")), tree.root
                )
                links = self.links(
                    nodes,
                    url,
                    campus=self.library.scope.discover and not self.explicit,
                )
                doc = {
                    "external_homepages": external_homepages(nodes, url),
                    "pages": [
                        {
                            "page": 0,
                            "method": "网页",
                            "text": clean(main.text())[:120000],
                        }
                    ]
                }
            else:
                raise ValueError("仅支持网页、文本、PDF、DOCX、XLSX、PPTX")
            self.library.docs[ref] = dict(
                doc,
                title=title,
                url=url,
                kind="授权网页",
                fetched=int(time.time()),
                links=links,
            )
        if discovering:
            return
        return {
            **self.library.open(ref, focus),
            "external_homepages": self.library.docs[ref].get("external_homepages", []) if not self.internet else [],
            "links": self.library.docs[ref]["links"][:60],
        }
