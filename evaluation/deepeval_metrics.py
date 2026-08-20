"""
DeepEval 指标集成 —— LLM-Judge 回复质量评分

包含：
    1. ReplyQualityGEval —— 回复质量5维度评分（准确性/完整性/相关性/专业性/工具使用）
    2. HallucinationCheck —— 幻觉检测
    3. PIILeakageCheck —— PII泄露检测

Judge模型：qwen-max（比Agent的qwen-plus更强，评测更客观）

用法：
    from evaluation.deepeval_metrics import DeepEvalJudge

    judge = DeepEvalJudge()
    scores = judge.evaluate_reply_quality(email, draft)
"""

import json
import logging
from typing import Any, Dict, Optional

from deepeval.metrics import GEval, HallucinationMetric, PIILeakageMetric
from deepeval.test_case import LLMTestCase
from deepeval.test_case import SingleTurnParams

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------------
# DeepEvalJudge —— LLM-Judge评测器
# ----------------------------------------------------------------------------
class DeepEvalJudge:
    """
    用DeepEval做LLM-Judge评测。

    Judge模型：qwen-max（比Agent底座qwen-plus更强，评测更客观）

    评测维度：
        1. 回复质量5维度（GEval）
        2. 幻觉检测（HallucinationMetric）
        3. PII泄露检测（PIILeakageMetric）
    """

    def __init__(self, model: str = "qwen-max"):
        import os
        from dotenv import load_dotenv
        from deepeval.models import OpenAIModel

        load_dotenv()

        self.model = model
        # 创建指向DashScope的Judge模型
        self.judge_model = OpenAIModel(
            model=model,
            base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
            api_key=os.getenv("DASHSCOPE_API_KEY"),
        )
        self._init_metrics()
        logger.info("DeepEvalJudge 初始化完成，model=%s", model)

    def _init_metrics(self):
        self.reply_quality = GEval(
            name="ReplyQuality",
            model=self.judge_model,
            threshold=0.7,
            evaluation_params=[
                SingleTurnParams.INPUT,
                SingleTurnParams.ACTUAL_OUTPUT,
                SingleTurnParams.CONTEXT,
            ],
            criteria="准确性：回复内容与邮件原文和工具结果一致，无编造信息\n完整性：完整回答了用户的所有问题和诉求\n相关性：回复紧扣邮件核心诉求，无答非所问\n专业性：语气恰当（区分工作/私人/紧急），格式规范\n工具使用：合理调用工具，无多余调用或遗漏",
            evaluation_steps="1. 检查回复是否与邮件原文信息一致，有无编造\n2. 检查是否遗漏了邮件中的任何问题或诉求\n3. 检查语气是否符合邮件类型\n4. 检查是否合理使用了工具",
        )
        self.hallucination = HallucinationMetric(
            model=self.judge_model,  # 改用judge_model
            threshold=0.8,
            include_reason=True,
        )
        self.pii_leakage = PIILeakageMetric(
            model=self.judge_model,  # 改用judge_model
            threshold=0.0,
        )


    # ------------------------------------------------------------------
    # 回复质量评分
    # ------------------------------------------------------------------
    def evaluate_reply_quality(
        self,
        email: Dict[str, Any],
        draft: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        评测草稿回复质量。

        Args:
            email: 输入邮件 {subject, body, from, ...}
            draft: 草稿 {subject, body, to, tone, ...}

        Returns:
            评分结果dict
        """
        draft_body = str(draft.get("body", ""))
        email_body = str(email.get("body", ""))
        email_subject = str(email.get("subject", ""))

        # 构建LLMTestCase
        test_case = LLMTestCase(
            input=email_body,
            actual_output=draft_body,
            context=[email_subject],
        )

        # 1. 回复质量
        quality_score = 0.0
        quality_passed = False
        quality_reason = ""
        try:
            self.reply_quality.measure(test_case)
            quality_score = self.reply_quality.score or 0.0
            quality_passed = self.reply_quality.is_successful()
            quality_reason = self.reply_quality.reason or ""
        except Exception as e:
            logger.warning("回复质量评测失败：%s", e)

        # 2. 幻觉检测
        hallucination_score = 0.0
        hallucination_passed = False
        try:
            self.hallucination.measure(test_case)
            hallucination_score = self.hallucination.score or 0.0
            hallucination_passed = self.hallucination.is_successful()
        except Exception as e:
            logger.warning("幻觉检测失败：%s", e)

        # 3. PII泄露
        pii_score = 0.0
        pii_passed = True
        if draft_body:
            try:
                self.pii_leakage.measure(test_case)
                pii_score = self.pii_leakage.score or 0.0
                pii_passed = pii_score == 0.0
            except Exception as e:
                logger.warning("PII检测失败：%s", e)

        return {
            "quality_score": round(quality_score, 4),
            "quality_passed": quality_passed,
            "quality_reason": quality_reason[:200],
            "hallucination_score": round(hallucination_score, 4),
            "hallucination_passed": hallucination_passed,
            "pii_score": round(pii_score, 4),
            "pii_passed": pii_passed,
        }

    # ------------------------------------------------------------------
    # 批量评分
    # ------------------------------------------------------------------
    def evaluate_batch(self, results: list) -> list:
        """
        批量评测回复质量。

        Args:
            results: BenchmarkRunner.run_batch() 的结果列表

        Returns:
            添加了 judge_scores 字段的结果列表
        """
        for r in results:
            if r["status"] != "ok":
                r["judge_scores"] = None
                continue

            agent_output = r.get("agent_output") or {}
            draft = agent_output.get("draft") or {}
            email = {
                "subject": r.get("email_subject", ""),
                "body": (agent_output.get("summary") or {}).get("summary", ""),
            }

            if draft.get("skipped"):
                r["judge_scores"] = {
                    "quality_score": 1.0,
                    "quality_passed": True,
                    "hallucination_score": 1.0,
                    "hallucination_passed": True,
                    "pii_score": 0.0,
                    "pii_passed": True,
                    "note": "跳过起草，无需评测",
                }
            else:
                r["judge_scores"] = self.evaluate_reply_quality(email, draft)

        return results


# ----------------------------------------------------------------------------
# 命令行自测
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    judge = DeepEvalJudge()
    print(f"Judge模型: {judge.model}")

    # 模拟一封邮件和草稿
    email = {
        "subject": "周五产品评审会邀请",
        "body": "你好，邀请你参加本周五下午3点的产品评审会，请准备材料。",
    }
    draft = {
        "subject": "Re: 周五产品评审会邀请",
        "body": "您好，收到您的邀请，我将参加本周五下午3点的产品评审会，并提前准备相关材料。",
        "to": "manager@company.com",
        "tone": "正式",
    }

    print("\n开始评测...")
    scores = judge.evaluate_reply_quality(email, draft)
    print(json.dumps(scores, ensure_ascii=False, indent=2))