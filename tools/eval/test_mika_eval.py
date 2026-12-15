import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import mika_eval


def score(task_id, passed, failure=None, outcome="succeeded", tokens=(1000, 200), metrics=None):
    return {
        "id": task_id,
        "passed": passed,
        "falseSuccess": False,
        "unverified": False,
        "failureClass": failure,
        "outcome": outcome,
        "steps": 5,
        "wallMs": 20_000,
        "modelCalls": 4,
        "inputTokens": tokens[0],
        "outputTokens": tokens[1],
        "cachedTokens": 100,
        "metrics": metrics if metrics is not None else {"firstFeedbackMs": 3000},
    }


def write_scores(directory, rows):
    path = Path(directory) / "scores.jsonl"
    path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8")
    return path


class SummarizeTest(unittest.TestCase):
    def test_success_rate_cost_and_failures(self):
        rows = [
            score("a", True, metrics={"firstFeedbackMs": 2000, "deepSeekCost": {"minCny": "0.10", "maxCny": "0.12"}}),
            score("b", False, "route", outcome="failed", metrics={"firstFeedbackMs": 4000, "deepSeekCost": {"minCny": "0.20", "maxCny": "0.22"}}),
            score("c", False, "route", outcome="error", metrics={"firstFeedbackMs": None}),
        ]
        summary = mika_eval.summarize("demo", "tune", rows, {"input": 1.0, "output": 2.0, "cached": 0.5})
        self.assertEqual(3, summary["tasks"])
        self.assertEqual(1, summary["passed"])
        self.assertAlmostEqual(1 / 3, summary["successRate"], places=4)
        self.assertEqual({"route": 2}, summary["failureClasses"])
        self.assertEqual(1, summary["interrupted"])
        self.assertAlmostEqual(0.30, summary["costCnyMin"], places=4)
        self.assertAlmostEqual(0.34, summary["costCnyMax"], places=4)
        self.assertIsNotNone(summary["costCnyEstimated"])
        self.assertEqual(3000, summary["medianFirstFeedbackMs"])
        markdown = mika_eval.summary_markdown(summary)
        self.assertIn("失败分类", markdown)
        self.assertIn("route", markdown)
        self.assertIn("33.33%", markdown)

    def test_prices_are_not_invented_when_missing(self):
        summary = mika_eval.summarize("demo", "holdout", [score("a", True)], None)
        self.assertIsNone(summary["costCnyMin"])
        self.assertIsNone(summary["costCnyEstimated"])


class CompareTest(unittest.TestCase):
    def test_regression_and_class_change(self):
        previous = mika_eval.summarize("old", "tune", [score("a", True), score("b", True)], None)
        current = mika_eval.summarize("new", "tune", [score("a", False, "route"), score("b", True)], None)
        text = mika_eval.compare(current, previous)
        self.assertIn("回归:a", text)
        self.assertIn("| a | 通过 → 未过 |", text)
        self.assertIn("route", text)
        self.assertIn("-50.0pp", text)

    def test_round_trip_files(self):
        with tempfile.TemporaryDirectory() as temp:
            old = Path(temp) / "old"
            new = Path(temp) / "new"
            old.mkdir()
            new.mkdir()
            write_scores(old, [score("a", True)])
            write_scores(new, [score("a", True)])
            old_summary = mika_eval.load_summary(old)
            new_summary = mika_eval.summarize(new.name, "tune", mika_eval.read_scores(new), None)
            mika_eval.write_report(new, new_summary, old, None)
            self.assertTrue((new / "report.json").is_file())
            self.assertTrue((new / "summary.md").is_file())
            self.assertTrue((new / "compare.md").is_file())
            self.assertEqual(old_summary["tasks"], 1)
            self.assertIn("无", (new / "compare.md").read_text(encoding="utf-8"))


class CommandTest(unittest.TestCase):
    def test_command_contains_pool_and_annotation_switch(self):
        command = mika_eval.instrument_command("SERIAL", "v0.2.0-tune", "holdout", "read/content", "off", ["evalFlags=none"], "adb")
        self.assertEqual(["adb", "-s", "SERIAL", "shell", "am", "instrument", "-w"], command[:7])
        self.assertIn("evalSplit", command)
        self.assertIn("holdout", command)
        self.assertIn("evalAnnotations", command)
        self.assertIn("off", command)
        self.assertEqual("com.wangzan101.mika.test/androidx.test.runner.AndroidJUnitRunner", command[-1])

    def test_bad_pool_and_name_rejected(self):
        with self.assertRaises(mika_eval.EvalError):
            mika_eval.instrument_command("S", "", "tune", None, "on", [], "adb")
        with self.assertRaises(mika_eval.EvalError):
            mika_eval.instrument_command("S", "ok", "all", None, "on", [], "adb")


class BaselineTest(unittest.TestCase):
    def devices(self, filled=True):
        return {
            "version": "0.2.0",
            "build": "annotations-off",
            "devices": [
                {"id": "b{}".format(i), "serial": "S{}".format(i) if filled else "", "model": "m", "android": "15"}
                for i in range(6)
            ],
        }

    def test_plan_runs_both_pools_on_six_devices(self):
        plan = mika_eval.baseline_plan(self.devices(), "baseline-b", Path("out"))
        self.assertEqual(12, len(plan))
        self.assertEqual({"tune", "holdout"}, {item["pool"] for item in plan})
        self.assertTrue(all("evalAnnotations" in item["command"] for item in plan))

    def test_plan_requires_exactly_six_devices(self):
        devices = self.devices()
        devices["devices"] = devices["devices"][:5]
        with self.assertRaises(mika_eval.EvalError):
            mika_eval.baseline_plan(devices, "baseline-b", Path("out"))

    def test_unfilled_devices_only_produce_plan(self):
        plan = mika_eval.baseline_plan(self.devices(filled=False), "baseline-b", Path("out"))
        self.assertEqual(6, len(plan))
        self.assertFalse(any(item.get("command") for item in plan))
        text = mika_eval.plan_markdown(plan, "未执行")
        self.assertIn("没有填序列号", text)


if __name__ == "__main__":
    unittest.main()
