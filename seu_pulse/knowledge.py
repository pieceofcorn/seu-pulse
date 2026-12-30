"""Turn-scoped document handles; only configured SEU lists can mint web handles."""

import hashlib
import json
import os
import re
import tempfile
import time
from dataclasses import replace
from pydantic import BaseModel, ConfigDict, Field
from pathlib import Path
from urllib.parse import urlsplit

from .collectors import HttpClient, SourceError
from .config import SourceConfig
from .webpages import html_tree, has_class, public_article_url, ARTICLE_PATH

ROOT = Path("data/runtime/knowledge")
POLICIES = (
    SourceConfig(
        "policy",
        "学生处 · 学生管理政策",
        "webplus",
        "https://xsc.seu.edu.cn/65009/list.htm",
    ),
    SourceConfig(
        "workflow",
        "学生处 · 办事流程",
        "webplus",
        "https://xsc.seu.edu.cn/64958/list.htm",
    ),
)


def key(data):
    return hashlib.sha256(data).hexdigest()


def store(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    os.replace(f.name, path)


def clean(text):
    return re.sub(
        r"[\w.+-]+@[\w.-]+|(?<!\d)1[3-9]\d{9}(?!\d)|\bsk-[\w-]{12,}",
        "[隐藏]",
        re.sub(r"\s+", " ", text or "").strip(),
    )


def rank(terms, title, body=""):
    score = 0
    for t in terms:
        t = t.casefold().strip()
        if not t:
            continue
        if t in title.casefold():
            score += 10
        elif t in body.casefold():
            score += 3
        elif len(t) > 2:
            score += sum(
                t[i : i + 2] in title.casefold() for i in range(len(t) - 1)
            ) / len(t)
    return score


class CustomList(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1, max_length=50)
    url: str = Field(max_length=300)

    def source(self):
        if (
            not self.name.strip()
            or not self.name.isprintable()
            or not re.fullmatch(
                r"https://(?:[a-z0-9][a-z0-9-]*\.)+seu\.edu\.cn/(?:[A-Za-z0-9_-]+/)+list\.(?:htm|psp|html)",
                self.url,
            )
        ):
            raise ValueError("请填写东南大学 HTTPS 栏目列表地址")
        return SourceConfig(
            "custom-" + key(self.url.encode())[:12],
            self.name.strip(),
            "webplus",
            self.url,
        )


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    local: bool = True
    online: bool = True
    internet: bool = False
    search_url: str = Field(default="", max_length=400)
    discover: bool = True
    cache: bool = True
    websites: list[str] = Field(default_factory=list, max_length=16)
    selected: list[str] | None = Field(default=None, max_length=256)
    custom: list[CustomList] = Field(default_factory=list, max_length=32)

    def catalog(self, service):
        from .public_web import normalize

        if self.search_url:
            dest = urlsplit(normalize(self.search_url))
            if dest.scheme != "https" or dest.query or "#" in self.search_url:
                raise ValueError("请填写不带参数的 HTTPS 搜索服务地址")
        for url in self.websites:
            normalize(url)
        sources = {
            s.id: replace(s, timeout=6, retries=0)
            for s in (*POLICIES, *service.config.sources)
            if s.enabled
            and s.collector == "webplus"
            and s.url.startswith("https://")
            and urlsplit(s.url).hostname.endswith(".seu.edu.cn")
        }
        for item in self.custom:
            src = item.source()
            if any(s.url == src.url for s in sources.values()):
                raise ValueError("栏目地址重复")
            sources[src.id] = replace(src, timeout=6, retries=0)
        return sources


class Library:
    def __init__(self, service, root=ROOT, http=None, scope=None):
        self.service = service
        self.root = root
        self.http = http or HttpClient()
        self.scope = Scope.model_validate({} if scope is None else scope)
        sources = self.scope.catalog(service)
        self.sources = {
            k: v
            for k, v in sources.items()
            if self.scope.selected is None or k in self.scope.selected
        }
        self.docs = {}
        self.read = {}
        self.ocr = None
        self.requests = 0
        self.request_limit = 10
        self.hits = 0

    def fetch(self, url, s, age):
        if (
            not self.scope.online
            or s.id not in self.sources
            or urlsplit(url).scheme != "https"
            or urlsplit(url).netloc != urlsplit(s.url).netloc
        ):
            raise ValueError("只允许访问来源同站的公开文档")
        file = self.root / "index" / (key(url.encode()) + ".json")
        if self.scope.cache and file.exists():
            m = json.loads(file.read_bytes())
            blob = self.root / "raw" / m["hash"]
            if time.time() - m["fetched"] < age and blob.exists():
                self.hits += 1
                return blob.read_bytes(), m
        if self.requests >= self.request_limit:
            raise ValueError("已达联网预算")
        self.requests += 1
        data = self.http.get(url, s)
        m = {"url": url, "hash": key(data), "fetched": int(time.time())}
        store(self.root / "raw" / m["hash"], data)
        store(file, json.dumps(m).encode())
        return data, m

    def add(self, title, url, **extra):
        ref = "D" + key((extra.get("notice") or url).encode())[:12]
        self.docs[ref] = dict(title=clean(title), url=url, **extra)
        return ref

    def local(self, terms, ids=()):
        if not self.scope.local:
            return []
        found = []
        for n in self.service.storage.connection.execute(
            "SELECT id,source_id,title,url,content,summary,published_at,metadata FROM notices ORDER BY published_at DESC"
        ):
            if self.scope.selected is not None and n["source_id"] not in self.sources:
                continue
            body = n["content"] or n["summary"] or ""
            score = rank(terms, n["title"], body)
            if ids and n["id"] not in ids:
                continue
            if not ids and terms and score < 1:
                continue
            ref = self.add(
                n["title"],
                n["url"],
                notice=n["id"],
                origin=n["source_id"],
                attachments=json.loads(n["metadata"] or "{}").get("attachments", []),
                text=body,
                kind="通知正文" if n["content"] else "仅标题或摘要",
                published=n["published_at"],
            )
            found.append(
                (
                    score,
                    {
                        "ref": ref,
                        "title": clean(n["title"]),
                        "published": n["published_at"],
                        "body": bool(n["content"]),
                    },
                )
            )
        return [x for _, x in sorted(found, key=lambda v: -v[0])[:10]]

    def cached(self, terms, *, handles=None):
        if not self.scope.cache:
            return []
        # Only files indexed by this adapter; neither paths nor URLs come from the model.
        found = {}
        for f in (self.root / "documents").glob("*.json"):
            try:
                d = json.loads(f.read_bytes())
                if d.get("origin"):
                    if d["origin"] not in self.sources:
                        continue
                elif self.scope.selected is not None:
                    # Legacy snapshots lack column provenance. Never infer it from a shared host.
                    continue
                if not ARTICLE_PATH.fullmatch(urlsplit(d["url"]).path):
                    continue
                if not any(
                    urlsplit(s.url).netloc == urlsplit(d["url"]).netloc
                    for s in self.sources.values()
                ):
                    continue
                if d["url"] in found and found[d["url"]]["fetched"] >= d["fetched"]:
                    continue
                found[d["url"]] = d
            except (KeyError, ValueError, OSError):
                continue
        results = []
        for d in found.values():
            score = rank(terms, d["title"], " ".join(p["text"] for p in d["pages"]))
            if terms and score < 1:
                continue
            ref = "C" + key(d["url"].encode())[:12]
            if handles is not None and ref not in handles:
                continue
            self.docs[ref] = {**d, "kind": "历史官网快照"}
            results.append(
                (score, {"ref": ref, "title": d["title"], "fetched": d["fetched"]})
            )
        return [x for _, x in sorted(results, key=lambda v: -v[0])[:10]]

    def resume(self, handles):
        # Resolve only stable identifiers derived from the local catalog. Never accept paths.
        if (
            not isinstance(handles, list)
            or len(handles) > 16
            or any(
                not isinstance(h, str) or not re.fullmatch("[CD][0-9a-f]{12}", h)
                for h in handles
            )
        ):
            raise ValueError("上轮材料编号无效")
        web = {h for h in handles if h.startswith("C")}
        if web:
            self.cached([], handles=web)
        if self.scope.local and len(web) != len(handles):
            ids = [
                r["id"]
                for r in self.service.storage.connection.execute(
                    "SELECT id FROM notices"
                )
                if "D" + key(r["id"].encode())[:12] in handles
            ]
            if ids:
                self.local([], ids)
        return [
            {
                "number": i,
                "ref": h,
                "title": self.docs[h]["title"],
                "fetched": self.docs[h].get("fetched"),
            }
            for i, h in enumerate(handles, 1)
            if h in self.docs
        ]

    def online(self, source, terms):
        if not self.scope.online or source not in self.sources:
            raise ValueError("未知栏目，请先查看栏目表")
        s = self.sources[source]
        data, m = self.fetch(s.url, s, 1800)
        found = {}
        for n in html_tree(data).root.walk():
            if n.tag != "a":
                continue
            url = public_article_url(n.attrs.get("href") or "", s)
            title = clean(n.attrs.get("title") or n.text())
            if not url or not ARTICLE_PATH.fullmatch(urlsplit(url).path) or not title:
                continue
            score = rank(terms, title)
            if terms and score < 1:
                continue
            ref = self.add(title[:160], url, source=s.id)
            found[ref] = (score, {"ref": ref, "title": title[:160]})
        return [x for _, x in sorted(found.values(), key=lambda v: -v[0])[:12]]

    def pdf(self, raw):
        import pypdfium2 as pdf

        pages = []
        needs_ocr = False
        with pdf.PdfDocument(raw) as doc:
            for i in range(min(10, len(doc))):
                page = doc[i]
                text = page.get_textpage().get_text_range()
                method = "PDF"
                if len(text.strip()) < 24:
                    try:
                        from rapidocr_onnxruntime import RapidOCR
                    except (ImportError, OSError):
                        needs_ocr = True
                        pages.append(
                            {"page": i + 1, "method": method, "text": clean(text)}
                        )
                        page.close()
                        continue

                    if self.ocr is None:
                        self.ocr = RapidOCR(
                            intra_op_num_threads=2, inter_op_num_threads=1
                        )
                    scale = min(2.0, 1700 / max(page.get_size()))
                    image = page.render(scale=scale).to_pil()
                    lines, _ = self.ocr(image, use_cls=False)
                    lines = lines or []
                    # Scanned handbooks often show two facing pages. Preserve their reading order.
                    mid = image.width / 2
                    if (
                        image.width > image.height
                        and len(lines) > 10
                        and sum(
                            min(v[0] for v in x[0]) < mid < max(v[0] for v in x[0])
                            for x in lines
                        )
                        < len(lines) * 0.08
                    ):
                        lines.sort(key=lambda x: sum(v[0] for v in x[0]) / 4 > mid)
                    text = "".join(x[1] for x in lines)
                    method = "OCR"
                pages.append({"page": i + 1, "method": method, "text": clean(text)})
                page.close()
            result = {"pages": pages, "truncated": len(doc) > 10}
            if needs_ocr:
                result["warning"] = "扫描页可能缺字。请安装或检查 OCR 扩展后重试。"
            return result

    def article(self, d):
        s = self.sources[d["source"]]
        raw, meta = self.fetch(d["url"], s, 86400)
        tree = html_tree(raw)
        body = next(
            (n for n in tree.root.walk() if has_class(n, s.content_classes)), None
        )
        if not body:
            raise ValueError("未找到公开正文")
        pages = [{"page": 0, "method": "网页", "text": clean(body.text())}]
        from .public_web import attachment_urls

        d["attachments"] = attachment_urls(body.walk(), d["url"])
        pdf = next((u for u in d["attachments"] if urlsplit(u).scheme == "https"
                    and urlsplit(u).netloc == urlsplit(s.url).netloc
                    and re.fullmatch(r"/_upload/[\w./-]+\.pdf", urlsplit(u).path, re.I)), None)
        labels = clean(" ".join(n.text() for n in body.walk() if n.tag == "a"))
        if d["attachments"] and labels == pages[0]["text"]:
            pages[0]["text"] = ""
        if pdf:
            address = pdf
            try:
                if self.requests >= self.request_limit:
                    raise ValueError("已达联网预算")
                self.requests += 1
                parsed = self.pdf(self.http.get(address, s))
            except Exception:
                d["warning"] = "首份 PDF 读取失败，可按附件编号重试"
            else:
                pages.extend(parsed["pages"])
                if parsed.get("warning"):
                    d["warning"] = parsed["warning"]
                d.update(pdf=address, truncated=parsed["truncated"])
        d["fetched"] = meta["fetched"]
        result = {
            "title": d["title"],
            "origin": s.id,
            "url": d["url"],
            "fetched": meta["fetched"],
            "pdf": d.get("pdf"),
            "truncated": d.get("truncated", False),
            "pages": pages if self.scope.cache else pages[:1],
            "attachments": d["attachments"],
            "warning": d.get("warning"),
        }
        store(
            self.root / "documents" / (s.id + "-" + meta["hash"] + ".json"),
            json.dumps(result, ensure_ascii=False).encode(),
        )
        return pages

    def open(self, ref, focus=""):
        d = self.docs.get(ref)
        if not d:
            raise ValueError("编号无效，先检索再读取")
        if "pages" not in d:
            d["pages"] = (
                self.article(d)
                if "source" in d
                else [{"page": 0, "method": d["kind"], "text": clean(d["text"])}]
            )
        pages = []
        for page in d["pages"]:
            text = page["text"].strip()
            if not page["page"] and d.get("attachments") and re.fullmatch(
                    r"[^。！？\n]{1,200}\.(?:pdf|docx?|xlsx?|pptx?)", text, re.I):
                continue
            if not text:
                continue
            idx = max(0, text.find(focus) - 500) if focus else 0
            pages.append(
                {**page, "text": text[idx : idx + 2600], "partial": len(text) > 2600}
            )
        for part in pages:
            shown = d.setdefault("shown", [])
            if part not in shown:
                shown.append(part)
        self.read[ref] = d
        return {
            "ref": ref,
            "title": d["title"],
            "kind": d.get("kind", "官网"),
            "warning": d.get("warning"),
            "fetched": d.get("fetched"),
            "pages": pages,
            "truncated": d.get("truncated", False),
        }


def excerpts(shown, question):
    """Rank only spans actually sent to the model. Never synthesize a quote."""
    query = set(re.findall(r"(?=([一-鿿]{2}))", question))
    output = []
    for page in shown:
        text = page["text"]
        for match in re.finditer(r"[^。！？]+[。！？]?", text):
            line = match.group().strip()
            score = sum(token in line for token in query)
            if not score or not line:
                continue
            score += sum(
                2
                for word in (
                    "发放",
                    "公示",
                    "奖励标准",
                    "奖励金额",
                    "申请",
                    "截止",
                    "资格",
                    "费用",
                )
                if word in line and word in question
            )
            output.append(
                (
                    score,
                    {
                        "page": page["page"],
                        "method": page["method"],
                        "quote": line[:230],
                    },
                )
            )
    return [v for _, v in sorted(output, key=lambda item: -item[0])[:3]]
