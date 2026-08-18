"""
评估（Evaluation）模块总入口 —— 数据集、指标、评估器、报告生成。

导出：
    EvaluationDataset —— 评估数据集（加载/管理/切分评估项）
    Metrics           —— 评估指标（accuracy/precision/recall/F1/分类报告，纯标准库）
    Evaluator         —— 评估器（组合数据集与指标，对单个或多个 Agent 评估）
    ReportGenerator   —— 报告生成器（评估结果 → text/markdown/json 报告）
"""

from evaluation.dataset import EvaluationDataset
from evaluation.metrics import Metrics
from evaluation.evaluator import Evaluator
from evaluation.report_generator import ReportGenerator

__all__ = [
    "EvaluationDataset",
    "Metrics",
    "Evaluator",
    "ReportGenerator",
]
