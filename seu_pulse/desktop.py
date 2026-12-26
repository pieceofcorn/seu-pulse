"""One JSON request per process. No listener or background scheduler."""

import json
import os
import signal
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .collectors import HttpClient
from .config import load_config
from .models import convert_notice, digest, utcnow
from .profile import expired, consolidate, decide, load_profile, local_nodes
from .service import PulseService
from .webpages import DATE, parse_direct_list


class ExitLists:
    """Only discover new links at quit. Full bodies are fetched next session."""

    def __init__(self, service):
        self.service = service
        self.client = HttpClient()

    def collect(self, source):
        items = parse_direct_list(self.client.get(source.url, source), source)
        return [
            item
            for item in items
            if self.service.get_notice(
                convert_notice(item, source.id, source.category, utcnow())[1].id
            )
            is None
        ]


def publication(row):
    if row["published_at"]:
        return datetime.fromisoformat(row["published_at"]).astimezone(LOCAL).isoformat()
    match = DATE.search(json.loads(row["metadata"]).get("raw_published_at") or "")
    if match:
        try:
            return date(*map(int, match.groups())).isoformat()
        except ValueError:
            pass
    return ""


LOCAL = ZoneInfo("Asia/Shanghai")


def process_one(service, preferences, client=None):
    from .information_agent import analyze
    from .model_client import DeepSeekClient, ModelError

    db = service.storage.connection
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT notice_id FROM inbox WHERE status='new' ORDER BY rowid LIMIT 1"
        ).fetchone()
        if not row:
            return {"processed": False}
        n = service.get_notice(row[0])
        db.execute(
            "UPDATE inbox SET status='claimed',fingerprint=? WHERE notice_id=?",
            (n.content_hash, n.id),
        )
    status, result, error, trace = "missing_content", None, None, {}
    if n.content:
        client = client or DeepSeekClient()
        try:
            result = analyze(n, preferences, client, trace=trace)
            status = "valid"
        except (ModelError, ValueError) as exc:
            status, error = "failed", getattr(exc, "code", "invalid_input_or_output")
    with db:
        db.execute(
            "UPDATE inbox SET status=?,result=?,error=? WHERE notice_id=?",
            (
                status,
                json.dumps(result, ensure_ascii=False) if result else None,
                error,
                n.id,
            ),
        )
    usage = getattr(client, "usage", None) if n.content else None
    trace.update(
        notice_id=n.id,
        termination_reason=error or status,
        validation_rounds=getattr(client, "diagnostics", []) if n.content else [],
        completed_at=utcnow().isoformat(),
        requests=usage.requests if usage else 0,
        input_tokens=usage.input_tokens if usage else 0,
        output_tokens=usage.output_tokens if usage else 0,
        total_tokens=usage.total_tokens if usage else 0,
    )
    folder = Path("data/logs")
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "agent.jsonl").open("a") as log:
        print(json.dumps(trace), file=log)
    return {"processed": True, "status": status, "error": error}


def temporal(item, now, important):
    future, deadlines = [], []
    for node in item["time_nodes"]:
        node.pop("urgent", None)
        t = node["time"]
        value = t["value"]
        if not value:
            continue
        point = datetime.fromisoformat(value.replace("Z", "+00:00"))
        exact = point.tzinfo is not None
        if exact:
            point = point.astimezone(LOCAL)
        key = point.isoformat() if exact else value
        later = point > now if exact else point.date() > now.date()
        past = point <= now if exact else point.date() < now.date()
        if later:
            future.append((key, node))
        if node["name"].endswith("截止"):
            deadlines.append((key, later, past))
            if important and later and exact and (point - now).total_seconds() <= 86400:
                node["urgent"] = True
    item["matter_time"] = min(future, key=lambda pair: pair[0])[1] if future else None
    return deadlines


def feed(service, focus, blocked, now=None, profile=None):
    now = (now or utcnow()).astimezone(LOCAL)
    rows = service.storage.connection.execute("""
        SELECT n.*, (SELECT changed_at FROM revisions WHERE notice_id=n.id ORDER BY seq DESC LIMIT 1) changed_at, (SELECT previous FROM revisions WHERE notice_id=n.id ORDER BY seq DESC LIMIT 1) previous,
        (SELECT count(*) FROM revisions WHERE notice_id=n.id) revision_count,i.status,i.result,i.fingerprint,i.error,u.handling,u.tags
        FROM notices n LEFT JOIN inbox i ON n.id=i.notice_id
        LEFT JOIN user_state u ON u.notice_id=n.id ORDER BY n.id""")
    output = []
    for row in rows:
        text = " ".join(
            row[k] or "" for k in ("title", "summary", "content")
        ).casefold()
        if not profile and any(w.casefold() in text for w in blocked):
            continue
        state = row["status"] or "legacy"
        if row["fingerprint"] and row["fingerprint"] != row["content_hash"]:
            state = "stale"
        result = json.loads(row["result"]) if state == "valid" else {}
        matches = [w for w in focus if w.casefold() in text]
        if result.get("preferences_hash") == digest(focus):
            matches = list(dict.fromkeys(matches + result["matches"]))
        items = result.get("matters", [])
        if profile and not items:
            nodes = local_nodes(row["content"] or row["summary"] or "")
            if nodes:
                items = [
                    dict(
                        name="官网时间摘录",
                        category=None,
                        description="仅展示原文明确的时间，待核对业务归属。",
                        time_nodes=nodes,
                        tags=[],
                        matter_id="",
                        evidence_refs=[n["time"]["raw"] for n in nodes],
                    )
                ]
        deadlines = []
        for item in items:
            deadlines.extend(temporal(item, now, bool(matches)))
        published = publication(row)
        output.append(
            dict(
                id=row["id"],
                title=row["title"],
                url=row["url"],
                source=row["source_id"],
                content=row["content"] or row["summary"],
                status=state,
                error=row["error"],
                published=published,
                matters=items,
                matches=matches,
                handling=row["handling"] or "pending",
                important=bool(matches)
                and row["handling"] in (None, "pending")
                and not expired(
                    items or [{"time_nodes": local_nodes(row["content"] or "")}], now
                ),
                sort=min((d[0] for d in deadlines), default=published),
                upcoming=min((d[0] for d in deadlines if d[1]), default=""),
                past=bool(deadlines) and all(d[2] for d in deadlines),
            )
        )
        if profile:
            item = output[-1]
            meta = json.loads(row["metadata"])
            item.update(
                changed_at=row["changed_at"],
                body=bool(row["content"]),
                first_seen=row["first_seen_at"],
                version=row["content_hash"],
                attachments=meta.get("attachments", []),
                revision_count=row["revision_count"],
            )
            decide(
                item,
                profile,
                now,
                json.loads(row["previous"]) if row["previous"] else None,
                blocked,
            )
    return consolidate(output) if profile else output


def words(value):
    if (
        not isinstance(value, list)
        or len(value) > 100
        or any(not isinstance(v, str) or not v.strip() or len(v) > 100 for v in value)
    ):
        raise ValueError("invalid list")
    return value


def dispatch(service, req):
    op = req["op"]
    if op == "scope":
        from .knowledge import Scope

        try:
            scope = Scope.model_validate(req.get("scope", {}))
            return {
                "sources": [
                    {"id": s.id, "name": s.name, "url": s.url}
                    for s in scope.catalog(service).values()
                ]
            }
        except ValueError:
            return {
                "error": "请检查栏目名称和地址。最多添加 32 个东南大学 HTTPS WebPlus 列表页和 16 个公开网页入口，请勿重复或包含登录凭据。"
            }
    if op == "chat":
        from .chat import answer

        try:
            return answer(service, req)
        except Exception as exc:
            status = getattr(exc, "status_code", None)
            return {
                "error": {
                    401: "密钥无效",
                    402: "账户余额不足",
                    429: "请求过于频繁",
                }.get(status, "DeepSeek 请求失败，请检查密钥、网络和模型响应")
            }
    if op == "profile":
        from .chat import preferences

        try:
            return preferences(
                req.get("change"), revision=req.get("revision"), skip=req.get("skip")
            )
        except (ValueError, KeyError, TypeError):
            return {"error": "画像已变化或字段无效，请重新查看画像后操作"}
    focus = words(req.get("focus", []))
    if op == "collect":
        if req.get("closing"):
            service.collectors["webplus"] = ExitLists(service)
        return service.fetch_notices().to_dict()["totals"]
    if op == "next":
        if req.get("closing"):
            raise ValueError("closing")
        return process_one(service, [])
    if op in ("feed", "alerts", "review"):
        profile = load_profile()
        if profile:
            profile["registered_projects"] = [
                *profile.get("registered_projects", []),
                *words(req.get("registered", [])),
            ]
        rows = feed(service, focus, words(req.get("blocked", [])), profile=profile)
        from .recommend import apply_review, review

        if op == "review":
            try:
                return review(service, rows, profile, req)
            except Exception:
                return {
                    "error": "重选未完成，请检查已确认画像、本地检索权限和 DeepSeek 连接。已完成批次可以复用。"
                }
        if profile:
            apply_review(rows, profile, req)
        if op == "feed":
            names = {s.id: s.name for s in service.config.sources}
            for row in rows:
                row["source_name"] = names.get(row["source"], row["source"])
            return rows
        db = service.storage.connection
        alerts = []
        with db:
            for row in rows:
                if (
                    row.get("level") == "L0"
                    and row["important"]
                    and db.execute(
                        "INSERT OR IGNORE INTO deliveries VALUES (?,?)",
                        (row["event_id"], utcnow().isoformat()),
                    ).rowcount
                ):
                    alerts.append(row["title"] + " · " + " / ".join(row["alerts"]))
        return alerts
    if op not in ("ignored", "converted_to_todo"):
        raise ValueError("unknown operation")
    key = req["id"]
    db = service.storage.connection
    with db:
        db.execute("INSERT OR IGNORE INTO user_state(notice_id) VALUES (?)", (key,))
        db.execute(
            "UPDATE user_state SET handling=?, decided_at=? WHERE notice_id=? AND (handling='pending' OR (handling='ignored' AND ?='converted_to_todo'))",
            (op, utcnow().isoformat(), key, op),
        )
    return {"ok": True}


def collect_hosts(cfg, req):
    """One sequential, rate-limited collector per host and one DB connection per thread."""
    hosts = {}
    for source in cfg.sources:
        if source.enabled:
            hosts.setdefault(urlsplit(source.url).hostname, []).append(source)

    def collect(group):
        with PulseService(replace(cfg, sources=tuple(group))) as service:
            return dispatch(service, req)

    totals = Counter()
    with ThreadPoolExecutor(max_workers=2) as pool:
        for group_totals in pool.map(collect, hosts.values()):
            totals.update(group_totals)
    return dict(totals)


def main():
    req = json.loads(sys.stdin.readline())
    if req["op"] in ("next", "chat", "review") and req.get("apiKey"):
        os.environ["DEEPSEEK_API_KEY"] = req.pop("apiKey")
    # Keep stdin open as a liveness signal across the Windows/WSL boundary.
    if req.get("watch"):
        import threading

        def watch():
            if not os.read(0, 1):
                os._exit(125)

        threading.Thread(target=watch, daemon=True).start()
    signal.alarm(28 if req.get("closing") else 540 if req["op"] == "collect" else 195)
    cfg = load_config("config.toml")
    if req["op"] == "collect":
        cfg = replace(
            cfg,
            sources=tuple(
                replace(
                    s,
                    interval_seconds=0,
                    **({"timeout": 2, "retries": 0} if req.get("closing") else {}),
                )
                for s in cfg.sources
            ),
        )
        result = collect_hosts(cfg, req)
    else:
        with PulseService(
            cfg,
            read_only=cfg.database.exists()
            and req["op"] in ("chat", "profile", "scope", "review"),
        ) as service:
            result = dispatch(service, req)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    if req.get("watch"):
        os._exit(0)


if __name__ == "__main__":
    main()
