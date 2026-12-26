"""Model-owned output schema and evidence validation; no network or persistence."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, time
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator


class AnalysisValidationError(ValueError):
    """Messages contain schema paths only, never untrusted model text."""


def nonblank(value):
    if not value.strip():
        raise ValueError("文本须非空白")
    return value


Text = Annotated[str, Field(min_length=1), AfterValidator(nonblank)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def fail(path, hint=None):
    suffix = f"；{hint}" if hint else ""
    raise AnalysisValidationError(f"不符合分析契约: {path}{suffix}")


def strict_json(text):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                fail("$.duplicate_key")
            result[key] = value
        return result

    def constant(_):
        fail("$.nonfinite")

    try:
        return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)
    except (ValueError, TypeError, RecursionError) as exc:
        if isinstance(exc, AnalysisValidationError):
            raise
        fail("$.json")


def supported_dates(text):
    result = set()
    pattern = r"(?<!\d)(\d{4})\s*[年/.\-]\s*(\d{1,2})\s*[月/.\-]\s*(\d{1,2})(?:日|(?!\d))"
    for year, month, day in re.findall(pattern, text):
        try:
            result.add(date(int(year), int(month), int(day)).isoformat())
        except ValueError:
            continue
    return result


def supported_times(text):
    result = set()
    for hour, minute, second in re.findall(
        r"(?<!\d)(\d{1,2})[:：](\d{2})(?:[:：](\d{2}))?(?!\d)", text
    ):
        try:
            parsed = time(int(hour), int(minute), int(second or 0))
            result.add(parsed.isoformat(timespec="seconds" if second else "minutes"))
        except ValueError:
            continue
    return result


def supported_offsets(text):
    result = set(re.findall(r"[+-]\d{2}:\d{2}", text))
    for sign, hour, minute in re.findall(
        r"(?:UTC|GMT)\s*([+-])(\d{1,2})(?::(\d{2}))?", text
    ):
        result.add(f"{sign}{int(hour):02d}:{int(minute or 0):02d}")
    if "北京时间" in text or "中国标准时间" in text:
        result.add("+08:00")
    if re.search(r"\bUTC\b(?!\s*[+-])|\bGMT\b(?!\s*[+-])", text):
        result.add("Z")
        result.add("+00:00")
    return result


def absent(value):
    return value is None or (
        isinstance(value, str)
        and value.strip() in {"", "未提及", "未说明", "未知", "没", "无"}
    )


class SparseModel(StrictModel):
    """Normalize missing values only for declared fields with defaults."""

    @model_validator(mode="before")
    @classmethod
    def normalize(cls, data):
        if not isinstance(data, dict):
            return data
        out = dict(data)
        for key, field in cls.model_fields.items():
            if field.is_required() or key not in out:
                continue
            if absent(out[key]):
                del out[key]
            elif isinstance(out[key], list):
                out[key] = [v for v in out[key] if not absent(v)]
        return out


class When(SparseModel):
    raw: Text
    state: Literal["known", "pending", "relative", "conflict", "unresolved"] = (
        "unresolved"
    )
    value: str | None = None

    @model_validator(mode="before")
    @classmethod
    def missing_state(cls, data):
        if (
            isinstance(data, dict)
            and absent(data.get("state"))
            and not absent(data.get("value"))
        ):
            return {**data, "state": "known"}
        return data

    @model_validator(mode="after")
    def missing_date(self):
        if self.state == "known" and self.value is None:
            self.state = "unresolved"
        return self


class TimeNode(SparseModel):
    name: Text = "时间"
    time: When


class Facets(SparseModel):
    学科主题: list[Text] = Field(default_factory=list)
    文档体裁: list[Text] = Field(default_factory=list)
    沟通行为: list[Text] = Field(default_factory=list)
    业务对象: list[Text] = Field(default_factory=list)
    生命周期: list[Text] = Field(default_factory=list)
    参与属性: list[Text] = Field(default_factory=list)


class Fact(StrictModel):
    field: Literal[
        "发布机构",
        "地点",
        "主讲人",
        "预约方式",
        "签到方式",
        "申请条件",
        "费用",
        "资助",
        "组队与赛项",
        "成果要求",
        "SRTP学分",
        "文化素质学分",
        "第二课堂学分",
    ]
    quote: Text


class Matter(SparseModel):
    facets: Facets | None = None
    facts: list[Fact] = Field(default_factory=list)
    name: Text = "事项名称未提及"
    category: (
        Literal[
            "competition",
            "academic_research",
            "international_exchange",
            "lecture",
            "campus_activity",
            "awards_scholarships",
            "academic_affairs",
            "student_development",
            "student_services",
            "other",
        ]
        | None
    ) = None
    tags: list[Text] = Field(default_factory=list)
    description: Text = "未提供事项简介"
    time_nodes: list[TimeNode] = Field(default_factory=list)
    evidence_refs: list[Text] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def omit_missing_evidence(cls, data):
        if not isinstance(data, dict):
            return data
        out = dict(data)
        if isinstance(out.get("facts"), list):
            out["facts"] = [
                f
                for f in out["facts"]
                if not isinstance(f, dict)
                or set(f) - {"quote", "field"}
                or (not absent(f.get("quote")) and not absent(f.get("field")))
            ]
        if isinstance(out.get("time_nodes"), list):

            def empty_node(node):
                if not isinstance(node, dict) or set(node) - {"name", "time"}:
                    return False
                t = node.get("time")
                return absent(t) or (
                    isinstance(t, dict)
                    and not set(t) - {"raw", "state", "value"}
                    and absent(t.get("raw"))
                )

            out["time_nodes"] = [n for n in out["time_nodes"] if not empty_node(n)]
        return out


class AnalysisOutput(SparseModel):
    matters: list[Matter]
    matches: list[Text] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def empty_matters(cls, data):
        if isinstance(data, dict) and "matters" in data:
            items = data["matters"]
            if absent(items):
                return {**data, "matters": []}
            if isinstance(items, list):
                return {**data, "matters": [m for m in items if not absent(m) and m != {}]}
        return data


def validate_when(t):
    if t.state != "known":
        if t.value is not None:
            fail("未确定时间不能填值")
        return
    dates = supported_dates(t.raw)
    for year, month, day in re.findall(
        r"(\d{4})年\d{1,2}月\d{1,2}日?(?:\d{1,2}[:：]\d{2})?\s*(?:至|到|—|–|~|-)\s*(\d{1,2})月(\d{1,2})日",
        t.raw,
    ):
        dates.add(f"{year}-{int(month):02}-{int(day):02}")
    value = t.value or ""
    if not dates:
        fail("引文没有完整日期，缺年用 unresolved 和 null")
    if value[:10] not in dates:
        fail("归一日期不在引文中")
    if not re.fullmatch(
        r"\d{4}-\d\d-\d\d(?:T\d\d:\d\d(?::\d\d)?(?:Z|[+-]\d\d:\d\d)?)?", value
    ):
        fail("仅允许 ISO 单日或时刻，区间需拆为两个节点")
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        fail("无效时间")
    if "T" in value:
        clock, offset = re.fullmatch(r"([\d:]+)(.*)", value[11:]).groups()
        if clock not in supported_times(t.raw) or (
            offset and offset not in supported_offsets(t.raw)
        ):
            fail("时刻或时区无依据")


def validate_analysis(value, context):
    parsed = AnalysisOutput.model_validate(value, strict=True)
    fields = [context["notice"].get(k) or "" for k in ("title", "summary", "content")]
    if not fields[-1]:
        fail("请先读取正文")
    if set(parsed.matches) - set(context.get("preferences") or []):
        fail("偏好没有依据")
    errors = []
    for i, item in enumerate(parsed.matters):
        base = f"matters[{i}]"
        def check(path, quote):
            if not any(quote in field for field in fields):
                compact = lambda v: re.sub(r"\s+", "", v)
                reason = "空白差异" if any(compact(quote) in compact(f) for f in fields) else "非连续原文"
                errors.append(f"{base}.{path}: {reason}")
        for j, quote in enumerate(item.evidence_refs):
            check(f"evidence_refs[{j}]", quote)
        for j, fact in enumerate(item.facts):
            check(f"facts[{j}].quote", fact.quote)
            if fact.field.endswith("学分"):
                from .profile import facts_from
                if fact.field not in facts_from(fact.quote):
                    errors.append(f"{base}.facts[{j}].field: 学分类型与原文不一致")
        for j, node in enumerate(item.time_nodes):
            check(f"time_nodes[{j}].time.raw", node.time.raw)
            try:
                validate_when(node.time)
            except AnalysisValidationError as exc:
                errors.append(f"{base}.time_nodes[{j}].time.value: {exc}")
    if errors:
        raise AnalysisValidationError("；".join(errors[:30]))
    return parsed.model_dump()
