"""
Benchmark 开发集调优指标 —— 行动项F1、格式合规、分层决策、状态匹配

与现有 metrics.py 的关系：
    - metrics.py：分类任务基础指标（accuracy/precision/recall/F1）
    - 本文件：开发集调优阶段的扩展评测指标，针对邮件Agent的输出结构

指标列表：
    1. compute_action_f1()          — 行动项提取 F1（关键词匹配）
    2. check_format_compliance()    — 草稿JSON格式合规率
    3. check_layer_decision()       — 分层决策正确率（skip/simple/tool）
    4. check_state_changes()        — SQLite状态匹配（草稿/任务数验证，任务数>=标注即通过）
    5. check_confidence_range()     — 置信度范围校验（0-100）
    6. check_summary_coverage()     — 摘要关键词覆盖率
    7. check_draft_keywords()       — 草稿关键词命中率
    8. check_needs_reply()          — needs_reply 正确率
"""

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple


# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logger = logging.getLogger("benchmark_metrics")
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
# 1. 行动项 F1（精确匹配版）
# ----------------------------------------------------------------------------
def normalize_action_text(text: str) -> str:
    """
    规范化行动项文本，用于比较。
    - 去首尾空格
    - 去多余空格
    - 统一标点
    """
    text = str(text or "").strip()
    text = re.sub(r"\s+", " ", text)
    text = text.replace("，", ",").replace("。", ",").replace("；", ",")
    text = re.sub(r"[,.]+$", "", text)  # 去末尾标点
    return text


def compute_action_f1(
    predicted_items: List[Dict[str, Any]],
    expected_items: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    计算行动项提取的 Precision / Recall / F1。

    匹配规则（v1.1 关键词匹配）：
        - 标注用 keywords 字段（关键词列表）
        - Agent提取的 action 文本包含标注的所有关键词 → 匹配
        - 如果标注没有 keywords 字段，则降级为精确匹配

    Args:
        predicted_items: Agent提取的行动项列表 [{"action": "...", "deadline": "...", "assignee": "..."}]
        expected_items: 标注的行动项列表 [{"keywords": [...], "deadline": "...", "assignee": "..."}]

    Returns:
        {"precision": float, "recall": float, "f1": float, "matched": int, "predicted": int, "expected": int}
    """
    predicted = [str(item.get("action", "")) for item in (predicted_items or [])]
    expected = [item for item in (expected_items or [])]

    if not predicted and not expected:
        return {"precision": 1.0, "recall": 1.0, "f1": 1.0, "matched": 0, "predicted": 0, "expected": 0}

    if not predicted:
        return {"precision": 0.0, "recall": 0.0, "f1": 0.0, "matched": 0, "predicted": 0, "expected": len(expected)}

    if not expected:
        return {"precision": 0.0, "recall": 0.0, "f1": 0.0, "matched": 0, "predicted": len(predicted), "expected": 0}

    # 关键词匹配
    matched = 0
    expected_matched = [False] * len(expected)

    for pred_action in predicted:
        for i, exp_item in enumerate(expected):
            if expected_matched[i]:
                continue

            # 获取标注的关键词
            keywords = exp_item.get("keywords", [])
            if keywords:
                # 关键词匹配：pred_action 包含所有关键词
                if all(kw in pred_action for kw in keywords):
                    matched += 1
                    expected_matched[i] = True
                    break
            else:
                # 降级为精确匹配
                exp_action = str(exp_item.get("action", "")).replace(" ", "").strip()
                pred_norm = pred_action.replace(" ", "").strip()
                if pred_norm == exp_action:
                    matched += 1
                    expected_matched[i] = True
                    break

    precision = matched / len(predicted) if predicted else 0.0
    recall = matched / len(expected) if expected else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0.0

    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "matched": matched,
        "predicted": len(predicted),
        "expected": len(expected),
    }

# ----------------------------------------------------------------------------
# 2. 草稿JSON格式合规检查
# ----------------------------------------------------------------------------
def check_format_compliance(draft: Optional[Dict[str, Any]]) -> Tuple[bool, List[str]]:
    """
    检查草稿JSON格式是否合规。

    必需字段：subject, body, to, cc, tone, key_points_addressed
    可选字段：skipped, _meta

    Args:
        draft: 草稿dict（可能为None）

    Returns:
        (是否合规, 缺失/错误字段列表)
    """
    if draft is None:
        return False, ["draft为None"]

    required_fields = ["subject", "body", "to", "cc", "tone", "key_points_addressed"]
    errors = []

    for field in required_fields:
        if field not in draft:
            errors.append(f"缺少字段: {field}")

    # 检查字段类型
    if "subject" in draft and not isinstance(draft["subject"], str):
        errors.append("subject应为str")
    if "body" in draft and not isinstance(draft["body"], str):
        errors.append("body应为str")
    if "to" in draft and not isinstance(draft["to"], str):
        errors.append("to应为str")
    if "cc" in draft and not isinstance(draft["cc"], str):
        errors.append("cc应为str")
    if "tone" in draft and not isinstance(draft["tone"], str):
        errors.append("tone应为str")
    if "key_points_addressed" in draft and not isinstance(draft["key_points_addressed"], list):
        errors.append("key_points_addressed应为list")

    return (len(errors) == 0, errors)


# ----------------------------------------------------------------------------
# 3. 分层决策正确率
# ----------------------------------------------------------------------------
def check_layer_decision(
    draft: Optional[Dict[str, Any]],
    expected_layer: str,
) -> Tuple[bool, str]:
    """
    检查分层决策是否正确。

    Args:
        draft: 草稿dict（可能为None）
        expected_layer: 期望的层级 "skip" / "simple" / "tool"

    Returns:
        (是否正确, 实际层级)
    """
    if draft is None:
        return False, "无草稿"

    meta = draft.get("_meta", {}) or {}
    actual_layer = meta.get("mode", "unknown")

    # skip模式：draft.skipped=True 或 mode=skip
    if expected_layer == "skip":
        is_skip = draft.get("skipped", False) or actual_layer == "skip"
        return is_skip, actual_layer

    # simple/tool模式：mode必须匹配
    return actual_layer == expected_layer, actual_layer


# ----------------------------------------------------------------------------
# 4. SQLite状态匹配（草稿/任务数验证）
# ----------------------------------------------------------------------------
def check_state_changes(
    actual_drafts_count: int,
    actual_tasks_count: int,
    expected_drafts_count: int,
    expected_tasks_count: int,
) -> Tuple[bool, Dict[str, Any]]:
    """
    检查SQLite状态变化是否符合预期。

    草稿数：必须完全相等（0或1）
    任务数：Agent提取数 >= 标注数 即通过（允许提取更多，不允许提取更少）
           设计原则：宁可多提不可漏提
    """
    drafts_match = actual_drafts_count == expected_drafts_count
    # 任务数：至少覆盖标注要求
    tasks_match = actual_tasks_count >= expected_tasks_count

    return drafts_match and tasks_match, {
        "drafts": {"actual": actual_drafts_count, "expected": expected_drafts_count, "match": drafts_match},
        "tasks": {
            "actual": actual_tasks_count,
            "expected": expected_tasks_count,
            "match": tasks_match,
            "rule": ">= 通过（允许提取更多）"
        },
    }


# ----------------------------------------------------------------------------
# 5. 置信度范围校验
# ----------------------------------------------------------------------------
def check_confidence_range(confidence: Any) -> Tuple[bool, str]:
    """
    检查置信度是否在 [0, 100] 范围内。

    已知Bug：confidence可能显示170等异常值（Bug4），需专门检测。

    Args:
        confidence: 置信度值（可能是int/float/str/None）

    Returns:
        (是否在范围内, 描述)
    """
    if confidence is None:
        return True, "无置信度"

    try:
        val = float(confidence)
    except (ValueError, TypeError):
        return False, f"置信度不可解析: {confidence!r}"

    if 0 <= val <= 100:
        return True, f"置信度正常: {val}"
    else:
        return False, f"置信度越界: {val}"


# ----------------------------------------------------------------------------
# 6. 摘要关键词覆盖率
# ----------------------------------------------------------------------------
def check_summary_coverage(
    summary_text: str,
    keywords: List[str],
) -> Tuple[float, List[str]]:
    """
    检查摘要中覆盖了多少个关键词。

    Args:
        summary_text: 摘要文本
        keywords: 期望出现的关键词列表

    Returns:
        (覆盖率 0.0-1.0, 命中的关键词列表)
    """
    if not keywords:
        return 1.0, []

    summary_text = str(summary_text or "")
    matched_keywords = [kw for kw in keywords if kw in summary_text]
    coverage = len(matched_keywords) / len(keywords)

    return round(coverage, 4), matched_keywords


# ----------------------------------------------------------------------------
# 7. 草稿关键词命中率
# ----------------------------------------------------------------------------
def check_draft_keywords(
    draft_body: str,
    keywords: List[str],
) -> Tuple[float, List[str]]:
    """
    检查草稿正文中包含了多少个关键词。

    Args:
        draft_body: 草稿正文
        keywords: 期望出现的关键词列表

    Returns:
        (命中率 0.0-1.0, 命中的关键词列表)
    """
    if not keywords:
        return 1.0, []

    draft_body = str(draft_body or "")
    matched_keywords = [kw for kw in keywords if kw in draft_body]
    hit_rate = len(matched_keywords) / len(keywords)

    return round(hit_rate, 4), matched_keywords


# ----------------------------------------------------------------------------
# 8. needs_reply 正确率
# ----------------------------------------------------------------------------
def check_needs_reply(
    actual_needs_reply: Optional[bool],
    expected_needs_reply: bool,
) -> bool:
    """
    检查 needs_reply 判断是否正确。

    Args:
        actual_needs_reply: Agent判断的needs_reply（可能为None）
        expected_needs_reply: 标注的needs_reply

    Returns:
        是否正确
    """
    if actual_needs_reply is None:
        return False
    return bool(actual_needs_reply) == bool(expected_needs_reply)


# ----------------------------------------------------------------------------
# 命令行自测
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("Benchmark Metrics 自测")
    print("=" * 60)

    # 1. 行动项F1
    print("\n--- 行动项F1 ---")
    pred_actions = [
        {"action": "参加产品评审会", "deadline": "2026-08-21 15:00", "assignee": "自己"},
        {"action": "准备材料", "deadline": "2026-08-21", "assignee": "自己"},
    ]
    exp_actions = [
        {"action": "参加产品评审会", "deadline": "2026-08-21 15:00", "assignee": "自己"},
        {"action": "准备评审材料", "deadline": "2026-08-21", "assignee": "自己"},
    ]
    f1_result = compute_action_f1(pred_actions, exp_actions)
    print(f"F1结果：{f1_result}")
    assert f1_result["matched"] == 1  # 只有1个完全匹配
    assert f1_result["precision"] == 0.5
    assert f1_result["recall"] == 0.5

    # 空行动项
    f1_empty = compute_action_f1([], [])
    print(f"空行动项F1：{f1_empty}")
    assert f1_empty["f1"] == 1.0  # 双方都空，F1=1

    # 2. 格式合规
    print("\n--- 格式合规 ---")
    good_draft = {
        "subject": "Re: 测试",
        "body": "正文",
        "to": "a@b.com",
        "cc": "",
        "tone": "正式",
        "key_points_addressed": [],
    }
    ok, errors = check_format_compliance(good_draft)
    print(f"合规草稿：{ok}, 错误：{errors}")
    assert ok is True

    bad_draft = {"subject": "Re: 测试", "body": "正文"}
    ok2, errors2 = check_format_compliance(bad_draft)
    print(f"不合规草稿：{ok2}, 错误：{errors2}")
    assert ok2 is False
    assert len(errors2) == 4

    # 3. 分层决策
    print("\n--- 分层决策 ---")
    skip_draft = {"skipped": True, "_meta": {"mode": "skip"}}
    ok3, layer3 = check_layer_decision(skip_draft, "skip")
    print(f"Skip检查：{ok3}, 实际层级：{layer3}")
    assert ok3 is True

    tool_draft = {"skipped": False, "_meta": {"mode": "tool"}}
    ok4, layer4 = check_layer_decision(tool_draft, "tool")
    print(f"Tool检查：{ok4}, 实际层级：{layer4}")
    assert ok4 is True

    wrong_draft = {"skipped": False, "_meta": {"mode": "simple"}}
    ok5, layer5 = check_layer_decision(wrong_draft, "tool")
    print(f"错误层级检查：{ok5}, 实际层级：{layer5}")
    assert ok5 is False

    # 4. 状态匹配
    print("\n--- 状态匹配 ---")
    ok6, detail6 = check_state_changes(1, 2, 1, 2)
    print(f"状态匹配：{ok6}, 详情：{detail6}")
    assert ok6 is True

    ok7, detail7 = check_state_changes(0, 0, 1, 0)
    print(f"状态不匹配：{ok7}, 详情：{detail7}")
    assert ok7 is False

    # 5. 置信度范围
    print("\n--- 置信度范围 ---")
    ok8, msg8 = check_confidence_range(85)
    print(f"正常置信度：{ok8}, {msg8}")
    assert ok8 is True

    ok9, msg9 = check_confidence_range(170)
    print(f"越界置信度：{ok9}, {msg9}")
    assert ok9 is False

    # 6. 摘要覆盖率
    print("\n--- 摘要覆盖率 ---")
    coverage, matched = check_summary_coverage(
        "邀请参加周五下午3点的产品评审会",
        ["产品评审会", "周五", "下午3点"],
    )
    print(f"覆盖率：{coverage}, 命中：{matched}")
    assert coverage == 1.0

    print("\n✅ Benchmark Metrics 自测通过")