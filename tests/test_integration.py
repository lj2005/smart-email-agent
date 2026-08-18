import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import os
import shutil
import tempfile
import unittest


class IntegrationTests(unittest.TestCase):
    """集成测试类：跨模块工作流验证，不依赖真实 API"""

    def setUp(self):
        """每个测试前创建临时目录，避免污染真实数据"""
        self.tmpdir = tempfile.mkdtemp(prefix="integration_test_")

    def tearDown(self):
        """每个测试后清理临时目录"""
        if os.path.exists(self.tmpdir):
            shutil.rmtree(self.tmpdir, ignore_errors=True)

    # ------------------------------------------------------------------
    # Context → Memory 流程测试
    # ------------------------------------------------------------------
    def test_context_to_memory_flow(self):
        """构造邮件 -> ContextBuilder 构建上下文 -> 模拟 Agent 处理 -> MemoryManager 记录（不依赖LLM）"""
        # 导入测试所需模块
        from agents.context.context_builder import ContextBuilder, ContextConfig
        from agents.memory.memory_manager import MemoryManager

        # 1. 初始化管理器（临时路径）
        memory_manager = MemoryManager(llm_client=None)
        epi_path = os.path.join(self.tmpdir, "episodic.json")
        memory_manager.episodic_memory.store_path = epi_path
        memory_manager.episodic_memory.clear()

        # 2. 构造邮件
        email = {
            "id": "e-001",
            "subject": "项目里程碑评审会议邀请",
            "sender": "pm@company.com",
            "date": "2026-08-12",
            "body": (
                "各位好，\n"
                "请于本周五下午 2 点在 3 号会议室参加项目里程碑评审。\n"
                "请提前准备好阶段总结报告，并在周四前发送给我。\n"
                "会议文档链接：https://docs.example.com/project/milestone-review\n"
            ),
            "snippet": "请参加周五下午的项目里程碑评审会议",
        }

        # 3. 预置一条相关历史（用于 ContextBuilder 检索记忆）
        memory_manager.episodic_memory.store("hist-001", {
            "subject": "项目阶段评审会议（上月）",
            "sender": "pm@company.com",
            "date": "2026-07-15",
        }, {
            "classification": {"category": "work", "priority": "high"},
            "summary": {"text": "上月项目阶段评审，产出里程碑2文档"},
            "actions": {"items": ["准备评审PPT", "发送会议纪要"]},
        })

        # 4. ContextBuilder 构建上下文（绑定 MemoryManager 以检索记忆）
        builder = ContextBuilder(
            config=ContextConfig(
                include_email_body=True,
                max_memory_items=3,
            ),
            memory_manager=memory_manager,
        )
        packet = builder.build(email)

        # 校验：构建结果是 ContextPacket
        self.assertEqual(packet.email["subject"], "项目里程碑评审会议邀请",
                         "构建的 ContextPacket 邮件主题不匹配")
        # 应有记忆命中（因为主题类似、发件人相同）
        self.assertGreaterEqual(len(packet.memories), 1,
                                "ContextBuilder 应从 MemoryManager 检索到相关记忆")
        # user_prompt 中应出现相关记忆的标记
        self.assertIn("===== 相关记忆 =====", packet.user_prompt,
                      "user_prompt 中应包含相关记忆段落")

        # 5. 开始会话
        memory_manager.start_session(email)
        self.assertIsNotNone(memory_manager.working_memory.current_email,
                             "start_session 后当前邮件不应为 None")

        # 6. 模拟 Agent 处理产出结果（不调用 LLM，人工构造）
        processing_result = {
            "email_id": email["id"],
            "subject": email["subject"],
            "sender": email["sender"],
            "date": email["date"],
            "classification": {"category": "work", "priority": "high"},
            "summary": {"text": "项目里程碑评审会议邀请，周五下午2点，3号会议室，需准备报告"},
            "actions": {"items": [
                "周四前发送阶段总结报告",
                "参加周五下午2点的评审会议",
                "准备项目评审PPT",
            ]},
        }

        # 7. MemoryManager 记录结果
        memory_manager.record_result(processing_result)

        # 校验：工作记忆历史增加一条
        self.assertEqual(
            memory_manager.working_memory.get_context()["history_count"],
            1,
            "record_result 后工作记忆历史数应为 1",
        )
        # 情节记忆应包含 2 条（预置 1 + 新增 1）
        stats = memory_manager.episodic_memory.get_stats()
        self.assertEqual(stats["total"], 2,
                         "情节记忆总数应为 2（预置+新增）")
        self.assertEqual(stats["by_category"].get("work", 0), 2,
                         "work 类别应为 2 条")

        # 8. 再次查询记忆：应能找到刚才记录的结果
        retrieved = memory_manager.get_relevant_memories("里程碑评审 pm")
        found_new = any(r.get("email_id") == "e-001" for r in retrieved)
        self.assertTrue(found_new,
                        "查询 '里程碑评审 pm' 应能命中刚才记录的 e-001")

        # 9. 结束会话
        memory_manager.end_session()
        self.assertIsNone(memory_manager.working_memory.current_email,
                          "end_session 后当前邮件应为 None")
        self.assertEqual(len(memory_manager.working_memory.processing_history), 0,
                         "end_session 后处理历史应为空")
        # 情节记忆仍然保留
        self.assertEqual(memory_manager.episodic_memory.count(), 2,
                         "end_session 后情节记忆仍应保留 2 条")

    # ------------------------------------------------------------------
    # ToolFactory 默认工具测试
    # ------------------------------------------------------------------
    def test_tool_factory_with_tools(self):
        """ToolFactory 默认注册的工具能创建（Calendar/Gmail/EmailParser 认证缺失时容错跳过），get_available_tools 返回列表"""
        # 尝试导入 ToolFactory（依赖 calendar_tool / gmail_tool 模块的 import）
        try:
            from tools.registry.tool_factory import ToolFactory
        except ImportError as e:
            self.skipTest(f"ToolFactory 导入失败（依赖缺失），跳过测试：{e}")
            return

        # 1. 初始化工厂（启用默认注册，应不报错）
        try:
            factory = ToolFactory(auto_register_defaults=True)
        except Exception as e:
            # 即使默认工具导入有问题，factory 本身初始化也应容错
            self.fail(f"ToolFactory 初始化失败：{e}")
            return

        # 2. get_available_tools 返回列表
        tools = factory.get_available_tools()
        self.assertIsInstance(tools, list, "get_available_tools 应返回列表")
        # 至少 3 个默认工具：calendar / gmail / email_parser
        self.assertGreaterEqual(len(tools), 1,
                                "默认注册后工具数应 >= 1（至少 email_parser 不应依赖外部认证）")

        # 3. is_registered 校验
        # calendar 和 gmail 可能因依赖存在与否而注册，但 email_parser 应该在
        self.assertTrue(factory.is_registered("email_parser"),
                        "email_parser 工具应已注册（不依赖 OAuth）")

        # 4. 创建 email_parser（llm_client=None 应能成功实例化）
        try:
            parser_inst = factory.create("email_parser", llm_client=None)
        except Exception as e:
            self.fail(f"创建 email_parser 失败（应不依赖 OAuth）：{e}")
            parser_inst = None

        self.assertIsNotNone(parser_inst, "email_parser 实例不应为 None")
        # 校验实例具有 parse_email 方法
        self.assertTrue(
            hasattr(parser_inst, "parse_email") and callable(getattr(parser_inst, "parse_email", None)),
            "EmailParser 实例应具有 parse_email 方法"
        )

        # 5. 创建 calendar / gmail：依赖缺失时应报错但不崩溃
        if factory.is_registered("gmail"):
            try:
                # 不传入 gmail_client，应抛 ToolCreateError（或其他异常），但不会中断测试
                factory.create("gmail")
                # 如果走到这里说明 gmail_client 配置存在（不影响测试）
            except Exception:
                # 缺少 gmail_client 参数导致创建失败是预期行为
                pass
        if factory.is_registered("calendar"):
            try:
                factory.create("calendar")
            except Exception:
                pass

        # 6. 创建未注册工具 → 抛 ToolNotFoundError
        from tools.registry.tool_factory import ToolNotFoundError
        with self.assertRaises(ToolNotFoundError,
                               msg="创建未注册工具应抛 ToolNotFoundError"):
            factory.create("not_exist_tool_xyz")

        # 7. 自定义注册和注销
        class _CustomTool:
            def __init__(self, x=0):
                self.x = x

        factory.register("custom_test", _CustomTool, deps_note="测试用")
        self.assertTrue(factory.is_registered("custom_test"))
        inst = factory.create("custom_test", x=123)
        self.assertEqual(inst.x, 123, "自定义工具创建参数不匹配")
        # 注销
        ok = factory.unregister("custom_test")
        self.assertTrue(ok, "注销自定义工具应返回 True")
        self.assertFalse(factory.is_registered("custom_test"))

    # ------------------------------------------------------------------
    # EmailParser 纯正则工作流测试
    # ------------------------------------------------------------------
    def test_email_parser_workflow(self):
        """EmailParser 不依赖LLM，纯正则：extract_links / extract_dates / extract_action_items"""
        try:
            from tools.email_parser import EmailParser
        except ImportError as e:
            self.skipTest(f"EmailParser 导入失败：{e}")
            return

        parser = EmailParser(llm_client=None)  # 明确不使用 LLM

        sample_text = (
            "各位同事好，\n"
            "明天下午3点在A会议室召开项目周会，请准时参加。\n"
            "会议链接：https://meet.example.com/abc-defg-hij ，"
            "文档地址：https://docs.example.com/d/12345/edit 。\n\n"
            "请提前准备本周工作总结，记得在周四晚上前发送给组长。\n"
            "需要确认下个里程碑的时间节点。\n"
            "别忘了更新 Jira 看板的状态。\n"
            "todo: 整理会议议题清单\n\n"
            "联系人：alice@example.com\n"
            "固定安排时间：2026-08-15 15:00\n"
            "另外，下周一上午 9:30 有一个产品评审会。"
        )

        # --- 1. extract_links ---
        links = parser.extract_links(sample_text)
        self.assertIsInstance(links, list, "extract_links 应返回列表")
        # 至少 2 个链接（meet + docs）
        self.assertGreaterEqual(len(links), 2,
                                f"应至少提取 2 个链接，实际 {len(links)} 个：{links}")
        # 链接内容检查
        self.assertTrue(
            any("meet.example.com" in l for l in links),
            "应包含会议链接 meet.example.com"
        )
        self.assertTrue(
            any("docs.example.com" in l for l in links),
            "应包含文档链接 docs.example.com"
        )
        # 空文本返回空
        self.assertEqual(parser.extract_links(""), [], "空文本 extract_links 应返回空列表")

        # --- 2. extract_dates ---
        dates = parser.extract_dates(sample_text)
        self.assertIsInstance(dates, list, "extract_dates 应返回列表")
        # 每个元素都是 {text, type} 字典
        for d in dates:
            self.assertIsInstance(d, dict, f"date 元素应为字典，实际 {type(d)}")
            self.assertIn("text", d, "date 元素应包含 text 字段")
            self.assertIn("type", d, "date 元素应包含 type 字段")
            self.assertIsInstance(d["text"], str, "date.text 应为字符串")
            self.assertTrue(len(d["text"]) > 0, "date.text 不应为空")
        # 应至少命中若干：明天下午3点 / 周四 / 2026-08-15 15:00 / 下周一上午 9:30
        self.assertGreaterEqual(len(dates), 2,
                                f"应至少提取 2 个日期时间，实际 {len(dates)} 个：{dates}")
        # 至少包含完整 ISO 日期时间
        has_iso = any("2026" in d["text"] for d in dates)
        self.assertTrue(has_iso, "应包含 2026 开头的 ISO 日期时间")
        # 空文本返回空
        self.assertEqual(parser.extract_dates(""), [], "空文本 extract_dates 应返回空列表")

        # --- 3. extract_action_items ---
        actions = parser.extract_action_items(sample_text)
        self.assertIsInstance(actions, list, "extract_action_items 应返回列表")
        # 每个元素是非空字符串
        for a in actions:
            self.assertIsInstance(a, str, f"action 元素应为字符串，实际 {type(a)}")
            self.assertTrue(len(a) > 2, f"action 文本应 > 2 字符，实际 {a!r}")
        # 应至少命中若干待办
        self.assertGreaterEqual(len(actions), 1,
                                f"应至少提取 1 个待办事项，实际 {len(actions)} 个：{actions}")
        # 关键触发词命中验证（任意一个出现即可）
        actions_text = " ".join(actions)
        self.assertTrue(
            ("请" in actions_text) or ("需要" in actions_text) or ("记得" in actions_text)
            or ("todo" in actions_text.lower()) or ("别忘了" in actions_text),
            f"待办事项中应包含触发词相关内容，实际：{actions}"
        )
        # 空文本返回空
        self.assertEqual(parser.extract_action_items(""), [],
                         "空文本 extract_action_items 应返回空列表")

        # --- 4. 综合 parse_email ---
        email_dict = {
            "subject": "项目周会通知",
            "body": sample_text,
            "from": "pm@company.com",
        }
        result = parser.parse_email(email_dict)
        self.assertIsInstance(result, dict, "parse_email 应返回字典")
        self.assertIn("subject", result)
        self.assertIn("from", result)
        self.assertIn("meeting_info", result)
        self.assertIn("links", result)
        self.assertIn("dates", result)
        self.assertIn("action_items", result)
        self.assertEqual(result["subject"], "项目周会通知")
        self.assertEqual(result["from"], "pm@company.com")
        # meeting_info 在正则回退下，若包含"会议/开会"则 is_meeting 应为 True
        self.assertIsInstance(result["meeting_info"]["is_meeting"], bool)
        self.assertTrue(result["meeting_info"]["is_meeting"],
                        "包含'会议'文本时 is_meeting 应为 True")

    # ------------------------------------------------------------------
    # SessionManager 工作流测试
    # ------------------------------------------------------------------
    def test_session_manager_workflow(self):
        """SessionManager create/get/update/list/end 正常工作"""
        try:
            from core.session.session_manager import SessionManager
        except ImportError as e:
            self.skipTest(f"SessionManager 导入失败：{e}")
            return

        sm = SessionManager()

        # 1. list_sessions 初始为空
        self.assertEqual(sm.list_sessions(), [],
                         "初始 list_sessions 应为空列表")

        # 2. create_session 创建会话
        sid1 = sm.create_session(user_id="user-001")
        sid2 = sm.create_session(user_id="user-002")
        self.assertIsInstance(sid1, str, "session_id 应为字符串（UUID hex）")
        self.assertTrue(len(sid1) > 0, "session_id 不应为空")
        self.assertNotEqual(sid1, sid2, "两个会话 ID 应不同")
        self.assertEqual(len(sm.sessions), 2, "创建 2 个会话后 sessions 字典长度应为 2")

        # 3. get_session 获取会话
        s1 = sm.get_session(sid1)
        self.assertIsNotNone(s1, "获取已存在的会话应返回非 None")
        self.assertEqual(s1["user_id"], "user-001", "会话 user_id 应为 user-001")
        self.assertEqual(s1["session_id"], sid1, "会话 session_id 应匹配")
        self.assertIn("created_at", s1, "会话应包含 created_at 字段")
        self.assertIn("last_active", s1, "会话应包含 last_active 字段")
        self.assertIn("data", s1, "会话应包含 data 字段")
        self.assertIsInstance(s1["data"], dict, "data 应为字典")
        self.assertEqual(s1["data"], {}, "新会话 data 应为空字典")
        # created_at <= last_active
        self.assertLessEqual(s1["created_at"], s1["last_active"],
                             "created_at 应 <= last_active")
        # 获取不存在的会话 → None
        self.assertIsNone(sm.get_session("non_existent_sid_xyz"),
                          "获取不存在的会话应返回 None")

        # 4. get_session 返回深拷贝验证：外部修改不应影响内部
        s1_outer = sm.get_session(sid1)
        s1_outer["data"]["tampered"] = True
        s1_again = sm.get_session(sid1)
        self.assertNotIn("tampered", s1_again["data"],
                         "get_session 返回的是副本，外部修改不应影响内部 data")

        # 5. update_session 更新会话
        sm.update_session(sid1, {
            "current_email_id": "email-123",
            "processing_step": "classification",
            "preferences": {"language": "zh"},
        })
        s1_after = sm.get_session(sid1)
        self.assertEqual(s1_after["data"]["current_email_id"], "email-123",
                         "update_session 后 current_email_id 应匹配")
        self.assertEqual(s1_after["data"]["processing_step"], "classification",
                         "update_session 后 processing_step 应匹配")
        self.assertEqual(s1_after["data"]["preferences"]["language"], "zh",
                         "update_session 后嵌套字段应匹配")
        # last_active 应被更新
        self.assertGreaterEqual(s1_after["last_active"], s1["last_active"],
                                "update_session 后 last_active 不应减少")

        # 再追加更多字段（合并，不是覆盖）
        sm.update_session(sid1, {"extra": "k"})
        s1_merge = sm.get_session(sid1)
        self.assertIn("current_email_id", s1_merge["data"],
                      "update_session 应为合并而非覆盖，旧字段仍应存在")
        self.assertIn("extra", s1_merge["data"],
                      "update_session 新字段应被写入")

        # 更新不存在的会话应静默不报错
        try:
            sm.update_session("non_existent_sid", {"k": "v"})
        except Exception as e:
            self.fail(f"更新不存在的会话不应抛异常：{e}")
        # 更新 data 非字典也应静默
        try:
            sm.update_session(sid1, "not_a_dict")  # type: ignore[arg-type]
        except Exception as e:
            self.fail(f"update_session data 非字典时不应抛异常：{e}")

        # 6. list_sessions 列出会话（按 last_active 倒序）
        all_sessions = sm.list_sessions()
        self.assertEqual(len(all_sessions), 2, "list_sessions 应列出 2 个会话")
        # 每个元素是副本，含 session_id/user_id
        for s in all_sessions:
            self.assertIn("session_id", s)
            self.assertIn("user_id", s)
        # sid1 被多次 update，last_active 更新，应排在前面
        self.assertEqual(all_sessions[0]["session_id"], sid1,
                         "sid1 最后活跃，应排在 list_sessions 第一个")
        self.assertEqual(all_sessions[1]["session_id"], sid2,
                         "sid2 应排在第二个")

        # 7. end_session 销毁会话
        sm.end_session(sid1)
        self.assertIsNone(sm.get_session(sid1), "end_session 后 sid1 应不存在")
        self.assertEqual(len(sm.sessions), 1, "销毁 sid1 后 sessions 长度应为 1")
        # 销毁不存在的会话应静默
        try:
            sm.end_session("non_existent_sid")
        except Exception as e:
            self.fail(f"销毁不存在的会话不应抛异常：{e}")

        # 8. 再创建 + 销毁，确保空状态正确
        sm.end_session(sid2)
        self.assertEqual(len(sm.list_sessions()), 0, "全部销毁后 list_sessions 应为空")

    # ------------------------------------------------------------------
    # VectorStore 基础功能测试（需要 numpy）
    # ------------------------------------------------------------------
    def test_vector_store_basic(self):
        """VectorStore add/get_by_email_id/search/remove/save-load（临时路径，numpy 需已安装）"""
        # 先检查 numpy 是否可用
        try:
            import numpy as np  # noqa: F401
        except ImportError:
            self.skipTest("numpy 未安装，跳过 VectorStore 测试")
            return

        try:
            from external.vector_store import VectorStore
        except ImportError as e:
            self.skipTest(f"VectorStore 导入失败：{e}")
            return

        vs_path = os.path.join(self.tmpdir, "vector_store.json")
        DIM = 8  # 测试用低维

        # 1. 初始化（autoload=True，文件不存在时应静默）
        try:
            store = VectorStore(store_path=vs_path, dim=DIM, autoload=True)
        except Exception as e:
            self.fail(f"VectorStore 初始化失败：{e}")
            return

        self.assertEqual(store.count(), 0, "初始 count 应为 0")

        # 2. add 添加邮件向量
        email1 = {
            "subject": "项目周报",
            "sender": "boss@company.com",
            "date": "2026-08-10",
            "snippet": "请提交周报",
            "body": "请在周五前提交项目周报，附详细进度说明",
        }
        vec1 = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]  # 与 vec3 接近

        email2 = {
            "subject": "周末约饭",
            "sender": "friend@example.com",
            "date": "2026-08-11",
            "snippet": "周末吃饭",
            "body": "这周末一起吃个饭吧",
        }
        vec2 = [0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]

        email3 = {
            "subject": "项目进度更新",
            "sender": "boss@company.com",
            "date": "2026-08-12",
            "snippet": "进度更新",
            "body": "以下是本周的项目进度更新情况",
        }
        vec3 = [0.9, 0.1, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]  # 与 vec1 接近

        store.add("e1", email1, vec1)
        store.add("e2", email2, vec2)
        store.add("e3", email3, vec3)
        self.assertEqual(store.count(), 3, "添加 3 条后 count 应为 3")

        # add 去重：e1 已存在 → 更新（count 不增加）
        email1_updated = dict(email1)
        email1_updated["subject"] = "项目周报（更新版）"
        vec1_b = [1.0, 0.001, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        store.add("e1", email1_updated, vec1_b)
        self.assertEqual(store.count(), 3, "去重 add 后 count 仍应为 3")
        # get_by_email_id 验证更新结果
        meta_e1 = store.get_by_email_id("e1")
        self.assertIsNotNone(meta_e1, "get_by_email_id('e1') 不应为 None")
        self.assertEqual(meta_e1["subject"], "项目周报（更新版）",
                         "更新后 subject 应为更新后的值")

        # 3. get_by_email_id
        meta_e2 = store.get_by_email_id("e2")
        self.assertIsNotNone(meta_e2)
        self.assertEqual(meta_e2["sender"], "friend@example.com")
        self.assertEqual(meta_e2["id"], "e2")
        # 不存在的 ID → None
        self.assertIsNone(store.get_by_email_id("e_not_exist"),
                          "get_by_email_id 不存在的 ID 应返回 None")

        # 4. search 余弦相似度搜索
        # 用 vec1 查询，最相似的应为 e1 和 e3（因为 vec3 接近 vec1）
        results = store.search(vec1, top_k=2)
        self.assertIsInstance(results, list, "search 应返回列表")
        self.assertEqual(len(results), 2, "top_k=2 时应返回 2 条结果")
        # 每条结果包含 score 和 metadata
        for r in results:
            self.assertIn("score", r, "search 结果元素应包含 score")
            self.assertIn("metadata", r, "search 结果元素应包含 metadata")
            self.assertIsInstance(r["score"], float, "score 应为 float")
        # 分数降序
        scores = [r["score"] for r in results]
        self.assertEqual(scores, sorted(scores, reverse=True),
                         "search 结果分数应降序")
        # 最相似的应该是 e1（与查询向量完全相同或更接近）
        best_match_id = results[0]["metadata"]["id"]
        self.assertEqual(best_match_id, "e1",
                         f"用 vec1 查询时，最佳匹配应为 e1，实际为 {best_match_id}")

        # search 空向量 / 空存储 → 空列表
        empty_store = VectorStore(
            store_path=os.path.join(self.tmpdir, "empty_vs.json"),
            dim=DIM, autoload=False,
        )
        self.assertEqual(empty_store.search(vec1, top_k=5), [],
                         "空存储 search 应返回空列表")

        # 5. save + load 持久化往返
        store.save()
        self.assertTrue(os.path.exists(vs_path), "保存后文件应存在")

        store2 = VectorStore(store_path=vs_path, dim=DIM, autoload=True)
        self.assertEqual(store2.count(), 3,
                         "重新加载后 count 应为 3（与保存前一致）")
        meta_e1_after = store2.get_by_email_id("e1")
        self.assertEqual(meta_e1_after["subject"], "项目周报（更新版）",
                         "加载后 e1 的 subject 应与保存前一致")

        # search 结果在加载后应仍有意义
        results2 = store2.search(vec1, top_k=3)
        self.assertEqual(len(results2), 3, "加载后 search top_k=3 应返回全部 3 条")

        # 6. remove 删除
        ok_rm = store.remove("e2")
        self.assertTrue(ok_rm, "remove('e2') 应返回 True")
        self.assertEqual(store.count(), 2, "remove e2 后 count 应为 2")
        self.assertIsNone(store.get_by_email_id("e2"), "remove e2 后 get 应返回 None")
        # 再次删除 e2 → False
        ok_rm2 = store.remove("e2")
        self.assertFalse(ok_rm2, "重复 remove 应返回 False")
        # 删除不存在的 → False
        self.assertFalse(store.remove("e_none"))

        # 7. clear 清空（内存 + 文件）
        store.clear()
        self.assertEqual(store.count(), 0, "clear 后 count 应为 0")
        # 文件应被删除
        self.assertFalse(os.path.exists(vs_path),
                         "clear 后存储文件应被删除")


if __name__ == "__main__":
    unittest.main(verbosity=2)
