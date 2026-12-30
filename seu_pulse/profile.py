"""Private, deterministic presentation policy. No network, model, or implicit user history."""

import json
import re
from datetime import datetime
from pathlib import Path

from .models import digest

PROFILE_PATH = Path("data/runtime/profile.json")
AXES = {
    "学科主题": "人工智能|多智能体|智能体|(?<![A-Za-z])(?:AI|LLM)(?![A-Za-z])|计算机|数学|统计|算法|物理|化学|机器人|机械|建筑|土木|能源|交通|工程|电子|电气|材料|生命科学|医学|药学|公共卫生|法学|经济|管理|外语|哲学|历史|文学|人文|艺术|社会科学|科技伦理",
    "文档体裁": "招募公告|申请指南|申报指南|通知|公示|预告|政策|办法|喜报|回顾|细则|公告|名单",
    "沟通行为": "邀请|告知|要求|指导|修订|招募|征集|申报|报名|补交|提交|取消|延期",
    "业务对象": "SRTP|竞赛|科研项目|奖学金|助学金|交流项目|访学项目|交换项目|暑校|讲座|报告会|培养方案|导师交流|书院际交流|参访|实践活动|科研训练",
    "生命周期": "计划|申报|报名|审核|选拔|公布|公示|录取|执行|完成|结题|延期|取消|变更|补充",
    "参与属性": "本科生|硕士研究生|博士研究生|研究生|硕士生|博士生|大[一二三四五]|研[一二三四]|博[一二三四五]|20[0-9]{2}级|组队|预约|签到|学分|报名|费用|资格|申请条件|年级|专业|学院审核",
}
FACTS = {
    "发布机构": "发布单位|发布部门|发布机构",
    "地点": "地点|场地|腾讯会议|线上平台",
    "主讲人": "主讲|演讲人|报告人|讲者",
    "预约方式": "预约|报名方式|报名链接|报名入口",
    "签到方式": "签到|签退",
    "申请条件": "申请条件|面向|仅限|年级|本科生|绩点|GPA|申请资格|参赛资格",
    "费用": "费用|学费|自费|报名费|免费|元/人",
    "资助": "奖学金|资助|减免|差旅补贴",
    "组队与赛项": "组队|赛道|赛项|参赛队|选拔",
    "成果要求": "成果要求|作品提交|参赛作品|结题要求",
    "SRTP学分": "(?:SRTP|课外研学)[^。；;]{0,24}(?:学分|认定|计入)|学分[^。；;]{0,10}SRTP",
    "文化素质学分": "文化素质(?:教育)?[^。；;]{0,20}(?:学分|认定|计入)",
    "第二课堂学分": "第二课堂[^。；;]{0,20}(?:学分|认定|计入)",
}
CHANGE = r"取消(?:举办|活动|讲座|报名|比赛|通知|公告|$)|延期|改期|推迟|提前至|时间调整|地点(?:调整|变更|改为)|更换场地|截止(?:时间|日期)?(?:调整|变更|修改|延长)|延长.{0,12}截止"
RESULT = r"录取名单|获奖公示|名单公示|结果公示|拟录取|入选名单|成绩公示|评选结果|公示"
ACTION = r"补交|补充材料|提交材料|提交申请|确认参加|办理手续|报名|预约|签到|学分|申报|申请截止|请于|须于"


def load_profile(path=PROFILE_PATH):
    return json.loads(path.read_bytes()) if path.exists() else None


def hit(word, text):
    if word.isascii():
        return bool(
            re.search(r"(?<![A-Za-z])" + re.escape(word) + r"(?![A-Za-z])", text, re.I)
        )
    return word.casefold() in text.casefold()


def facts_from(text):
    # Keep quotes intact. A mention is not proof that credit is awarded.
    parts = re.split(r"[。；;\n]", text)
    out = {}
    for label, pattern in FACTS.items():
        for part in parts:
            if (
                label.endswith("学分")
                and sum(
                    bool(re.search(k, part, re.I))
                    for k in ("SRTP|课外研学", "文化素质", "第二课堂")
                )
                > 1
            ):
                continue
            match = re.search(pattern, part, re.I)
            if match:
                out[label] = part[max(0, match.start() - 24) : match.end() + 85].strip()
                break
    return out


def project(title):
    match = re.search(r"(20\d\d)年?度?([^，。]{0,12}?)SRTP", title, re.I)
    if match:
        return (
            match[1]
            + "-"
            + ("校院级" if "校院" in match[2] else match[2].strip())
            + "SRTP"
        )
    return re.sub(
        r"关于|的?(?:补充|调整|更正|延期|取消)?(?:通知|公告)$|[\s《》]", "", title
    ).strip()


def changes(previous, title, body):
    if not previous and (
        re.search(CHANGE, title) or re.search(r"^(?:关于)?取消", title)
    ):
        return "发布了变更通知"
    if not previous:
        return ""
    if previous["title"] != title and re.search("取消|延期|变更|调整", title):
        return "标题变更"
    if not previous["content"] or not body:
        return ""

    def keys(text):
        return set(
            re.findall(
                r"(?:地点|场地|截止|时间|取消|改期|延期|推迟)[^。；;]{0,42}|\d{1,2}月\d{1,2}日|\d{1,2}[:：]\d{2}|\d{4}-\d{2}-\d{2}",
                text,
            )
        )

    return (
        "原文时间、地点或安排有变，请核对"
        if keys(previous["content"]) != keys(body)
        else ""
    )


def expired(items, now):
    """A date is inclusive. Only timestamps with an explicit offset expire within a day."""
    passed = []
    for item in items:
        for node in item["time_nodes"]:
            name = node["name"]
            if not (
                re.search(
                    "截止|截至|活动|举行|举办|开讲|讲座|报告|宣讲|会议|比赛|竞赛|开幕|闭幕|发生|面试|考试|答辩|签到|培训|演出|上课|开课|开营|结营|报到|开展",
                    name,
                )
                and not re.search(
                    "发布|落款|修订|往年|出生|历史|(?:报名|申请|预约|申报)(?:开放|开始)",
                    name,
                )
            ):
                continue
            t = node["time"]
            if t.get("state") in ("pending", "conflict", "unresolved", "relative"):
                return False
            if not t.get("value"):
                continue
            point = datetime.fromisoformat(t["value"].replace("Z", "+00:00"))
            passed.append(point <= now if point.tzinfo else point.date() < now.date())
    return bool(passed) and all(passed)


def timing(items, now):
    deadlines = []
    prompts = []
    for m in items:
        for n in m["time_nodes"]:
            v = n["time"]["value"]
            if not v:
                continue
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
            days = (dt.date() - now.date()).days
            hours = (dt - now).total_seconds() / 3600 if dt.tzinfo else None
            if (hours is not None and hours <= 0) or (hours is None and days < 0):
                continue
            soon = hours <= 24 if hours is not None else days == 0
            if n["name"].endswith("截止"):
                if hours is not None:
                    deadlines.append(hours)
                if soon:
                    prompts.append(n["name"] + " " + v)
            elif soon and re.search(
                "活动开始|讲座开始|开讲|报告开始|活动时间", n["name"]
            ):
                prompts.append(n["name"] + " " + v)
    h = min(deadlines, default=None)
    urgency = (
        "未知"
        if h is None
        else "极高"
        if h <= 24
        else "高"
        if h <= 72
        else "中"
        if h <= 168
        else "低"
    )
    return urgency, prompts


def decide(row, profile, now, previous=None, blocked=()):
    title = row["title"]
    body = row["content"] if row.get("body") else None
    text = title + "。" + (row["content"] or "")
    axes = {
        k: list(dict.fromkeys(re.findall(pattern, text, re.I)))[:12]
        for k, pattern in AXES.items()
    }
    facts = facts_from(text)
    for m in row["matters"]:
        for key, values in (m.get("facets") or {}).items():
            axes[key] = list(dict.fromkeys(axes[key] + values))
        for fact in m.get("facts", []):
            facts[fact["field"]] = fact["quote"]
    labels = " ".join(
        x
        for m in row["matters"]
        for values in (m.get("facets") or {}).values()
        for x in values
    )
    subject = title + " " + labels
    if "书院" in text:
        axes["业务对象"].append("书院活动")
        axes["业务对象"].extend(
            k
            for k in (
                "导师交流",
                "人文讲座",
                "文化素质教育",
                "书院际交流",
                "学术活动",
                "参访实践",
            )
            if k in text
        )
    matched = []
    for band in ("highest", "high", "medium"):
        for group, words in profile[band].items():
            scope = subject if band != "medium" else text
            word = next((w for w in words if hit(w, scope)), None)
            if (
                not word
                and band == "highest"
                and re.search("招募|赛道|赛项|课题|参赛|研究方向|招收", text)
            ):
                word = next((w for w in words if hit(w, text)), None)
            if word:
                matched.append((band, group + " · " + word))
    reasons = row["matches"] + [v for _, v in matched]
    gaps = []
    if not body:
        gaps.append("正文不可读，仅依据标题或官网摘要")
    if row["status"] == "stale":
        gaps.append("原文已更新，旧分析已停用")
    if row["status"] in ("failed", "claimed"):
        gaps.append("结构化分析失败或中断")
    year = str(profile["education"].get("enrollment_year") or "")
    eligible = "未明确"
    restriction = re.search(
        r"(?:仅限|仅面向|限)(20\d\d)级(?:本科生|硕士研究生|博士研究生|硕士生|博士生|研究生|学生|同学)",
        text,
    )
    if (
        year
        and restriction
        and not re.search(
            r"及以上|及以下|[、和或]20", text[restriction.end() : restriction.end() + 6]
        )
    ):
        eligible = (
            "年级匹配，仍需核对其他条件"
            if restriction[1] == year
            else "明确限定其他年级"
        )
    elif year and year + "级" in text:
        eligible = "提及本年级，需核对其他条件"
    targeted = re.search(r"(20\d\d)级(?:新生|(?:本科生)?人才培养方案)", title)
    if year and targeted and targeted[1] != year:
        eligible = "明确限定其他年级"
    edu = profile["education"]
    degree = edu.get("degree", "")
    degree_types = {
        "本科": "本科",
        "本科生": "本科",
        "硕士": "硕士",
        "硕士生": "硕士",
        "硕士研究生": "硕士",
        "研究生": "研究生",
        "博士": "博士",
        "博士生": "博士",
        "博士研究生": "博士",
    }
    restrictions = re.findall(
        r"(?:仅限|仅面向|只面向)(?:全日制)?(?:20\d{2}级)?(本科生|博士研究生|硕士研究生|硕士生|博士生|研究生)(?=报名|参加|申请|申报|。|；|$)",
        text,
    )
    if degree in degree_types and len(restrictions) == 1:
        target = degree_types[restrictions[0]]
        current = degree_types[degree]
        if current != target and not (
            "研究生" in (target, current) and "本科" not in (target, current)
        ):
            eligible = "明确限定其他培养层次"
    checks = [
        edu[k]
        for k in ("college", "major", "grade", "degree")
        if edu.get(k) and edu[k] in text
    ]
    if checks:
        row["audience_evidence"] = checks
    if re.search(r"报名|申请|申报|招募|选拔|竞赛|访学", text) and eligible == "未明确":
        gaps.append("年级或参与资格待核实")
    if any(
        n["time"]["state"] == "conflict"
        for m in row["matters"]
        for n in m["time_nodes"]
    ):
        gaps.append("时间冲突")
    result = bool(re.search(RESULT, title))
    tracked = any(w and hit(w, title) for w in profile.get("registered_projects", []))
    follow = tracked or bool(
        re.search("补交|提交材料|补充材料|办理手续|确认参加|需提交", text)
    )
    if result and not follow:
        gaps.append("名单与本人关系待核实")
    if tracked:
        reasons.append("已登记参与项目")
    if previous and not previous["content"] and not body:
        previous = dict(previous, content=previous.get("summary"))
        body_for_comparison = row["content"]
    else:
        body_for_comparison = body
    changed = changes(previous, title, body_for_comparison)
    date_text = row.get("changed_at") if previous else row.get("published")
    if (
        changed
        and date_text
        and (now.date() - datetime.fromisoformat(date_text).date()).days > 1
    ):
        changed = ""
    if result and not follow:
        reasons.append("未确认涉及本人")
    urgency, prompts = timing(row["matters"], now)
    high = bool(row["matches"] or tracked or any(b != "medium" for b, _ in matched))
    valuable = high or bool(matched) or bool(re.search(ACTION, text)) or result
    exclude = next(
        (w for w in [*blocked, *profile["exclusions"]] if hit(w, title)), None
    )
    if result and follow:
        exclude = None
    if result and not follow:
        high = False
    if eligible in ("明确限定其他年级", "明确限定其他培养层次") and not tracked:
        exclude = eligible
    if not body and exclude and not (result and follow):
        high = False
        gaps.append("标题疑似回顾或宣传，未核实正文")
    if not body or "时间冲突" in gaps:
        exclude = None
    if not body and not tracked and not matched and not row["matches"]:
        high = False
    if (
        row.get("published")
        and not row.get("upcoming")
        and not changed
        and not tracked
        and not gaps
    ):
        age = (now.date() - datetime.fromisoformat(row["published"]).date()).days
        if age > 90 and re.search("讲堂|讲座|辅导|答疑室|选拔测试", title) and body:
            exclude = "往期活动"
    if "时间冲突" in gaps:
        urgency, prompts = "未知", []
    if exclude or (not valuable and not gaps and not changed):
        level = "L3"
        reasons.append(exclude or "未匹配关注或行动条件")
    else:
        level = "L1" if high or (result and follow) else "L2"

    if not changed and (
        exclude or not valuable or "标题疑似回顾或宣传，未核实正文" in gaps
    ):
        prompts = []
    if changed or (prompts and level != "L3"):
        level = "L0"
    importance = "低" if exclude else "高" if high else "中" if valuable else "未知"
    if "时间冲突" in gaps:
        row.update(upcoming="", past=False)
    if not reasons and valuable:
        reasons.append("有参与或办理信息")
    axes["业务对象"] = list(dict.fromkeys(axes["业务对象"]))
    ended = "时间冲突" not in gaps and expired(row["matters"], now)
    if ended:
        reasons.append("最后一个已知截止或活动时间已过")
    row.update(
        expired=ended,
        level=level,
        importance=importance,
        urgency=urgency,
        gaps=gaps,
        facets=axes,
        facts=facts,
        eligibility=eligible,
        project=project(title),
        matches=reasons,
        alerts=([changed] if changed else []) + prompts,
        decision="静默存档" if level == "L3" else "待核实" if gaps else "保留",
        important=not ended
        and level in ("L0", "L1")
        and (row["handling"] == "pending" or bool(changed)),
    )
    return row


def local_nodes(text):
    """Extract only explicit full dates with a nearby event marker, never infer a year."""
    nodes = []
    for clause in re.split(r"[。；;\n]", text):
        for match in re.finditer(
            r"(?<!\d)(20\d\d)[年./-](\d{1,2})[月./-](\d{1,2})日?(?:\s*(?:上午|下午|晚上)?\s*(\d{1,2})[:：](\d{2}))?",
            clause,
        ):
            left = clause[max(0, match.start() - 28) : match.start()]
            # 后一个日期有独立的活动标记时，不沿用前半句的截止标记。
            tail = re.split(r"[,，]", left)[-1]
            if re.search(r"活动日期|(?:活动|讲座|报告|会议|比赛|培训|面试|考试|开讲|宣讲|举办|演出)时间", tail):
                left = tail
            right = clause[match.end() : match.end() + 12]
            if re.search("截止|截至|最晚", left) or re.match(
                r"\s*(?:前|截止|之前)", right
            ):
                name = (
                    next(
                        (
                            x
                            for x in (
                                "学院审核",
                                "校内申请",
                                "报名",
                                "预约",
                                "申请",
                                "审核",
                                "提交",
                            )
                            if x in left
                        ),
                        "办理",
                    )
                    + "截止"
                )
            elif re.search(
                "活动日期|讲座时间|活动时间|开讲时间|报告时间|会议时间|比赛时间|宣讲时间|举办时间|演出时间|面试时间|考试时间|培训时间",
                left,
            ) or re.match(r"\s*(举行|举办|开讲|开展)", right):
                name = "活动开始"
            else:
                continue
            year, month, day, h, m = match.groups()
            try:
                dt = datetime(int(year), int(month), int(day), int(h or 0), int(m or 0))
            except ValueError:
                continue
            v = dt.date().isoformat()
            if h and not (int(h) <= 12 and re.search("下午|晚上", match[0])):
                v = dt.isoformat(timespec="minutes") + (
                    "+08:00" if "北京时间" in left else ""
                )
            nodes.append(
                dict(
                    name=name,
                    time=dict(raw=left + match[0] + right, state="known", value=v),
                )
            )
    return nodes


def consolidate(rows):
    seen = set()
    groups = {}
    kept = []
    for r in sorted(rows, key=lambda r: (r["first_seen"], r["id"])):
        identity = (
            digest([r["title"], r["content"]]) if r["content"] else r["url"] or r["id"]
        )
        if identity in seen:
            continue
        seen.add(identity)
        kept.append(r)
        groups.setdefault(r["project"], []).append(r)
    for group in groups.values():
        for r in group:
            r["related"] = [
                {"title": other["title"], "url": other["url"]}
                for other in group
                if r != other
            ]
            if any(
                other["source"] != r["source"]
                and other["title"] == r["title"]
                and other["content"] != r["content"]
                for other in group
            ):
                r["gaps"].append("不同来源同名通知内容不一致")
                r.update(
                    decision="待核实",
                    urgency="未知",
                    upcoming="",
                    past=False,
                    alerts=[],
                )
                if r["level"] != "L1":
                    r.update(level="L2", important=False)
            r["event_id"] = digest([r["id"], r["revision_count"], r["alerts"]])
            del r["body"]
    return kept
