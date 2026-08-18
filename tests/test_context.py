import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import unittest

from agents.context.context_config import ContextConfig
from agents.context.context_packet import ContextPacket
from agents.context.context_builder import ContextBuilder


class ContextTests(unittest.TestCase):
    """上下文系统测试类：ContextConfig、ContextPacket、ContextBuilder"""

    # 构造假邮件数据（所有测试共用）
    @staticmethod
    def _make_email_dict(long_body=False):
        body = (
            "各位同事好，\n"
            "请在本周内完成项目A的阶段性总结，并发送给组长。\n"
            "另外记得参加周一下午的项目评审会议。\n"
            "附件中是相关文档参考。"
        )
        if long_body:
            # 构造超长正文：重复很多次，远超 token_budget=100
            body = (body + "\n") * 200
        return {
            "id": "1",
            "subject": "项目周报",
            "sender": "boss@company.com",
            "date": "2026-08-10",
            "body": body,
            "snippet": "请在本周内完成项目A的阶段性总结",
        }

    # ------------------------------------------------------------------
    # ContextConfig 默认值 + 序列化往返测试
    # ------------------------------------------------------------------
    def test_config_defaults(self):
        """ContextConfig 默认值正确，to_dict/from_dict 往返"""
        # 1. 默认值校验
        cfg = ContextConfig()
        self.assertEqual(cfg.max_history_items, 5, "默认 max_history_items 应为 5")
        self.assertEqual(cfg.max_memory_items, 3, "默认 max_memory_items 应为 3")
        self.assertFalse(cfg.include_email_body, "默认 include_email_body 应为 False")
        self.assertTrue(cfg.include_summary, "默认 include_summary 应为 True")
        self.assertTrue(cfg.include_actions, "默认 include_actions 应为 True")
        self.assertEqual(cfg.token_budget, 2000, "默认 token_budget 应为 2000")
        self.assertIsInstance(cfg.system_prompt_template, str,
                              "system_prompt_template 应为字符串")

        # 2. to_dict 返回字典
        d = cfg.to_dict()
        self.assertIsInstance(d, dict, "to_dict 应返回字典")
        self.assertEqual(d.get("max_history_items"), 5,
                         "to_dict 中 max_history_items 应为 5")
        self.assertEqual(d.get("include_email_body"), False,
                         "to_dict 中 include_email_body 应为 False")
        self.assertIn("token_budget", d, "to_dict 应包含 token_budget 字段")

        # 3. from_dict 完整往返
        cfg2 = ContextConfig(
            max_history_items=12,
            max_memory_items=7,
            include_email_body=True,
            include_summary=False,
            include_actions=False,
            token_budget=5000,
            system_prompt_template="自定义模板：{subject}",
        )
        d2 = cfg2.to_dict()
        cfg3 = ContextConfig.from_dict(d2)
        self.assertEqual(cfg3.max_history_items, cfg2.max_history_items,
                         "from_dict 往返后 max_history_items 不一致")
        self.assertEqual(cfg3.max_memory_items, cfg2.max_memory_items,
                         "from_dict 往返后 max_memory_items 不一致")
        self.assertEqual(cfg3.include_email_body, cfg2.include_email_body,
                         "from_dict 往返后 include_email_body 不一致")
        self.assertEqual(cfg3.include_summary, cfg2.include_summary,
                         "from_dict 往返后 include_summary 不一致")
        self.assertEqual(cfg3.include_actions, cfg2.include_actions,
                         "from_dict 往返后 include_actions 不一致")
        self.assertEqual(cfg3.token_budget, cfg2.token_budget,
                         "from_dict 往返后 token_budget 不一致")
        self.assertEqual(cfg3.system_prompt_template, cfg2.system_prompt_template,
                         "from_dict 往返后 system_prompt_template 不一致")

        # 4. from_dict 容错：部分字段缺失使用默认值
        cfg4 = ContextConfig.from_dict({"token_budget": 999})
        self.assertEqual(cfg4.token_budget, 999,
                         "部分字段反序列化应保留传入的 token_budget")
        self.assertEqual(cfg4.max_history_items, 5,
                         "缺失字段 max_history_items 应使用默认值 5")
        self.assertFalse(cfg4.include_email_body,
                         "缺失字段 include_email_body 应使用默认值 False")

        # 5. from_dict 容错：None 或空字典
        cfg5 = ContextConfig.from_dict(None)
        self.assertEqual(cfg5.max_history_items, 5, "None 反序列化应使用默认值")
        cfg6 = ContextConfig.from_dict({})
        self.assertEqual(cfg6.token_budget, 2000, "空字典反序列化应使用默认值")

    # ------------------------------------------------------------------
    # ContextPacket 测试
    # ------------------------------------------------------------------
    def test_packet_build(self):
        """ContextPacket.to_prompt() 输出含三部分标记，estimate_tokens() 近似合理"""
        packet = ContextPacket(
            email={
                "id": "e1",
                "subject": "项目周报",
                "sender": "boss@company.com",
                "date": "2026-08-10",
            },
            history=[
                {"email_id": "h1", "category": "work", "summary": {"text": "上周周报"}},
            ],
            memories=[
                {"subject": "项目A周报", "category": "work", "sender": "boss@company.com"},
            ],
            system_prompt="你是一个邮件助手，请处理邮件。",
            user_prompt="请分类、摘要、提取行动项。",
            metadata={"trace_id": "t001"},
        )

        # 1. to_prompt 输出包含三部分标记
        prompt = packet.to_prompt()
        self.assertIsInstance(prompt, str, "to_prompt 应返回字符串")
        self.assertIn("[SYSTEM]", prompt, "to_prompt 应包含 [SYSTEM] 标记")
        self.assertIn("[USER]", prompt, "to_prompt 应包含 [USER] 标记")
        self.assertIn("[CONTEXT]", prompt, "to_prompt 应包含 [CONTEXT] 标记")
        # 内容应被包含
        self.assertIn("你是一个邮件助手", prompt, "SYSTEM 内容应出现在 prompt 中")
        self.assertIn("请分类、摘要、提取行动项", prompt, "USER 内容应出现在 prompt 中")
        self.assertIn("项目周报", prompt, "邮件主题应出现在 CONTEXT 中")

        # 2. estimate_tokens 返回合理的正整数
        tokens = packet.estimate_tokens()
        self.assertIsInstance(tokens, int, "estimate_tokens 应返回整数")
        self.assertGreater(tokens, 0, "estimate_tokens 估算值应 > 0")
        # 简单合理性：token 数不应超过字符数（按 1 token = 3 char 估算，token <= char_count）
        char_count = len(prompt)
        self.assertLessEqual(tokens, char_count,
                             f"估算 token ({tokens}) 不应超过字符总数 ({char_count})")

        # 3. 空包也能正常工作
        empty_packet = ContextPacket()
        empty_prompt = empty_packet.to_prompt()
        self.assertIsInstance(empty_prompt, str, "空包 to_prompt 也应返回字符串")
        # estimate_tokens 至少 >= 1（代码中保证 max(1, ...)）
        empty_tokens = empty_packet.estimate_tokens()
        self.assertGreaterEqual(empty_tokens, 1, "空包 estimate_tokens 至少为 1")

        # 4. 只含 system/user，不含 context 附件时
        minimal_packet = ContextPacket(
            system_prompt="S",
            user_prompt="U",
        )
        minimal_prompt = minimal_packet.to_prompt()
        self.assertIn("[SYSTEM]", minimal_prompt, "最小包也应含 [SYSTEM]")
        self.assertIn("[USER]", minimal_prompt, "最小包也应含 [USER]")
        # 没有 email/history/memories，不应出现 [CONTEXT]
        self.assertNotIn("[CONTEXT]", minimal_prompt,
                         "没有 context 附件时不应出现 [CONTEXT] 标记")

    # ------------------------------------------------------------------
    # ContextBuilder 默认配置构建测试
    # ------------------------------------------------------------------
    def test_builder_default(self):
        """ContextBuilder(默认config).build(简单email_dict) 返回 ContextPacket"""
        builder = ContextBuilder()  # 使用默认 ContextConfig
        email = self._make_email_dict()
        history = [
            {"email_id": "h1", "subject": "上周周报", "category": "work",
             "summary": {"text": "上周项目进展顺利"},
             "actions": {"items": ["提交周报", "参加会议"]}},
            {"email_id": "h2", "subject": "通知", "category": "notification"},
        ]

        packet = builder.build(email, history=history)

        # 1. 返回类型正确
        self.assertIsInstance(packet, ContextPacket,
                              "build 返回值应为 ContextPacket 实例")

        # 2. 默认 include_email_body=False → body 被裁剪
        self.assertNotIn("body", packet.email,
                         "默认配置下 email 中不应包含 body 字段")
        self.assertIn("subject", packet.email, "email 中应保留 subject")
        self.assertEqual(packet.email["subject"], "项目周报", "邮件主题应匹配")
        self.assertEqual(packet.email["sender"], "boss@company.com", "发件人应匹配")

        # 3. history 条数（默认 max_history_items=5 ≥ 2，全部保留）
        self.assertEqual(len(packet.history), 2, "默认配置下 2 条历史应全部保留")

        # 4. system_prompt 非空（使用默认模板）
        self.assertTrue(len(packet.system_prompt) > 0,
                        "默认配置下 system_prompt 不应为空")
        self.assertIn("项目周报", packet.system_prompt,
                      "system_prompt 应包含邮件主题占位符替换结果")

        # 5. user_prompt 非空，且包含结构标记
        self.assertTrue(len(packet.user_prompt) > 0, "user_prompt 不应为空")
        self.assertIn("===== 当前邮件 =====", packet.user_prompt,
                      "user_prompt 应包含当前邮件标题标记")
        self.assertIn("项目周报", packet.user_prompt, "user_prompt 应包含邮件主题")
        self.assertIn("boss@company.com", packet.user_prompt, "user_prompt 应包含发件人")
        # 默认 include_summary=True 和 include_actions=True，历史记录中应出现摘要和行动项
        self.assertIn("摘要=", packet.user_prompt,
                      "默认 include_summary=True，user_prompt 中应包含 '摘要='")
        self.assertIn("行动项=", packet.user_prompt,
                      "默认 include_actions=True，user_prompt 中应包含 '行动项='")

        # 6. metadata 字段齐全
        self.assertIn("config", packet.metadata, "metadata 应包含 config")
        self.assertIn("history_count", packet.metadata, "metadata 应包含 history_count")
        self.assertIn("memory_count", packet.metadata, "metadata 应包含 memory_count")
        self.assertEqual(packet.metadata["history_count"], 2,
                         "metadata 中 history_count 应为 2")

    # ------------------------------------------------------------------
    # ContextBuilder 超长 body 截断测试
    # ------------------------------------------------------------------
    def test_builder_with_truncation(self):
        """超长 body 的 email，token_budget=100 时应截断"""
        # 用很小的 token_budget 保证触发截断
        cfg = ContextConfig(
            include_email_body=True,
            token_budget=100,
        )
        builder = ContextBuilder(cfg)
        email = self._make_email_dict(long_body=True)  # 超长正文

        packet = builder.build(email)

        # 1. include_email_body=True → body 字段保留
        self.assertIn("body", packet.email,
                      "include_email_body=True 时 email 中应包含 body 字段")

        # 2. user_prompt 长度应大致不超过 budget*3 + 省略号
        budget_chars = cfg.token_budget * 3  # 截断逻辑中 max_chars = budget * 3
        # 允许一定误差（省略号、额外字段等），放宽到 budget*3 + 100
        self.assertLessEqual(
            len(packet.user_prompt),
            budget_chars + 100,
            f"token_budget={cfg.token_budget} 时 user_prompt 过长："
            f"{len(packet.user_prompt)} > {budget_chars + 100}"
        )

        # 3. 截断后会追加 "(已截断)" 标记
        self.assertIn("(已截断)", packet.user_prompt,
                      "发生截断时 user_prompt 末尾应包含 '(已截断)' 提示")

        # 4. 不截断场景验证：大 budget 不应出现截断标记
        cfg_big = ContextConfig(include_email_body=True, token_budget=100000)
        builder_big = ContextBuilder(cfg_big)
        packet_big = builder_big.build(email)
        self.assertNotIn("(已截断)", packet_big.user_prompt,
                         "budget 足够大时不应出现截断标记")

    # ------------------------------------------------------------------
    # ContextBuilder include_flags 切换测试
    # ------------------------------------------------------------------
    def test_builder_include_flags(self):
        """分别切换 include_email_body/include_summary/include_actions，验证对应字段出现/不出现"""
        email = self._make_email_dict()
        history = [
            {
                "email_id": "h1",
                "subject": "上周周报",
                "category": "work",
                "summary": {"text": "上周项目进展顺利，完成里程碑1"},
                "actions": {"items": ["提交周报", "参加周一会议", "review文档"]},
            }
        ]

        # --- 1. include_email_body=True vs False ---
        cfg_body_true = ContextConfig(include_email_body=True)
        cfg_body_false = ContextConfig(include_email_body=False)

        pkt_body_true = ContextBuilder(cfg_body_true).build(email, history=history)
        pkt_body_false = ContextBuilder(cfg_body_false).build(email, history=history)

        # 裁剪后 email 字段中 body 的有无
        self.assertIn("body", pkt_body_true.email,
                      "include_email_body=True 时 email 中应存在 body")
        self.assertNotIn("body", pkt_body_false.email,
                         "include_email_body=False 时 email 中不应存在 body")
        # user_prompt 中"正文："行的有无
        self.assertIn("正文：", pkt_body_true.user_prompt,
                      "include_email_body=True 时 user_prompt 中应出现 '正文：'")
        # include_email_body=False 时虽然 snippet 会出现，但"正文："字样不应出现
        self.assertNotIn("正文：", pkt_body_false.user_prompt,
                         "include_email_body=False 时 user_prompt 中不应出现 '正文：'")

        # --- 2. include_summary=True vs False ---
        cfg_sum_true = ContextConfig(include_summary=True, include_actions=False)
        cfg_sum_false = ContextConfig(include_summary=False, include_actions=False)

        pkt_sum_true = ContextBuilder(cfg_sum_true).build(email, history=history)
        pkt_sum_false = ContextBuilder(cfg_sum_false).build(email, history=history)

        # 历史记录中 "摘要=" 的有无
        self.assertIn("摘要=", pkt_sum_true.user_prompt,
                      "include_summary=True 时应出现 '摘要='")
        self.assertNotIn("摘要=", pkt_sum_false.user_prompt,
                         "include_summary=False 时不应出现 '摘要='")
        # 具体摘要内容
        self.assertIn("上周项目进展顺利", pkt_sum_true.user_prompt,
                      "include_summary=True 时具体摘要文本应出现")

        # --- 3. include_actions=True vs False ---
        cfg_act_true = ContextConfig(include_summary=False, include_actions=True)
        cfg_act_false = ContextConfig(include_summary=False, include_actions=False)

        pkt_act_true = ContextBuilder(cfg_act_true).build(email, history=history)
        pkt_act_false = ContextBuilder(cfg_act_false).build(email, history=history)

        # 历史记录中 "行动项=" 的有无
        self.assertIn("行动项=", pkt_act_true.user_prompt,
                      "include_actions=True 时应出现 '行动项='")
        self.assertNotIn("行动项=", pkt_act_false.user_prompt,
                         "include_actions=False 时不应出现 '行动项='")
        # 具体行动项内容（至少包含其中一个）
        self.assertTrue(
            "提交周报" in pkt_act_true.user_prompt or "参加周一会议" in pkt_act_true.user_prompt,
            "include_actions=True 时具体行动项文本应出现"
        )

        # --- 4. 同时关闭 summary 和 actions，历史记录不应出现两者 ---
        cfg_both_false = ContextConfig(include_summary=False, include_actions=False)
        pkt_both = ContextBuilder(cfg_both_false).build(email, history=history)
        self.assertNotIn("摘要=", pkt_both.user_prompt,
                         "同时关闭时不应出现 '摘要='")
        self.assertNotIn("行动项=", pkt_both.user_prompt,
                         "同时关闭时不应出现 '行动项='")


if __name__ == "__main__":
    unittest.main(verbosity=2)
