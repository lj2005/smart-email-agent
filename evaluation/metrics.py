"""
Metrics —— 评估指标

设计目标：
    提供分类任务常用的评估指标：accuracy / precision / recall / F1 / 分类报告。
    支持多分类场景（micro 平均），不依赖 sklearn，纯标准库实现。

    predictions 与 ground_truth 形态：
        1. 元素为可比较的标量（str / int）：用于分类标签比较
        2. 元素为 dict：会从 dict 中取 "category" 或 "label" 字段再比较

典型用法：
    from evaluation.metrics import Metrics

    m = Metrics()
    acc = m.accuracy(["work", "personal"], ["work", "personal"])  # 1.0
    f1 = m.f1_score(["work", "spam"], ["work", "personal"])
    report = m.classification_report(["work", "personal"], ["work", "personal"])
"""

import logging
from typing import Any, Dict, List, Optional, Sequence, Set


# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logger = logging.getLogger("metrics")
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
# Metrics —— 评估指标
# ----------------------------------------------------------------------------
class Metrics:
    """
    分类任务评估指标。

    所有方法接受 predictions / ground_truth 两个等长序列，
    内部统一规范化为标签列表后再计算。
    """

    # ------------------------------------------------------------------
    # 规范化：把预测/真值统一转成标签列表
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize(seq: Sequence[Any]) -> List[str]:
        """
        把预测/真值序列规范化为标签字符串列表。

        支持元素为标量或 dict：
            - dict 优先取 "category"，其次 "label"，再次 "prediction"
            - 标量直接 str()

        Args:
            seq: 原始序列

        Returns:
            标签字符串列表
        """
        result = []
        for item in seq:
            if isinstance(item, dict):
                label = (
                    item.get("category")
                    or item.get("label")
                    or item.get("prediction")
                    or ""
                )
                result.append(str(label))
            else:
                result.append(str(item))
        return result

    @staticmethod
    def _check_length(pred: Sequence[Any], truth: Sequence[Any]) -> None:
        """检查两个序列长度一致。"""
        if len(pred) != len(truth):
            raise ValueError(
                f"predictions 和 ground_truth 长度不一致："
                f"{len(pred)} != {len(truth)}"
            )

    # ------------------------------------------------------------------
    # accuracy
    # ------------------------------------------------------------------
    def accuracy(
        self,
        predictions: Sequence[Any],
        ground_truth: Sequence[Any],
    ) -> float:
        """
        准确率 = 正确预测数 / 总数。

        Args:
            predictions:  预测标签序列
            ground_truth: 真实标签序列

        Returns:
            准确率 [0.0, 1.0]；空序列返回 0.0
        """
        self._check_length(predictions, ground_truth)
        if not predictions:
            return 0.0
        pred = self._normalize(predictions)
        truth = self._normalize(ground_truth)
        correct = sum(1 for p, t in zip(pred, truth) if p == t)
        return correct / len(pred)

    # ------------------------------------------------------------------
    # precision（micro 平均）
    # ------------------------------------------------------------------
    def precision(
        self,
        predictions: Sequence[Any],
        ground_truth: Sequence[Any],
    ) -> float:
        """
        精确率（micro 平均）= TP / (TP + FP)。

        在多分类场景下，micro precision = micro recall = micro F1 = accuracy。
        本实现使用 micro 平均，适用于多分类整体评估。

        Args:
            predictions:  预测标签序列
            ground_truth: 真实标签序列

        Returns:
            精确率 [0.0, 1.0]
        """
        self._check_length(predictions, ground_truth)
        if not predictions:
            return 0.0
        pred = self._normalize(predictions)
        truth = self._normalize(ground_truth)

        tp, fp = 0, 0
        for p, t in zip(pred, truth):
            if p == t:
                tp += 1
            else:
                # 预测与真值不同 → 误判为某个标签，算作该预测标签的 FP
                fp += 1
        if tp + fp == 0:
            return 0.0
        return tp / (tp + fp)

    # ------------------------------------------------------------------
    # recall（micro 平均）
    # ------------------------------------------------------------------
    def recall(
        self,
        predictions: Sequence[Any],
        ground_truth: Sequence[Any],
    ) -> float:
        """
        召回率（micro 平均）= TP / (TP + FN)。

        Args:
            predictions:  预测标签序列
            ground_truth: 真实标签序列

        Returns:
            召回率 [0.0, 1.0]
        """
        self._check_length(predictions, ground_truth)
        if not predictions:
            return 0.0
        pred = self._normalize(predictions)
        truth = self._normalize(ground_truth)

        tp, fn = 0, 0
        for p, t in zip(pred, truth):
            if p == t:
                tp += 1
            else:
                # 真值未被预测到 → FN
                fn += 1
        if tp + fn == 0:
            return 0.0
        return tp / (tp + fn)

    # ------------------------------------------------------------------
    # F1（micro 平均）
    # ------------------------------------------------------------------
    def f1_score(
        self,
        predictions: Sequence[Any],
        ground_truth: Sequence[Any],
    ) -> float:
        """
        F1 分数 = 2 * P * R / (P + R)。

        Args:
            predictions:  预测标签序列
            ground_truth: 真实标签序列

        Returns:
            F1 分数 [0.0, 1.0]
        """
        p = self.precision(predictions, ground_truth)
        r = self.recall(predictions, ground_truth)
        if p + r == 0:
            return 0.0
        return 2 * p * r / (p + r)

    # ------------------------------------------------------------------
    # 分类报告（按类别统计）
    # ------------------------------------------------------------------
    def classification_report(
        self,
        predictions: Sequence[Any],
        ground_truth: Sequence[Any],
    ) -> Dict[str, Any]:
        """
        生成分类报告：每个类别的 precision / recall / f1 / support，
        外加整体 micro 指标。

        Args:
            predictions:  预测标签序列
            ground_truth: 真实标签序列

        Returns:
            {
                "per_class": {
                    "label_x": {"precision": .., "recall": .., "f1": .., "support": int},
                    ...
                },
                "micro": {"precision": .., "recall": .., "f1": ..},
                "accuracy": float,
                "macro_f1": float,   # 各类 F1 的算术平均
                "total": int,
            }
        """
        self._check_length(predictions, ground_truth)
        pred = self._normalize(predictions)
        truth = self._normalize(ground_truth)
        total = len(pred)

        # 收集所有标签
        all_labels: Set[str] = set(pred) | set(truth)

        per_class: Dict[str, Dict[str, Any]] = {}
        for label in sorted(all_labels):
            tp = sum(1 for p, t in zip(pred, truth) if p == label and t == label)
            fp = sum(1 for p, t in zip(pred, truth) if p == label and t != label)
            fn = sum(1 for p, t in zip(pred, truth) if p != label and t == label)
            support = sum(1 for t in truth if t == label)

            p = tp / (tp + fp) if (tp + fp) > 0 else 0.0
            r = tp / (tp + fn) if (tp + fn) > 0 else 0.0
            f1 = 2 * p * r / (p + r) if (p + r) > 0 else 0.0

            per_class[label] = {
                "precision": round(p, 4),
                "recall": round(r, 4),
                "f1": round(f1, 4),
                "support": support,
            }

        # macro F1：各类 F1 算术平均
        if per_class:
            macro_f1 = sum(c["f1"] for c in per_class.values()) / len(per_class)
        else:
            macro_f1 = 0.0

        acc = self.accuracy(predictions, ground_truth)
        micro_p = self.precision(predictions, ground_truth)
        micro_r = self.recall(predictions, ground_truth)
        micro_f1 = self.f1_score(predictions, ground_truth)

        return {
            "per_class": per_class,
            "micro": {
                "precision": round(micro_p, 4),
                "recall": round(micro_r, 4),
                "f1": round(micro_f1, 4),
            },
            "accuracy": round(acc, 4),
            "macro_f1": round(macro_f1, 4),
            "total": total,
        }


# ----------------------------------------------------------------------------
# 命令行自测
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("Metrics 自测")
    print("=" * 60)

    m = Metrics()

    # 1. 完美预测
    pred = ["work", "personal", "spam", "work"]
    truth = ["work", "personal", "spam", "work"]
    print(f"\n--- 完美预测 ---")
    print(f"accuracy:  {m.accuracy(pred, truth)}")
    print(f"precision: {m.precision(pred, truth)}")
    print(f"recall:    {m.recall(pred, truth)}")
    print(f"f1:        {m.f1_score(pred, truth)}")
    assert m.accuracy(pred, truth) == 1.0
    assert m.precision(pred, truth) == 1.0
    assert m.recall(pred, truth) == 1.0
    assert m.f1_score(pred, truth) == 1.0

    # 2. 部分错误
    pred = ["work", "personal", "spam", "work"]
    truth = ["work", "personal", "personal", "work"]
    print(f"\n--- 部分错误 ---")
    acc = m.accuracy(pred, truth)
    print(f"accuracy: {acc}")
    assert acc == 0.75
    p = m.precision(pred, truth)
    r = m.recall(pred, truth)
    f1 = m.f1_score(pred, truth)
    print(f"precision: {p}, recall: {r}, f1: {f1}")
    # 3 个正确 / 4 个 → 0.75
    assert p == 0.75
    assert r == 0.75

    # 3. 全部错误
    pred = ["work", "work"]
    truth = ["spam", "spam"]
    print(f"\n--- 全部错误 ---")
    print(f"accuracy: {m.accuracy(pred, truth)}")
    assert m.accuracy(pred, truth) == 0.0
    assert m.precision(pred, truth) == 0.0
    assert m.recall(pred, truth) == 0.0
    assert m.f1_score(pred, truth) == 0.0

    # 4. 空序列
    print(f"\n--- 空序列 ---")
    assert m.accuracy([], []) == 0.0
    assert m.f1_score([], []) == 0.0

    # 5. 长度不一致
    try:
        m.accuracy(["a"], ["a", "b"])
        assert False, "应抛出 ValueError"
    except ValueError as e:
        print(f"长度不一致报错 ✅：{e}")

    # 6. dict 元素
    pred_dicts = [{"category": "work"}, {"category": "spam"}]
    truth_dicts = [{"category": "work"}, {"category": "personal"}]
    acc = m.accuracy(pred_dicts, truth_dicts)
    print(f"\n--- dict 元素 ---")
    print(f"accuracy: {acc}")
    assert acc == 0.5

    # 7. 分类报告
    report = m.classification_report(pred, truth)
    print(f"\n--- 分类报告 ---")
    import json
    print(json.dumps(report, ensure_ascii=False, indent=2))
    assert "per_class" in report
    assert "micro" in report
    assert "accuracy" in report
    assert "macro_f1" in report
    assert report["total"] == 2
    assert "work" in report["per_class"]
    assert "spam" in report["per_class"]
    # 注意：测试数据 pred=["work","work"], truth=["spam","spam"] 只涉及 work 和 spam

    # 8. 报告中的数值正确性
    work_stats = report["per_class"]["work"]
    # work: 预测 2 次（都错），真值 0 次 → TP=0, FP=2, FN=0
    assert work_stats["support"] == 0
    assert work_stats["precision"] == 0.0

    spam_stats = report["per_class"]["spam"]
    # spam: 预测 0 次，真值 2 次 → TP=0, FP=0, FN=2
    assert spam_stats["support"] == 2
    assert spam_stats["recall"] == 0.0

    print("\n✅ Metrics 自测通过")
