"""Paired website experiments, independent of the desktop analysis queue."""

import argparse
import json
import statistics
import time
from pathlib import Path
from uuid import uuid4

from seu_pulse.information_agent import analyze
from seu_pulse.model_client import DeepSeekClient, ModelError
from seu_pulse.service import PulseService


def measure(notice, agent, client):
    trace = {}
    start = time.monotonic()
    row = {
        "method": "agent" if agent else "llm",
        "trace": trace,
        "status": "missing_content",
    }
    if notice.content:
        try:
            result = analyze(notice, [], client, agent=agent, trace=trace)
            items = result["matters"]
            nodes = [node for item in items for node in item["time_nodes"]]
            row.update(
                status="valid",
                result=result,
                matters=len(items),
                nodes=len(nodes),
                normalized=sum(n["time"]["value"] is not None for n in nodes),
                quotes=sum(len(m["evidence_refs"]) for m in items),
            )
        except (ModelError, ValueError) as exc:
            row["status"] = getattr(exc, "code", "invalid_input_or_output")
    usage = getattr(client, "usage", None)
    trace["termination_reason"] = row["status"]
    row.update(
        seconds=round(time.monotonic() - start, 3),
        requests=usage.requests if usage else 0,
        tokens=usage.total_tokens if usage and usage.total_tokens else None,
    )
    return row


def summarize(cases):
    summary = {}
    for method in ("llm", "agent"):
        rows = [case[method] for case in cases if method in case]
        valid = [r for r in rows if r["status"] == "valid"]
        timed = [r["seconds"] for r in rows if r["status"] != "missing_content"]
        summary[method] = dict(
            samples=len(rows),
            valid=len(valid),
            valid_rate=len(valid) / len(rows) if rows else None,
            requests=sum(r["requests"] for r in rows),
            median_seconds=statistics.median(timed) if timed else None,
            tokens=sum(r["tokens"] or 0 for r in rows) or None,
            token_reports=sum(r["tokens"] is not None for r in rows),
            tool_feedback=sum(
                bool(t["feedback_request"])
                for r in rows
                for t in r["trace"].get("tool_calls", [])
            ),
            **{
                k: sum(r[k] for r in valid)
                for k in ("matters", "nodes", "normalized", "quotes")
            },
        )
    pairs = [
        c
        for c in cases
        if all(c.get(m, {}).get("status") == "valid" for m in ("agent", "llm"))
    ]
    summary["valid_pairs"] = len(pairs)
    summary["different_counts"] = sum(
        any(c["agent"][k] != c["llm"][k] for k in ("matters", "nodes")) for c in pairs
    )
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="config.toml")
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--limit", type=int, default=15)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("limit 必须为正数")
    with PulseService.from_config(args.config, read_only=True) as service:
        if args.manifest:
            samples = json.loads(args.manifest.read_text())["samples"][: args.limit]
            notices = [service.get_notice(s["notice_id"]) for s in samples]
            if any(
                not n or n.content_hash != s["content_hash"]
                for n, s in zip(notices, samples)
            ):
                parser.error("快照与清单不一致")
        else:
            notices = service.list_notices(limit=args.limit)
    folder = Path("data/experiments") / str(uuid4())
    folder.mkdir(parents=True)
    print(folder, flush=True)
    cases = []
    for n in notices:
        cases.append(
            dict(
                notice_id=n.id,
                source_id=n.source_id,
                url=n.url,
                content_hash=n.content_hash,
                has_body=bool(n.content),
            )
        )
    (folder / "manifest.json").write_text(json.dumps({"samples": cases}, indent=2))
    if not args.live:
        print(len(cases), "samples,", sum(c["has_body"] for c in cases), "with body")
        return
    failures = []
    for i, (n, case) in enumerate(zip(notices, cases)):
        for agent in [False, True] if i % 2 == 0 else [True, False]:
            row = measure(n, agent, DeepSeekClient())
            case[row["method"]] = row
            print(i + 1, row["method"], row["status"], flush=True)
            (folder / f"{i + 1}.json").write_text(
                json.dumps(case, ensure_ascii=False, indent=2)
            )
            (folder / "summary.json").write_text(json.dumps(summarize(cases), indent=2))
            if row["status"] in {
                "model_network",
                "model_auth",
                "model_rate_limit",
                "model_http",
            }:
                raise SystemExit("外部服务失败，停止本次实验")
            failures = (
                []
                if row["status"] in {"valid", "missing_content"}
                else failures + [row["status"]]
            )
            if len(failures) >= 3 and len(set(failures[-3:])) == 1:
                raise SystemExit("连续三次同类失败")
    print(summarize(cases))


if __name__ == "__main__":
    main()
