"""
ReportGenerator —— 评估报告生成器

设计目标：
    把 Evaluator 产生的评估结果（dict）转换为可读的报告字符串，
    支持 text / markdown / json 三种格式输出。

    与 Evaluator 的关系：
    Evaluator 负责"算"，ReportGenerator 负责"看"。
    Evaluator 输出结构化数据，ReportGenerator 把它渲染成报告。

典型用法：
    from evaluation.report_generator import ReportGenerator

    gen = ReportGenerator()
    print(gen.generate(results, format="markdown"))
    print(gen.to_json(results))
"""

import json
import logging
from typing import Any, Dict


# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logger = logging.getLogger("report_generator")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(_handler)
logger.setLevel(logging.DEBUG)


# ----------------------------------------------------------------------------
# ReportGenerator —— 报告生成器
# ----------------------------------------------------------------------------
class ReportGenerator:
    """
    评估报告生成器。

    把评估结果 dict 转换为 text / markdown / json 格式的字符串。
    自动识别单个评估结果与多 Agent 对比结果（含 _summary 字段）。
    """

    def __init__(self):
        """初始化报告生成器。"""
        logger.info("ReportGenerator 初始化")

    # ------------------------------------------------------------------
    # 通用入口：按格式生成
    # ------------------------------------------------------------------
    def generate(self, results: Dict[str, Any], format: str = "text") -> str:
        """
        按指定格式生成报告。

        Args:
            results: 评估结果 dict（Evaluator.evaluate / compare 的输出）
            format:  "text" / "markdown" / "json"

        Returns:
            报告字符串
        """
        format = (format or "text").lower()
        if format == "json":
            return self.to_json(results)
        if format == "markdown":
            return self.to_markdown(results)
        # 默认 text
        return self._to_text(results)

    # ------------------------------------------------------------------
    # Markdown 格式
    # ------------------------------------------------------------------
    def to_markdown(self, results: Dict[str, Any]) -> str:
        """
        生成 Markdown 格式报告。

        Args:
            results: 评估结果 dict

        Returns:
            Markdown 字符串
        """
        results = results or {}
        # 判断是单个评估结果还是对比结果
        if "_summary" in results:
            return self._markdown_comparison(results)
        return self._markdown_single(results)

    # ------------------------------------------------------------------
    # JSON 格式
    # ------------------------------------------------------------------
    def to_json(self, results: Dict[str, Any]) -> str:
        """
        生成 JSON 格式报告。

        Args:
            results: 评估结果 dict

        Returns:
            JSON 字符串（含 indent，便于阅读）
        """
        return json.dumps(results, ensure_ascii=False, indent=2, default=str)

    # ------------------------------------------------------------------
    # 纯文本格式（默认）
    # ------------------------------------------------------------------
    def _to_text(self, results: Dict[str, Any]) -> str:
        """
        生成纯文本格式报告。

        Args:
            results: 评估结果 dict

        Returns:
            纯文本字符串
        """
        results = results or {}
        if "_summary" in results:
            return self._text_comparison(results)
        return self._text_single(results)

    # ------------------------------------------------------------------
    # 单个评估结果渲染
    # ------------------------------------------------------------------
    def _text_single(self, results: Dict[str, Any]) -> str:
        """渲染单个 Agent 的评估结果为纯文本。"""
        lines = []
        lines.append("=" * 60)
        lines.append("评估报告（单个 Agent）")
        lines.append("=" * 60)

        total = results.get("total", 0)
        success = results.get("successful", 0)
        failed = results.get("failed", 0)
        elapsed = results.get("elapsed_ms", 0)
        metrics = results.get("metrics", {}) or {}

        lines.append(f"总数：{total}，成功：{success}，失败：{failed}")
        lines.append(f"耗时：{elapsed} ms")
        lines.append("")

        # 指标
        lines.append("--- 整体指标 ---")
        lines.append(f"accuracy:  {metrics.get('accuracy', 0.0)}")
        lines.append(f"macro_f1:  {metrics.get('macro_f1', 0.0)}")
        micro = metrics.get("micro", {}) or {}
        lines.append(
            f"micro:     precision={micro.get('precision', 0.0)}, "
            f"recall={micro.get('recall', 0.0)}, f1={micro.get('f1', 0.0)}"
        )
        lines.append("")

        # 按类别
        per_class = metrics.get("per_class", {}) or {}
        if per_class:
            lines.append("--- 按类别 ---")
            lines.append(
                f"{'类别':<15} {'precision':<12} {'recall':<12} "
                f"{'f1':<12} {'support':<10}"
            )
            for label, stats in per_class.items():
                lines.append(
                    f"{label:<15} {stats.get('precision', 0.0):<12} "
                    f"{stats.get('recall', 0.0):<12} "
                    f"{stats.get('f1', 0.0):<12} {stats.get('support', 0):<10}"
                )
            lines.append("")

        # 错误
        errors = results.get("errors", []) or []
        if errors:
            lines.append(f"--- 错误（{len(errors)} 条）---")
            for e in errors[:10]:  # 只显示前 10 条
                lines.append(
                    f"  [#{e.get('index', '?')}] {e.get('email_id', '')}: {e.get('error', '')}"
                )
            if len(errors) > 10:
                lines.append(f"  ...(还有 {len(errors) - 10} 条)")

        return "\n".join(lines)

    def _markdown_single(self, results: Dict[str, Any]) -> str:
        """渲染单个 Agent 的评估结果为 Markdown。"""
        lines = []
        lines.append("# 评估报告")
        lines.append("")

        total = results.get("total", 0)
        success = results.get("successful", 0)
        failed = results.get("failed", 0)
        elapsed = results.get("elapsed_ms", 0)
        metrics = results.get("metrics", {}) or {}

        lines.append("## 概览")
        lines.append("")
        lines.append(f"- 总数：**{total}**")
        lines.append(f"- 成功：**{success}**")
        lines.append(f"- 失败：**{failed}**")
        lines.append(f"- 耗时：**{elapsed} ms**")
        lines.append("")

        lines.append("## 整体指标")
        lines.append("")
        lines.append(f"- accuracy: `{metrics.get('accuracy', 0.0)}`")
        lines.append(f"- macro_f1: `{metrics.get('macro_f1', 0.0)}`")
        micro = metrics.get("micro", {}) or {}
        lines.append(
            f"- micro: precision=`{micro.get('precision', 0.0)}`, "
            f"recall=`{micro.get('recall', 0.0)}`, f1=`{micro.get('f1', 0.0)}`"
        )
        lines.append("")

        per_class = metrics.get("per_class", {}) or {}
        if per_class:
            lines.append("## 按类别")
            lines.append("")
            lines.append("| 类别 | precision | recall | f1 | support |")
            lines.append("|------|-----------|--------|----|---------|")
            for label, stats in per_class.items():
                lines.append(
                    f"| {label} | {stats.get('precision', 0.0)} | "
                    f"{stats.get('recall', 0.0)} | {stats.get('f1', 0.0)} | "
                    f"{stats.get('support', 0)} |"
                )
            lines.append("")

        errors = results.get("errors", []) or []
        if errors:
            lines.append(f"## 错误（{len(errors)} 条）")
            lines.append("")
            for e in errors[:10]:
                lines.append(
                    f"- #{e.get('index', '?')} `{e.get('email_id', '')}`: "
                    f"{e.get('error', '')}"
                )
            if len(errors) > 10:
                lines.append(f"- ...(还有 {len(errors) - 10} 条)")

        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 多 Agent 对比渲染
    # ------------------------------------------------------------------
    def _text_comparison(self, results: Dict[str, Any]) -> str:
        """渲染多 Agent 对比结果为纯文本。"""
        summary = results.get("_summary", {}) or {}
        lines = []
        lines.append("=" * 60)
        lines.append(f"多 Agent 对比报告（{len(summary)} 个 Agent）")
        lines.append("=" * 60)
        lines.append("")

        lines.append(
            f"{'Agent':<15} {'accuracy':<12} {'macro_f1':<12} "
            f"{'success':<10} {'failed':<8} {'ms':<8}"
        )
        lines.append("-" * 65)
        for name, s in summary.items():
            lines.append(
                f"{name:<15} {s.get('accuracy', 0.0):<12} "
                f"{s.get('macro_f1', 0.0):<12} {s.get('successful', 0):<10} "
                f"{s.get('failed', 0):<8} {s.get('elapsed_ms', 0):<8}"
            )

        # 找出最佳 Agent
        if summary:
            best = max(summary.items(), key=lambda kv: kv[1].get("accuracy", 0.0))
            lines.append("")
            lines.append(f"最佳 Agent：{best[0]} (accuracy={best[1].get('accuracy', 0.0)})")

        return "\n".join(lines)

    def _markdown_comparison(self, results: Dict[str, Any]) -> str:
        """渲染多 Agent 对比结果为 Markdown。"""
        summary = results.get("_summary", {}) or {}
        lines = []
        lines.append("# 多 Agent 对比报告")
        lines.append("")
        lines.append(f"对比 Agent 数：**{len(summary)}**")
        lines.append("")

        lines.append("| Agent | accuracy | macro_f1 | success | failed | ms |")
        lines.append("|-------|----------|----------|---------|--------|----|")
        for name, s in summary.items():
            lines.append(
                f"| {name} | {s.get('accuracy', 0.0)} | "
                f"{s.get('macro_f1', 0.0)} | {s.get('successful', 0)} | "
                f"{s.get('failed', 0)} | {s.get('elapsed_ms', 0)} |"
            )
        lines.append("")

        # 找出最佳 Agent
        if summary:
            best = max(summary.items(), key=lambda kv: kv[1].get("accuracy", 0.0))
            lines.append(f"**最佳 Agent**：`{best[0]}` (accuracy={best[1].get('accuracy', 0.0)})")

        return "\n".join(lines)


# ----------------------------------------------------------------------------
# 命令行自测
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("ReportGenerator 自测")
    print("=" * 60)

    gen = ReportGenerator()

    # 1. 构造单个评估结果
    single_results = {
        "total": 4,
        "successful": 3,
        "failed": 1,
        "elapsed_ms": 1234,
        "metrics": {
            "accuracy": 0.75,
            "macro_f1": 0.7,
            "micro": {"precision": 0.75, "recall": 0.75, "f1": 0.75},
            "per_class": {
                "work": {"precision": 1.0, "recall": 0.5, "f1": 0.667, "support": 2},
                "personal": {"precision": 0.5, "recall": 1.0, "f1": 0.667, "support": 1},
                "spam": {"precision": 1.0, "recall": 1.0, "f1": 1.0, "support": 1},
            },
        },
        "errors": [
            {"index": 1, "email_id": "e1", "error": "LLM 调用失败"},
        ],
        "predictions": [],
        "ground_truths": [],
    }

    # 2. text 格式
    print("\n--- text 格式 ---")
    text = gen.generate(single_results, format="text")
    print(text)
    assert "评估报告" in text
    assert "accuracy" in text
    assert "work" in text
    assert "LLM 调用失败" in text

    # 3. markdown 格式
    print("\n--- markdown 格式 ---")
    md = gen.generate(single_results, format="markdown")
    print(md)
    assert "# 评估报告" in md
    assert "| 类别 |" in md or "| 类别" in md
    assert "accuracy" in md
    assert "## 按类别" in md

    # 4. json 格式
    print("\n--- json 格式 ---")
    js = gen.generate(single_results, format="json")
    print(js[:200] + "...")
    parsed = json.loads(js)
    assert parsed["total"] == 4
    assert parsed["metrics"]["accuracy"] == 0.75

    # 5. 多 Agent 对比结果
    comparison_results = {
        "perfect": {
            "total": 4, "successful": 4, "failed": 0, "elapsed_ms": 1000,
            "metrics": {"accuracy": 1.0, "macro_f1": 1.0, "per_class": {}},
        },
        "partial": {
            "total": 4, "successful": 4, "failed": 0, "elapsed_ms": 2000,
            "metrics": {"accuracy": 0.5, "macro_f1": 0.4, "per_class": {}},
        },
        "_summary": {
            "perfect": {"total": 4, "successful": 4, "failed": 0,
                        "accuracy": 1.0, "macro_f1": 1.0, "elapsed_ms": 1000},
            "partial": {"total": 4, "successful": 4, "failed": 0,
                        "accuracy": 0.5, "macro_f1": 0.4, "elapsed_ms": 2000},
        },
    }

    # text 对比
    print("\n--- 多 Agent 对比 (text) ---")
    text_cmp = gen.generate(comparison_results, format="text")
    print(text_cmp)
    assert "多 Agent 对比报告" in text_cmp
    assert "perfect" in text_cmp
    assert "partial" in text_cmp
    assert "最佳 Agent" in text_cmp

    # markdown 对比
    print("\n--- 多 Agent 对比 (markdown) ---")
    md_cmp = gen.generate(comparison_results, format="markdown")
    print(md_cmp)
    assert "# 多 Agent 对比报告" in md_cmp
    assert "perfect" in md_cmp
    assert "最佳 Agent" in md_cmp

    # 6. format 默认值
    assert gen.generate(single_results) == gen.generate(single_results, format="text")

    # 7. format 大小写容错
    assert gen.generate(single_results, format="TEXT").startswith("==")
    assert gen.generate(single_results, format="Markdown").startswith("#")

    # 8. 空结果容错
    empty_text = gen.generate({}, format="text")
    print(f"\n空结果 text: {empty_text!r}")
    assert "评估报告" in empty_text
    empty_json = gen.generate({}, format="json")
    assert json.loads(empty_json) == {}

    print("\n✅ ReportGenerator 自测通过")
