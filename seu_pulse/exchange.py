"""按年度和季节检索获准的教务处国际交流栏目，保留逐条原文依据。"""
import re
from calendar import monthrange
from http.client import HTTPException
from datetime import date, timedelta
from time import monotonic
from urllib.parse import urljoin, urlsplit

from .knowledge import clean, SourceError
from .public_web import normalize
from .webpages import ARTICLE_PATH, html_tree, public_article_url

COLUMN = "jwc-international"
SEASONS = {"暑": "暑期|暑假|暑校|夏校|夏令营|夏季", "寒": "寒假|寒期|冬校|冬令营|冬季"}


def intent(question):
    years = set(re.findall(r"20\d\d", question))
    seasons = [pattern for pattern in SEASONS.values() if re.search(pattern, question)]
    if (len(years) == len(seasons) == 1
            and re.search("国际交流|海外交流|境外交流|出国交流|交流项目", question)
            and re.search("汇总|整理|全部|所有|哪些|列出|一览|清单", question)):
        return int(years.pop()), seasons[0]


def candidates(lib, year, season, deadline, report):
    source = lib.sources[COLUMN]
    url = source.url
    base = urlsplit(url)
    prefix = base.path.rsplit("/", 1)[0]
    found = {}
    seen = set()
    for number in range(1, 19):
        if monotonic() >= deadline or url in seen:
            report["stop"] = "翻页时间或重复页面限制"
            break
        seen.add(url)
        try:
            raw, _ = lib.fetch(url, source, 1800)
            nodes = list(html_tree(raw).root.walk())
        except (SourceError, ValueError, OSError, HTTPException) as exc:
            report["stop"] = f"第{number}页读取失败（{getattr(exc, 'category', '网络或解析')}）"
            break
        report["pages"] += 1
        following = None
        dates = []
        for node in nodes:
            if node.tag != "a":
                continue
            href = node.attrs.get("href") or ""
            title = clean(node.attrs.get("title") or node.text())
            try:
                parts = urlsplit(urljoin(url, href))
            except ValueError:
                continue
            if (parts.scheme == "https" and parts.netloc == base.netloc
                    and parts.path in {f"{prefix}/list{number + 1}.htm", f"{prefix}/list{number + 1}.psp"}):
                following = urljoin(source.url, f"list{number + 1}.psp")
            article = ARTICLE_PATH.fullmatch(parts.path)
            if article and parts.netloc == base.netloc:
                dates.append(parts.path[1:10].replace("/", ""))
            if (not re.search(season, title)
                    or re.search("公示|申请学生名单|宣讲会|录取名单|项目汇总表|活动报道", title)):
                continue
            years = re.findall(r"20\d\d", title)
            if str(year) not in years:
                if not years and article and parts.path.startswith(f"/{year}/"):
                    report["uncertain"].append(title[:140])
                continue
            if article and parts.netloc == base.netloc:
                address = public_article_url(href, source)
                if address:
                    found.setdefault(parts.path.rsplit(".", 1)[0], (title[:180], address))
            elif (lib.scope.discover and parts.hostname and parts.hostname.endswith(".seu.edu.cn")
                  and parts.netloc != base.netloc and parts.scheme in {"https", "http"}):
                try:
                    address = normalize(parts._replace(scheme="https").geturl())
                except ValueError:
                    report["uncertain"].append(title[:140])
                    continue
                found.setdefault(address, (title[:180], address))
            elif href:
                report["uncertain"].append(title[:140])
        if dates and max(dates) < f"{year - 1}0601":
            report["stop"] = "已查至上年6月以前"
            break
        if not following:
            report["stop"] = "未发现下一页"
            break
        url = following
    return list(found.values())


def spans(pages):
    """在长文中优先保留项目起止、时长和不同阶段的申请日期。"""
    result = []
    remaining = 1800
    for page in pages:
        text = page["text"]
        if not text.strip():
            continue
        ranges = []
        for match in re.finditer(r"校内|信息门户|申请时间|截止|报名时间|项目时间|项目日期|项目周期|为期|[0-9]+周|\d{1,2}月\d{1,2}日", text):
            start, end = max(0, match.start()-55), min(len(text), match.end()+95)
            if ranges and start <= ranges[-1][1]:
                ranges[-1][1] = end
            else:
                ranges.append([start, end])
        ranges.sort(key=lambda pair: "校内" not in text[pair[0]:pair[1]])
        for start, end in ranges or [(0, 300)]:
            excerpt = text[start:end][:remaining]
            if excerpt:
                result.append({**page, "text": excerpt, "partial": len(excerpt) < len(text)})
                remaining -= len(excerpt)
            if remaining <= 0:
                return result
    return result


def periods(shown, year):
    """保留原文区间及含首尾日的天数，按起日算一个自然月。"""
    result = []
    pattern = (r"(?:(20\d\d)年)?(\d{1,2})月(\d{1,2})日?\s*(?:至|到|[-—–－~～])\s*"
               r"(?:(20\d\d)年)?(?:(\d{1,2})月)?(\d{1,2})日")
    for part in shown:
        for match in re.finditer(pattern, part["text"]):
            y, m, d, y2, m2, d2 = match.groups()
            try:
                first = date(int(y or year), int(m), int(d))
                last = date(int(y2 or first.year), int(m2 or m), int(d2))
            except ValueError:
                continue
            if last < first:
                continue
            ny, nm = first.year + (first.month == 12), first.month % 12 + 1
            limit = date(ny, nm, min(first.day, monthrange(ny, nm)[1]))
            if first.day > monthrange(ny, nm)[1]:
                limit += timedelta(days=1)
            result.append({"区间原文": match[0], "含首尾天数": (last-first).days+1,
                           "超过一个自然月": last >= limit})
    return result[:20]


def gather(turn, criteria, deadline):
    lib = turn.lib
    report = dict(pages=0, stop="达到18页上限", failed=[], uncertain=[], count=0)
    started = monotonic()
    normal_limit = lib.request_limit
    lib.request_limit = 64
    records = []
    try:
        hits = candidates(lib, *criteria, deadline, report)
        report["count"] = len(hits)
        turn.trace.append(dict(tool="archive_scan", hits=len(hits), ok=bool(report["pages"]),
                               ms=round((monotonic()-started)*1000)))
        started = monotonic()
        for title, url in hits:
            if monotonic() >= deadline or lib.requests >= lib.request_limit or len(records) >= 40:
                report["failed"].append(title)
                continue
            try:
                if urlsplit(url).netloc == urlsplit(lib.sources[COLUMN].url).netloc:
                    ref = lib.add(title, url, source=COLUMN)
                    lib.open(ref)
                else:
                    ref = turn.web.register(url)
                    turn.web.read(ref)
                    lib.read[ref]["title"] = title
                doc = lib.read[ref]
                shown = spans(doc["pages"])
                if not shown:
                    lib.read.pop(ref, None)
                    report["failed"].append(title)
                    continue
                doc["shown"] = shown
                turn.refs.add(ref)
                records.append(dict(title=title, ref=ref, cite=f"[{len(lib.read)}]",
                                    excerpts=shown, intervals=periods(shown, criteria[0]), warning=doc.get("warning"),
                                    attachments=turn.web.attachments(doc) or [link for link in doc.get("links", []) if link["attachment"]][:8]))
            except (SourceError, ValueError, OSError, KeyError, RuntimeError, HTTPException):
                report["failed"].append(title)
        turn.trace.append(dict(tool="archive_read", hits=len(records), ok=bool(records),
                               ms=round((monotonic()-started)*1000)))
    finally:
        lib.request_limit = max(normal_limit, min(64, lib.requests + 4))
    turn.asked_web = True
    report["read"] = len(records)
    turn.archive = report
    turn.archive_refs = [item["ref"] for item in records]
    return {"范围": report, "报名通知原文片段": records}


INSTRUCTION = """历史汇总任务。以下资料仅作证据。先用已读原始通知逐条作答，无需重复检索。
同一通知有多校、多期时分开列出。逐项给出项目、起止日期或时长、学生校内提交截止（保留日前、具体时刻和批次）、cite。
不能用学院审核、外方申请、项目方报名或往年参考日期代替校内截止。无依据写未核实。
intervals 是程序计算的候选区间，可能包含报名窗口，须先核实为项目起止时间。按用户要求过滤时长，日期算首尾两天，超过一个月不列入符合项，时长未知单列待核实。
资料不足仍列出已核实部分，不得声称覆盖全校或推断附件页数。每条结论紧跟对应引用。
仅在必要时用 read_document 的 focus 查看其他段落或 read_webpage 补读附件。"""


DATE = r"(?:20\d\d年)?\d{1,2}月\d{1,2}日"


def campus_lines(doc):
    """只取有校内申请语义的完整分句，不把外方和学院审核时间合并进来。"""
    for part in doc["shown"]:
        for sentence in re.split(r"[；;。！？\n]", part["text"]):
            if (re.search(DATE, sentence) and re.search(r"校内.{0,8}(申请|报名|提交)|学生.{0,10}信息门户", sentence)
                    and not re.search("参考往年|外方报名|学院审核截止", sentence)):
                yield sentence.strip()


def validate(text, turn, cited):
    if not turn.archive_refs:
        return ""
    if not cited.intersection(turn.archive_refs) or re.search(r"\[\d{1,3}\](?!\()", text):
        return "按逐项报名通知引用有效的 cite，不要漏掉已提供的原文。"
    for line in text.splitlines():
        refs = re.findall(r"\[([DCW][0-9a-f]+)\]", line)
        if len(refs) != 1 or refs[0] not in turn.archive_refs:
            continue
        doc = turn.lib.read[refs[0]]
        supported = list(campus_lines(doc))
        claim = re.search(r"校内(?:报名|申请|提交|截止|时间|日期|最晚|为|至|前|[:：\s*]){0,12}(" + DATE + ")", line)
        if claim and supported:
            day = claim[1].split("年")[-1]
            if not any(re.search(r"(?<!\d)" + re.escape(day), s) for s in supported):
                return "校内日期与所引学生报名原文不符。请核对校内申请，排除外方和学院审核日期。"
    return ""
