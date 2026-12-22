"""Evaluate the deployed HeranChat API or replay saved SQL event traces."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timezone

import httpx

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from run_text_to_sql import load_cases

SQL_CASES = HERE.parents[1] / "docs/text_to_sql_qa_test_cases.md"
TOOLS = {
    "database_query_workflow_tool": "sql",
    "execute_sql_query": "sql",  # pre-workflow traces
    "get_db_table_content": "schema",
    "exec_python_code": "python",
    "google_search_tool": "web",
    "documents_rag_tool": "rag",
}
TERMINAL = {"done", "error", "stopped"}
REVIEW = ("correct", "sql_semantics", "grounded")
SCHEMA = 1


def dataset():
    originals = {r["case_id"]: r for r in load_cases(SQL_CASES)}
    rows = json.loads((HERE / "cases.json").read_text(encoding="utf8"))
    for row in rows:
        if "source" in row:
            original = originals[row["source"]]
            row.update(question=original["question"], reference_sql=original["expected_sql"])
        if not row["question"].strip() or not row["rubric"] or set(row["tools"]) - set(TOOLS.values()):
            raise ValueError(f"Invalid case {row['id']}")
    if len({r["id"] for r in rows}) != len(rows):
        raise ValueError("Duplicate case IDs")
    return rows


def select(rows, ids, groups):
    for values, field in [(ids, "id"), (groups, "group")]:
        unknown = set(values) - {r[field] for r in rows}
        if unknown:
            raise ValueError(f"Unknown {field}: {sorted(unknown)}")
    selected = [r for r in rows if (not ids or r["id"] in ids)
                and (not groups or r["group"] in groups)]
    if not selected:
        raise ValueError("No matching cases")
    return selected


def frames(lines, deadline=None):
    data = []
    for line in lines:
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError
        if line.startswith("data:"):
            data.append(line[5:].lstrip())
        elif not line and data:
            yield json.loads("\n".join(data))
            data.clear()


def live_case(client, case, timeout):
    response = client.post("/api/conversations", json={"title": "Eval " + case["id"]})
    cid = response.raise_for_status().json()["id"]
    start = time.monotonic()
    response = client.post("/api/messages", data={"conversation_id": cid, "content": case["question"]})
    mid = response.raise_for_status().json()["reply"]["id"]
    events = []
    first = None
    error = None
    # Resume only the GET. Reposting the question can trigger a second SQL query.
    for attempt in range(11):
        if attempt:
            time.sleep(min(0.25 * 2 ** (attempt - 1), 4, max(0, timeout - (time.monotonic() - start))))
        remaining = timeout - (time.monotonic() - start)
        if remaining <= 0:
            error = "timeout"
            break
        try:
            with client.stream("GET", f"/api/messages/{mid}/stream",
                               params={"after_sequence": len(events)},
                               headers={"Accept": "text/event-stream"}, timeout=remaining) as stream:
                stream.raise_for_status()
                for event in frames(stream.iter_lines(), start + timeout):
                    elapsed = time.monotonic() - start
                    if elapsed > timeout:
                        raise TimeoutError
                    if event["message_id"] != mid:
                        raise ValueError("wrong message")
                    if event["sequence"] <= len(events):
                        continue
                    if event["sequence"] != len(events) + 1:
                        break
                    events.append(event)
                    if (first is None and event["type"] == "answer_delta"
                            and event["payload"].get("delta", "").strip()):
                        first = round(elapsed, 3)
                    if event["type"] in TERMINAL:
                        return dict(events=events, message_id=mid, conversation_id=cid,
                                    first_s=first, total_s=round(elapsed, 3))
            error = "incomplete_stream"
        except (httpx.TransportError, TimeoutError) as exc:
            error = type(exc).__name__
    return dict(events=events, message_id=mid, conversation_id=cid, first_s=first,
                total_s=round(time.monotonic() - start, 3), error=error)


def score(case, trace, save_answers=False):
    events = trace.get("events", [])
    calls, stages, fragments = [], Counter(), []
    signals, files, queries = [], [], []
    tool_failures = 0
    sql_ok = None
    errors = []
    legacy_executions = 0
    for n, event in enumerate(events, 1):
        p = event["payload"]
        kind = event["type"]
        if (event["sequence"] != n or (kind in TERMINAL and n != len(events))
                or event.get("version") != 1
                or event["message_id"] != trace.get("message_id", events[0]["message_id"])):
            errors.append("invalid_sequence")
        if kind == "answer_delta":
            fragments.append(p["delta"])
        elif kind == "tool_call":
            name = p["name"]
            calls.append(TOOLS.get(name, name))
            legacy_executions += name == "execute_sql_query"
            args = p.get("arguments")
            if save_answers and name == "execute_sql_query" and isinstance(args, dict) and args.get("query"):
                queries.append(args["query"])
        elif kind == "workflow_stage":
            stage = (p["stage"], p["status"])
            stages[stage] += 1
            if stage[0] == "execution" and stage[1] in {"completed", "failed"}:
                sql_ok = stage[1] == "completed"
        elif kind == "tool_result":
            value = p.get("result")
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except ValueError:
                    pass
            failed = p.get("status") in {"failed", "error"}
            if save_answers and isinstance(value, dict) and value.get("sql"):
                queries.append(value["sql"])
            if p.get("name") == "google_search_tool" and isinstance(value, str):
                failed |= value.startswith(("Google 搜尋未返回", "執行 Google 搜尋時發生錯誤"))
            if isinstance(value, dict) and isinstance(value.get("ok"), bool):
                if TOOLS.get(p.get("name")) == "sql":
                    sql_ok = value["ok"]
                failed |= not value["ok"]
            if failed:
                tool_failures += 1
                if TOOLS.get(p.get("name")) == "sql":
                    sql_ok = False
                else:
                    errors.append("tool_failure")
        elif kind == "done":
            files = p.get("files", [])
    terminal = events[-1]["type"] if events else None
    answer = "".join(fragments).strip()
    if trace.get("error") or terminal != "done":
        errors.append("incomplete")
    if not answer:
        errors.append("empty_answer")
    expected, actual = set(case["tools"]), set(calls)
    if stages:
        actual.add("sql")
    allowed = expected | ({"schema"} if "sql" in expected else set())
    # Skill selection is overhead, not evidence that the data tool ran.
    if "sql" in expected:
        allowed.add("load_skill")
    route_ok = expected <= actual <= allowed
    if not route_ok:
        errors.append("routing")
    if "sql" in expected and sql_ok is not True:
        errors.append("sql_failure" if sql_ok is False else "sql_unverified")
    if "python" in expected and not any(f["file_name"].lower().endswith(".png") for f in files):
        errors.append("missing_png")
    compact = re.sub(r"\s+", "", answer.casefold())
    for term in case.get("terms", []):
        if not any(x.casefold().replace(" ", "") in compact for x in term.split("|")):
            signals.append(term)
    row = dict(id=case["id"], group=case["group"], expected=case["tools"], calls=calls,
               terminal=terminal, complete=terminal == "done" and bool(answer) and not trace.get("error")
               and "invalid_sequence" not in errors,
               route_ok=route_ok if events and (answer or calls) else None, tool_failures=tool_failures,
               extra_calls=sum(t not in allowed for t in calls),
               sql_ok=sql_ok, repairs=stages["repair", "started"] if stages else None,
               executions=stages["execution", "started"] if stages else legacy_executions or None,
               first_s=trace.get("first_s"), total_s=trace.get("total_s"),
               message_id=trace.get("message_id"), conversation_id=trace.get("conversation_id"),
               flags=sorted(set(errors)), missing_terms=signals)
    if save_answers:
        row["answer"] = answer
        row["queries"] = queries
    return row


def summary(rows):
    def rate(key):
        values = [r[key] for r in rows if r.get(key) is not None]
        return f"{sum(values)}/{len(values)}" if values else "—"

    def seconds(key, p95=False):
        values = sorted(r[key] for r in rows if r["complete"] and r.get(key) is not None)
        if not values:
            return "—"
        v = values[math.ceil(len(values) * .95) - 1] if p95 else statistics.mean(values)
        return f"{v:.2f}"

    def total(key):
        values = [r[key] for r in rows if r[key] is not None]
        return sum(values) if values else "—"

    return {
        "題數": len(rows), "完成": rate("complete"), "工具符合": rate("route_ok"),
        "SQL 最終成功": rate("sql_ok"), "總呼叫": sum(len(r["calls"]) for r in rows),
        "非預期呼叫": sum(r["extra_calls"] for r in rows),
        "工具失敗": sum(r["tool_failures"] for r in rows),
        "SQL 執行": total("executions"), "修復次數": total("repairs"),
        "首段均秒": seconds("first_s"), "完成均秒": seconds("total_s"), "P95 秒": seconds("total_s", True),
        "人工正確": rate("correct"), "SQL 語意": rate("sql_semantics"), "依據充分": rate("grounded"),
    }


def table(headers, rows):
    def line(values):
        return "| " + " | ".join(str(v).replace("|", "/").replace("\n", " ") for v in values) + " |"
    return "\n".join([line(headers), line(["---"] * len(headers)), *(line(r) for r in rows)])


def report(run):
    rows = run["results"]
    groups = {"全部": rows}
    for row in rows:
        groups.setdefault(row["group"], []).append(row)
    text = [f"# HeranChat 評估 · {run['label']}",
            f"{run['mode']} · {run['started_at']} · 服務版本 {run['version']} · 題庫 {run['dataset'][:12]}",
            f"模型 {run['model']} · 資料快照 {run['snapshot']} · 已記錄 {len(rows)}/{len(run['selected'])}",
            "比例顯示符合數/可判定數。— 表示沒有資料。工具符合只比較工具種類，完成不代表正確。時間只計完成題。",
            "來源檔 " + run["source"] if "source" in run else "每題使用獨立對話，計時從送出訊息開始。",
            table(["組別", *summary(rows)], [[name, *summary(items).values()] for name, items in groups.items()]),
            "## 逐題檢查",
            table(["ID", "預期", "工具事件順序", "結束", "首段秒", "總秒", "SQL 執行", "修復", "工具失敗", "異常", "待核對詞"],
                  [[r["id"], ", ".join(r["expected"]) or "直接回答", " → ".join(r["calls"]) or "—",
                    r["terminal"] or "—", *[r[k] if r[k] is not None else "—"
                                           for k in ("first_s", "total_s", "executions", "repairs", "tool_failures")],
                    ", ".join(r["flags"]) or "—", ", ".join(r["missing_terms"]) or "—"] for r in rows])]
    if any(r.get(k) is not None for r in rows for k in REVIEW):
        labels = {True: "通過", False: "未通過", None: "待評"}
        text += ["## 人工覆核", table(["ID", "回答", "SQL 語意", "資料依據"],
                 [[r["id"], *[labels[r.get(k)] for k in REVIEW]] for r in rows])]
    return "\n\n".join(text) + "\n"


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def reviewed(path):
    run = read(path / "run.json")
    marks = read(path / "review.json")
    if marks["run_id"] != run["run_id"] or run["schema"] != SCHEMA:
        raise ValueError("Review or schema mismatch")
    for row in run["results"]:
        mark = marks["cases"][row["id"]]
        for field in REVIEW:
            val = mark.get(field)
            if val is not None and (type(val) is not bool
                                    or (field == "sql_semantics" and "sql" not in row["expected"])
                                    or (field == "grounded" and not {"rag", "web"}.intersection(row["expected"]))):
                raise ValueError(f"Use true, false or null for {field}")
            if val is True and not row["complete"]:
                raise ValueError("Cannot pass incomplete answers")
            row[field] = val
    return run


def compare(a, b):
    left, right = map(reviewed, [a, b])
    def key(run):
        if run["selected"] != [r["id"] for r in run["results"]]:
            raise ValueError("Incomplete run")
        return (run["dataset"], run["mode"], run["snapshot"], run["selected"])
    if key(left) != key(right):
        raise ValueError("Compare identical case sets, dataset versions, snapshots and modes only")
    groups = ["全部", *dict.fromkeys(r["group"] for r in left["results"])]
    lines = []
    for group in groups:
        for run in (left, right):
            rows = [r for r in run["results"] if group in ("全部", r["group"])]
            lines.append([group, run["label"], *summary(rows).values()])
    print(table(["組別", "版本", *summary(left["results"])], lines))
    print("\n負值代表新版較快。— 表示缺少可比較的完成時間。\n")
    pairs = []
    for old, new in zip(left["results"], right["results"]):
        delta = "—"
        if old["complete"] and new["complete"] and None not in (old["total_s"], new["total_s"]):
            delta = f"{new['total_s'] - old['total_s']:+.2f}"
        pairs.append([old["id"], delta, len(old["calls"]), len(new["calls"]),
                      ", ".join(old["flags"]) or "—", ", ".join(new["flags"]) or "—"])
    print(table(["ID", "時間差（秒）", "舊呼叫", "新呼叫", "舊異常", "新異常"], pairs))


def replay(path, selected):
    rows = read(path)["results"]
    lookup = {"S" + str(row["case_id"]).zfill(2): row for row in rows}
    if len(lookup) != len(rows):
        raise ValueError("Duplicate replay IDs")
    for c in selected:
        old = lookup.get(c["id"])
        if not old or old["question"] != c["question"] or not ("events" in old or "error" in old):
            raise ValueError(f"No matching API event trace for {c['id']}")
    return lookup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--live", action="store_true")
    modes.add_argument("--replay", type=Path)
    modes.add_argument("--review", type=Path)
    modes.add_argument("--compare", type=Path, nargs=2)
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--group", action="append", default=[])
    parser.add_argument("--base-url", default=os.getenv("BASE_URL"))
    parser.add_argument("--label", default="baseline")
    parser.add_argument("--model", default="unknown")
    parser.add_argument("--snapshot", default="unknown")
    parser.add_argument("--output", type=Path, default=Path("artifacts/evaluation"))
    parser.add_argument("--save-answers", action="store_true")
    parser.add_argument("--timeout", type=float, default=300)
    args = parser.parse_args()
    if args.compare:
        compare(*args.compare)
        return 0
    if args.review:
        run = reviewed(args.review)
        (args.review / "report.md").write_text(report(run), encoding="utf8")
        print(summary(run["results"]))
        return 0

    rows = dataset()
    selected = select(rows, args.case, args.group or (["sql"] if args.replay and not args.case else []))
    if not args.live and not args.replay:
        for case in selected:
            print(case["id"], case["group"], case["question"])
        print(len(selected), "cases. Use --live or --replay FILE to evaluate.")
        return 0

    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("Timeout must be positive")
    traces = replay(args.replay, selected) if args.replay else {}
    now = datetime.now(timezone.utc)
    rid = now.strftime("%Y%m%dT%H%M%S%fZ")
    folder = args.output / rid
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    run = dict(schema=SCHEMA, run_id=rid, started_at=now.isoformat(), mode="live" if args.live else "replay",
               label=args.label, version="unknown", dataset=digest, results=[],
               model=args.model, snapshot=args.snapshot, selected=[c["id"] for c in selected])
    review = {"run_id": rid, "cases": {}}
    with httpx.Client(timeout=args.timeout) as client:
        if args.live:
            if not (args.base_url and os.getenv("TEST_EMAIL") and os.getenv("TEST_PASSWORD")):
                parser.error("Set BASE_URL, TEST_EMAIL, TEST_PASSWORD for an existing test user.")
            client.base_url = args.base_url
            config = client.get("/api/config").raise_for_status().json()
            run["version"] = config["app"]["version"]
            auth = client.post("/api/auth/login", json={
                "email": os.environ["TEST_EMAIL"], "password": os.environ["TEST_PASSWORD"]
            }).raise_for_status().json()
            client.headers["Authorization"] = "Bearer " + auth["access_token"]
        else:
            run["source"] = args.replay.name
        folder.mkdir(mode=0o777 if os.name == "nt" else 0o700, parents=True)
        print(folder, flush=True)
        for case in selected:
            cid = case["id"]
            try:
                trace = live_case(client, case, args.timeout) if args.live else traces[cid]
                row = score(case, trace, args.save_answers)
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                row = score(case, {})
                row["flags"].append(type(exc).__name__)
            run["results"].append(row)
            review["cases"][cid] = {**case, "message_id": row["message_id"], "correct": None, "notes": ""}
            if args.save_answers:
                review["cases"][cid].update(answer=row.pop("answer", ""), queries=row.pop("queries", []))
            if "sql" in case["tools"]:
                review["cases"][cid]["sql_semantics"] = None
            if {"rag", "web"} & set(case["tools"]):
                review["cases"][cid]["grounded"] = None
            write(folder / "run.json", run)
            write(folder / "review.json", review)
            print(cid, row["terminal"], row["flags"], flush=True)
        (folder / "report.md").write_text(report(run), encoding="utf8")
        print(summary(run["results"]))
    return int(any(r["flags"] for r in run["results"]))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (httpx.HTTPError, OSError, KeyError, ValueError) as exc:
        print(type(exc).__name__, str(exc) if isinstance(exc, ValueError) else "Check inputs and service.", file=sys.stderr)
        sys.exit(2)
