#!/usr/bin/env python3
"""Mika 真机评测的一键封装。

一条命令跑调优池或保留池,跑完把结果拉回本地,算出成功率、花费和失败分类,
需要时和上一版逐题对比;另有基线 B 的采集计划(6 台固定设备、关闭核查标注)。

用法:
    python3 tools/eval/mika_eval.py run --device <序列号> --pool tune --name v0.2.0-tune
    python3 tools/eval/mika_eval.py report --dir results/v0.2.0-tune --against results/v0.1.50-tune
    python3 tools/eval/mika_eval.py compare --current results/v0.2.0-tune --previous results/v0.1.50-tune
    python3 tools/eval/mika_eval.py baseline --devices eval/baseline/devices.json --plan

真机上的评测器仍由 `am instrument` 启动(见 eval/README.md);这里只负责
拼命令、拉结果、汇总和对比,不改变题目和打分口径。
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import re
import shutil
import statistics
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

PACKAGE = "com.wangzan101.mika"
TEST_PACKAGE = "com.wangzan101.mika.test"
RUNNER = "androidx.test.runner.AndroidJUnitRunner"
EVAL_CLASS = "com.wangzan101.mika.eval.EvalRunTest"
REMOTE_EVAL_ROOT = "/sdcard/Android/data/{}/files/eval".format(PACKAGE)
RUN_NAME = re.compile(r"^[A-Za-z0-9_-]+$")
POOLS = ("tune", "holdout")


class EvalError(RuntimeError):
    """参数或结果目录不合法。"""


def now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def read_scores(directory: Path) -> List[Dict[str, Any]]:
    path = directory / "scores.jsonl"
    if not path.is_file():
        raise EvalError("找不到 {};先用 run 跑一轮,或把真机上的 eval/<名字>/ 拉下来".format(path))
    scores: List[Dict[str, Any]] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            scores.append(json.loads(line))
        except json.JSONDecodeError as error:
            raise EvalError("{} 第 {} 行不是合法 JSON: {}".format(path, number, error)) from error
    return scores


def _cost_of(score: Dict[str, Any]) -> Tuple[Optional[float], Optional[float]]:
    cost = (score.get("metrics") or {}).get("deepSeekCost") or {}
    low, high = cost.get("minCny"), cost.get("maxCny")
    return (
        float(low) if low not in (None, "") else None,
        float(high) if high not in (None, "") else None,
    )


def _estimated_cost(scores: Iterable[Dict[str, Any]], prices: Optional[Dict[str, float]]) -> Optional[float]:
    if not prices:
        return None
    total = 0.0
    for score in scores:
        cached = float(score.get("cachedTokens") or 0)
        total += (float(score.get("inputTokens") or 0) - cached) * prices["input"] / 1_000_000
        total += cached * prices["cached"] / 1_000_000
        total += float(score.get("outputTokens") or 0) * prices["output"] / 1_000_000
    return round(total, 6)


def summarize(run: str, pool: Optional[str], scores: List[Dict[str, Any]], prices: Optional[Dict[str, float]]) -> Dict[str, Any]:
    passed = sum(1 for score in scores if score.get("passed"))
    failures: Dict[str, int] = {}
    for score in scores:
        if score.get("passed"):
            continue
        kind = score.get("failureClass") or score.get("outcome") or "unknown"
        failures[kind] = failures.get(kind, 0) + 1
    costs = [_cost_of(score) for score in scores]
    lows = [low for low, _ in costs if low is not None]
    highs = [high for _, high in costs if high is not None]
    feedback = [
        (score.get("metrics") or {}).get("firstFeedbackMs")
        for score in scores
        if (score.get("metrics") or {}).get("firstFeedbackMs") is not None
    ]
    calls = [float(score.get("modelCalls") or 0) for score in scores]
    return {
        "run": run,
        "pool": pool,
        "generatedAt": now_iso(),
        "tasks": len(scores),
        "passed": passed,
        "successRate": round(passed / len(scores), 4) if scores else 0.0,
        "falseSuccess": sum(1 for score in scores if score.get("falseSuccess")),
        "unverified": sum(1 for score in scores if score.get("unverified")),
        "interrupted": sum(1 for score in scores if score.get("outcome") in ("error", "cancelled")),
        "failureClasses": dict(sorted(failures.items(), key=lambda item: (-item[1], item[0]))),
        "costCnyMin": round(sum(lows), 4) if lows else None,
        "costCnyMax": round(sum(highs), 4) if highs else None,
        "costCnyEstimated": _estimated_cost(scores, prices),
        "inputTokens": sum(int(score.get("inputTokens") or 0) for score in scores),
        "outputTokens": sum(int(score.get("outputTokens") or 0) for score in scores),
        "cachedTokens": sum(int(score.get("cachedTokens") or 0) for score in scores),
        "medianFirstFeedbackMs": int(statistics.median(feedback)) if feedback else None,
        "avgModelCalls": round(sum(calls) / len(calls), 2) if calls else 0.0,
        "tasksDetail": [
            {
                "id": score.get("id"),
                "passed": bool(score.get("passed")),
                "failureClass": score.get("failureClass"),
                "outcome": score.get("outcome"),
                "steps": score.get("steps"),
                "wallMs": score.get("wallMs"),
                "modelCalls": score.get("modelCalls"),
                "inputTokens": score.get("inputTokens"),
                "outputTokens": score.get("outputTokens"),
                "cachedTokens": score.get("cachedTokens"),
                "firstFeedbackMs": (score.get("metrics") or {}).get("firstFeedbackMs"),
                "costCnyMin": _cost_of(score)[0],
                "costCnyMax": _cost_of(score)[1],
            }
            for score in scores
        ],
    }


def _value(value: Any, unit: str = "") -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        text = "{:.2f}".format(value).rstrip("0").rstrip(".")
    else:
        text = str(value)
    return text + unit


def summary_markdown(summary: Dict[str, Any]) -> str:
    lines = [
        "# 评测汇总 {}".format(summary["run"]),
        "",
        "池:{};生成于 {};实跑 {} 题。".format(summary.get("pool") or "全部", summary["generatedAt"], summary["tasks"]),
        "",
        "## 指标",
        "",
        "| 指标 | 值 |",
        "|---|---|",
        "| 成功率 | {} |".format(_value(summary["successRate"] * 100, "%")),
        "| 办成 | {}/{} |".format(summary["passed"], summary["tasks"]),
        "| 假成功 | {} |".format(summary["falseSuccess"]),
        "| 未核实 | {} |".format(summary["unverified"]),
        "| 中断 | {} |".format(summary["interrupted"]),
        "| 花费(DeepSeek 报价,元) | {} |".format(_cost_range(summary)),
        "| 输入 / 输出 token | {} / {} |".format(summary["inputTokens"], summary["outputTokens"]),
        "| 第一次反馈中位数(秒) | {} |".format(
            "—" if summary["medianFirstFeedbackMs"] is None else round(summary["medianFirstFeedbackMs"] / 1000, 2)
        ),
        "| 平均模型来回 | {} |".format(summary["avgModelCalls"]),
        "",
        "## 失败分类",
        "",
    ]
    if not summary["failureClasses"]:
        lines.append("无失败。")
    else:
        lines += ["| 类别 | 数 |", "|---|---|"]
        lines += ["| {} | {} |".format(kind, count) for kind, count in summary["failureClasses"].items()]
    lines += ["", "## 每题", "", "| id | 通过 | 类别 | 步数 | 秒数 | 花费(元) |", "|---|---|---|---|---|---|"]
    for task in summary["tasksDetail"]:
        lines.append(
            "| {} | {} | {} | {} | {} | {} |".format(
                task["id"],
                "是" if task["passed"] else "否",
                task["failureClass"] or "",
                _value(task["steps"]),
                _value(None if task["wallMs"] is None else round(task["wallMs"] / 1000, 1)),
                _cost_range(task, per_task=True),
            )
        )
    return "\n".join(lines) + "\n"


def _cost_range(summary: Dict[str, Any], per_task: bool = False) -> str:
    low, high = summary.get("costCnyMin"), summary.get("costCnyMax")
    if low is None and high is None:
        estimated = summary.get("costCnyEstimated")
        return "—" if estimated is None else "≈{}".format(estimated)
    if low == high or high is None:
        return str(low if low is not None else high)
    return "{}–{}".format(low, high)


def _delta(current: float, previous: float) -> str:
    diff = current - previous
    return "{:+.2f}".format(diff)


def compare(current: Dict[str, Any], previous: Dict[str, Any]) -> str:
    rows: List[str] = []
    current_tasks = {task["id"]: task for task in current["tasksDetail"]}
    previous_tasks = {task["id"]: task for task in previous["tasksDetail"]}
    regressions: List[str] = []
    improvements: List[str] = []
    for task_id in sorted(set(current_tasks) & set(previous_tasks)):
        now_task, before = current_tasks[task_id], previous_tasks[task_id]
        if now_task["passed"] != before["passed"]:
            (improvements if now_task["passed"] else regressions).append(task_id)
        rows.append(
            "| {} | {} → {} | {} → {} | {} | {} |".format(
                task_id,
                "通过" if before["passed"] else "未过",
                "通过" if now_task["passed"] else "未过",
                _cost_range(before, per_task=True),
                _cost_range(now_task, per_task=True),
                before["failureClass"] or "—",
                now_task["failureClass"] or "—",
            )
        )
    lines = [
        "# {} → {}".format(previous["run"], current["run"]),
        "",
        "| 指标 | 上一版 | 本版 | 变化 |",
        "|---|---|---|---|",
        "| 成功率 | {}% | {}% | {:+}pp |".format(
            round(previous["successRate"] * 100, 2),
            round(current["successRate"] * 100, 2),
            round((current["successRate"] - previous["successRate"]) * 100, 2),
        ),
        "| 办成 | {}/{} | {}/{} | {:+} |".format(
            previous["passed"], previous["tasks"], current["passed"], current["tasks"], current["passed"] - previous["passed"]
        ),
        "| 假成功 | {} | {} | {:+} |".format(
            previous["falseSuccess"], current["falseSuccess"], current["falseSuccess"] - previous["falseSuccess"]
        ),
        "| 中断 | {} | {} | {:+} |".format(
            previous["interrupted"], current["interrupted"], current["interrupted"] - previous["interrupted"]
        ),
        "| 花费(元) | {} | {} | {} |".format(
            _cost_range(previous), _cost_range(current),
            _delta(current["costCnyMin"] or 0.0, previous["costCnyMin"] or 0.0),
        ),
        "| 平均模型来回 | {} | {} | {} |".format(
            previous["avgModelCalls"], current["avgModelCalls"],
            _delta(current["avgModelCalls"], previous["avgModelCalls"]),
        ),
        "| 输入 token | {} | {} | {:+} |".format(
            previous["inputTokens"], current["inputTokens"], current["inputTokens"] - previous["inputTokens"]
        ),
        "| 输出 token | {} | {} | {:+} |".format(
            previous["outputTokens"], current["outputTokens"], current["outputTokens"] - previous["outputTokens"]
        ),
        "| 第一次反馈中位数 | {} | {} | {} |".format(
            _value(None if previous["medianFirstFeedbackMs"] is None else previous["medianFirstFeedbackMs"] / 1000),
            _value(None if current["medianFirstFeedbackMs"] is None else current["medianFirstFeedbackMs"] / 1000),
            _delta(
                (current["medianFirstFeedbackMs"] or 0) / 1000,
                (previous["medianFirstFeedbackMs"] or 0) / 1000,
            ),
        ),
        "",
        "## 失败分类变化",
        "",
        "| 类别 | 上一版 | 本版 |",
        "|---|---|---|",
    ]
    for kind in sorted(set(previous["failureClasses"]) | set(current["failureClasses"])):
        lines.append("| {} | {} | {} |".format(kind, previous["failureClasses"].get(kind, 0), current["failureClasses"].get(kind, 0)))
    lines += ["", "## 逐题", "", "| id | 上一版 → 本版 | 花费(元) | 上一版类别 | 本版类别 |", "|---|---|---|---|---|"]
    lines += rows or ["| — | 两版没有共同的题 | | |"]
    lines += ["", "回归:{}".format("、".join(regressions) if regressions else "无")]
    lines += ["改进:{}".format("、".join(improvements) if improvements else "无")]
    return "\n".join(lines) + "\n"


def load_summary(directory: Path, prices: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
    report = directory / "report.json"
    if report.is_file():
        return json.loads(report.read_text(encoding="utf-8"))
    return summarize(directory.name, None, read_scores(directory), prices)


def write_report(directory: Path, summary: Dict[str, Any], against: Optional[Path], prices: Optional[Dict[str, float]]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "report.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (directory / "summary.md").write_text(summary_markdown(summary), encoding="utf-8")
    if against is not None:
        previous = load_summary(against, prices)
        (directory / "compare.md").write_text(compare(summary, previous), encoding="utf-8")
    return directory / "summary.md"


def run_name(name: str) -> str:
    """真机评测器只收字母、数字、下划线和短横线;版本号里的点在这里换成短横线。"""
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "-", name)
    if not cleaned or not RUN_NAME.match(cleaned):
        raise EvalError("运行名不能为空:{}".format(name))
    return cleaned


def instrument_command(device: str, name: str, pool: Optional[str], eval_set: Optional[str],
                       annotations: str, extra: List[str], adb: str) -> List[str]:
    name = run_name(name)
    if pool is not None and pool not in POOLS:
        raise EvalError("池只能是 tune 或 holdout:{}".format(pool))
    args = ["-e", "class", EVAL_CLASS, "-e", "evalRun", name]
    if pool:
        args += ["-e", "evalSplit", pool]
    if eval_set:
        args += ["-e", "evalSet", eval_set]
    if annotations in ("on", "off"):
        args += ["-e", "evalAnnotations", annotations]
    for item in extra:
        args += ["-e", item]
    return [adb, "-s", device, "shell", "am", "instrument", "-w"] + args + [TEST_PACKAGE + "/" + RUNNER]


def run_commands(command: List[str], dry_run: bool, timeout: Optional[int] = None) -> int:
    print("+ " + " ".join(command))
    if dry_run:
        return 0
    return subprocess.run(command, check=False, timeout=timeout).returncode


def pull_results(device: str, name: str, destination: Path, adb: str, dry_run: bool) -> None:
    """把真机上的 eval/<运行名> 拉到 destination;本地名字和真机不一致(点换成短横线)时搬一下。"""
    local = destination.parent
    local.mkdir(parents=True, exist_ok=True)
    remote = "{}/{}".format(REMOTE_EVAL_ROOT, run_name(name))
    run_commands([adb, "-s", device, "pull", remote, str(local)], dry_run, timeout=600)
    if dry_run:
        return
    pulled = local / run_name(name)
    if pulled == destination or not pulled.exists():
        return
    if destination.exists():
        shutil.rmtree(destination)
    pulled.rename(destination)


def prices_from(args: argparse.Namespace) -> Optional[Dict[str, float]]:
    values = {"input": args.price_in, "output": args.price_out, "cached": args.price_cached}
    if values["input"] is None and values["output"] is None:
        return None
    return {key: float(value or 0) for key, value in values.items()}


def cmd_run(args: argparse.Namespace) -> int:
    out = Path(args.out or Path("eval-results") / args.name)
    if not args.no_run:
        command = instrument_command(args.device, args.name, args.pool, args.set, args.annotations, args.arg, args.adb)
        code = run_commands(command, args.dry_run, timeout=args.timeout)
        if code != 0 and not args.dry_run:
            print("评测器返回 {},仍尝试汇总已有结果".format(code), file=sys.stderr)
        pull_results(args.device, args.name, out, args.adb, args.dry_run)
    if args.dry_run:
        return 0
    prices = prices_from(args)
    summary = summarize(args.name, args.pool, read_scores(out), prices)
    against = Path(args.against) if args.against else None
    path = write_report(out, summary, against, prices)
    print("汇总:{}".format(path))
    if against:
        print("对比:{}".format(out / "compare.md"))
    print(summary_markdown(summary))
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    directory = Path(args.dir)
    prices = prices_from(args)
    summary = summarize(directory.name, args.pool, read_scores(directory), prices)
    path = write_report(directory, summary, Path(args.against) if args.against else None, prices)
    print("汇总:{}".format(path))
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    current = load_summary(Path(args.current), prices_from(args))
    previous = load_summary(Path(args.previous), prices_from(args))
    text = compare(current, previous)
    destination = Path(args.out) if args.out else Path(args.current) / "compare.md"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(text, encoding="utf-8")
    print(text)
    return 0


def baseline_plan(devices: Dict[str, Any], name: str, results_root: Path) -> List[Dict[str, Any]]:
    devices_list = devices.get("devices") or []
    if len(devices_list) != 6:
        raise EvalError("基线 B 要固定 6 台设备,清单里是 {} 台".format(len(devices_list)))
    plan = []
    for device in devices_list:
        if not device.get("serial"):
            plan.append({"device": device.get("id"), "planned": False, "reason": "没填序列号"})
            continue
        for pool in POOLS:
            run_name = "{}-{}-{}".format(name, device["id"], pool)
            plan.append({
                "device": device["id"],
                "serial": device["serial"],
                "pool": pool,
                "run": run_name,
                "command": instrument_command(device["serial"], run_name, pool, None, "off", [], "adb"),
                "results": str(results_root / run_name),
            })
    return plan


def plan_markdown(plan: List[Dict[str, Any]], note: str) -> str:
    lines = [
        "# 基线 B 采集计划",
        "",
        note,
        "",
        "| 设备 | 池 | 运行名 | 结果目录 |",
        "|---|---|---|---|",
    ]
    for item in plan:
        lines.append("| {} | {} | {} | {} |".format(item["device"], item.get("pool") or "—", item.get("run") or "—", item.get("results") or "—"))
    lines += ["", "命令行:", "", "```sh"]
    lines += [" ".join(item["command"]) for item in plan if item.get("command")] or ["# 没有填序列号,未生成命令"]
    lines += ["```", ""]
    return "\n".join(lines)


def baseline_record(devices: Dict[str, Any], name: str) -> str:
    lines = [
        "# 基线 B 记录(同一构建、关闭核查标注)",
        "",
        "版本:{};构建:{};采集人:;采集日期:。".format(devices.get("version", ""), devices.get("build", "")),
        "",
        "| 设备 | 型号 | Android | 调优池成功率 | 保留池成功率 | 花费(元) | 备注 |",
        "|---|---|---|---|---|---|---|",
    ]
    for device in devices.get("devices") or []:
        lines.append("| {} | {} | {} | | | | |".format(device.get("id", ""), device.get("model", ""), device.get("android", "")))
    lines += [
        "",
        "## 口径",
        "",
        "- 两个池都跑完,中间不换构建、不改设置、不换模型。",
        "- `-e evalAnnotations off` 关掉核查标注;其余参数与该版本发布时一致。",
        "- 失败分类按评测器记的 `failureClass`;成功率按 `passed`。",
        "- 数字抄自每个运行目录的 `report.json`;没跑完的设备写「未执行」,不要填估算值。",
        "",
        "## 结果",
        "",
        "调优池成功率:;保留池成功率:;花费:;",
        "",
        "## 未执行说明",
        "",
        "- [ ] 没有可用真机 / 设备未授权:写明哪几台、卡在哪一步。",
        "",
    ]
    return "\n".join(lines)


def cmd_baseline(args: argparse.Namespace) -> int:
    devices_path = Path(args.devices)
    if not devices_path.is_file():
        raise EvalError("找不到设备清单 {}".format(devices_path))
    devices = json.loads(devices_path.read_text(encoding="utf-8"))
    if args.name and not RUN_NAME.match(args.name):
        raise EvalError("运行名前缀只能用字母、数字、下划线和短横线")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    plan = baseline_plan(devices, args.name, out)
    ready = [item for item in plan if item.get("command")]
    note = "未执行:这是计划。当前环境没有可用真机。" if not args.execute else "开始采集。"
    (out / "baseline-b.plan.md").write_text(plan_markdown(plan, note), encoding="utf-8")
    (out / "baseline-b.record.md").write_text(baseline_record(devices, args.name), encoding="utf-8")
    if not args.execute:
        print(plan_markdown(plan, note))
        if not ready:
            print("所有设备都没有序列号;只生成了计划与记录模板,没有运行任何评测。", file=sys.stderr)
        return 0
    missing = [item["device"] for item in plan if not item.get("command")]
    if missing:
        raise EvalError("这些设备没填序列号,不能开始采集:{}".format("、".join(missing)))
    summaries = []
    for item in ready:
        code = run_commands(item["command"], False, timeout=args.timeout)
        if code != 0:
            raise EvalError("{} 的 {} 池评测器返回 {}".format(item["device"], item["pool"], code))
        destination = Path(item["results"])
        pull_results(item["serial"], item["run"], destination, "adb", False)
        summary = summarize(item["run"], item["pool"], read_scores(destination), prices_from(args))
        write_report(destination, summary, None, prices_from(args))
        summaries.append(summary)
    aggregate = {
        "version": devices.get("version", ""),
        "build": devices.get("build", ""),
        "generatedAt": now_iso(),
        "runs": summaries,
        "tuneSuccessRate": _mean(summary["successRate"] for summary in summaries if summary["pool"] == "tune"),
        "holdoutSuccessRate": _mean(summary["successRate"] for summary in summaries if summary["pool"] == "holdout"),
        "costCnyMin": sum(summary["costCnyMin"] or 0 for summary in summaries),
        "costCnyMax": sum(summary["costCnyMax"] or 0 for summary in summaries),
    }
    (out / "baseline-b.json").write_text(json.dumps(aggregate, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("基线 B:{}".format(out / "baseline-b.json"))
    return 0


def _mean(values: Iterable[float]) -> Optional[float]:
    items = list(values)
    return round(sum(items) / len(items), 4) if items else None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Mika 真机评测一键封装")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_prices(target: argparse.ArgumentParser) -> None:
        target.add_argument("--price-in", type=float, help="每百万输入 token 单价")
        target.add_argument("--price-out", type=float, help="每百万输出 token 单价")
        target.add_argument("--price-cached", type=float, help="每百万缓存 token 单价")

    run = sub.add_parser("run", help="跑一个池并汇总")
    run.add_argument("--device", required=True, help="adb 序列号")
    run.add_argument("--pool", choices=POOLS, help="tune 或 holdout;不传跑两个池")
    run.add_argument("--name", required=True, help="运行名")
    run.add_argument("--set", help="只跑某个目录或 id 前缀")
    run.add_argument("--annotations", choices=("on", "off"), default="on", help="核查标注档(基线 B 用 off)")
    run.add_argument("--arg", action="append", default=[], help="额外 -e 参数,如 evalFlags=none")
    run.add_argument("--out", help="本地结果目录,默认 eval-results/<名字>")
    run.add_argument("--against", help="上一版的结果目录,给出时生成逐题对比")
    run.add_argument("--adb", default="adb")
    run.add_argument("--timeout", type=int, default=None)
    run.add_argument("--no-run", action="store_true", help="不启动评测器,只汇总已有结果")
    run.add_argument("--dry-run", action="store_true", help="只打印命令")
    add_prices(run)
    run.set_defaults(handler=cmd_run)

    report = sub.add_parser("report", help="汇总已有结果目录")
    report.add_argument("--dir", required=True)
    report.add_argument("--pool", choices=POOLS)
    report.add_argument("--against")
    add_prices(report)
    report.set_defaults(handler=cmd_report)

    compare_cmd = sub.add_parser("compare", help="两版逐题对比")
    compare_cmd.add_argument("--current", required=True)
    compare_cmd.add_argument("--previous", required=True)
    compare_cmd.add_argument("--out")
    add_prices(compare_cmd)
    compare_cmd.set_defaults(handler=cmd_compare)

    baseline = sub.add_parser("baseline", help="基线 B 采集(6 台固定设备、关闭标注)")
    baseline.add_argument("--devices", default="eval/baseline/devices.json")
    baseline.add_argument("--name", default="baseline-b")
    baseline.add_argument("--out", default="eval-results/baseline-b")
    baseline.add_argument("--execute", action="store_true", help="真的在 6 台设备上跑;默认只出计划")
    baseline.add_argument("--plan", action="store_true", help="只出计划(默认行为,保留这个开关便于脚本写清楚)")
    baseline.add_argument("--timeout", type=int, default=None)
    add_prices(baseline)
    baseline.set_defaults(handler=cmd_baseline)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.handler(args)
    except EvalError as error:
        print("错误:{}".format(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
