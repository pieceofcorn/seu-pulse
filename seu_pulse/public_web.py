"""Read only approved public pages. Validate and pin a public IP for every GET."""

from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import time
from urllib.parse import urlsplit, urljoin, urlunsplit, quote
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


def public_ip(host, port):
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
    return str(min(ips, key=lambda ip: ip.version))


def request(url):
    parts = urlsplit(normalize(url))
    tls = parts.scheme == "https"
    addr = public_ip(parts.hostname, 443 if tls else 80)
    cls = http.client.HTTPSConnection if tls else http.client.HTTPConnection
    conn = cls(parts.hostname, timeout=7)
    # Keep the original hostname for SNI, certificate checks and Host, connect to the validated IP.
    conn._create_connection = lambda target, *args, **kwargs: socket.create_connection(
        (addr, target[1]), *args, **kwargs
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


class PublicWeb:
    def __init__(self, library, urls):
        self.library = library
        self.explicit = False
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
                or parts.netloc != urlsplit(source.url).netloc
                or not re.search(r"\.(pdf|docx|xlsx|pptx|txt)$", parts.path, re.I)
            ):
                continue
            result.append(
                dict(
                    ref=self.register(url),
                    title=parts.path.split("/")[-1],
                    already_read=bool(
                        doc.get("pdf") == url and len(doc.get("pages", [])) > 1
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
            if len(result) >= 800:
                break
        return sorted(result.values(), key=lambda x: not x["attachment"])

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

    def get(self, url):
        origin = urlsplit(url)
        base = origin.scheme + "://" + origin.hostname
        if base not in self.robots:
            status, _, data = request(base + "/robots.txt")
            if status not in (200, 404, 410):
                raise SourceError("robots", "未能确认网站访问许可")
            robot = RobotFileParser()
            robot.parse(
                data.decode(errors="replace").splitlines() if status == 200 else []
            )
            self.robots[base] = robot
            self.last[base] = time.monotonic()
        robot = self.robots[base]
        for _ in range(4):
            if not robot.can_fetch(HttpClient.USER_AGENT, url):
                raise SourceError("robots", "网站禁止抓取")
            if self.library.requests >= 10:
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
                if (target.scheme, target.hostname) != (origin.scheme, origin.hostname):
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
            "links": self.library.docs[ref]["links"][:60],
        }
