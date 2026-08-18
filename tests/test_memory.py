import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import os
import json
import shutil
import tempfile
import unittest

from agents.memory.working_memory import WorkingMemory
from agents.memory.episodic_memory import EpisodicMemory
from agents.memory.memory_manager import MemoryManager
from agents.memory.memory_tool import MemoryTool


class MemoryTests(unittest.TestCase):
    """记忆系统测试类：WorkingMemory、EpisodicMemory、MemoryManager、MemoryTool"""

    def setUp(self):
        """每个测试前创建临时目录，避免污染真实数据"""
        self.tmpdir = tempfile.mkdtemp(prefix="memory_test_")
        self.epi_path = os.path.join(self.tmpdir, "episodic_memory.json")

    def tearDown(self):
        """每个测试后清理临时目录"""
        if os.path.exists(self.tmpdir):
            shutil.rmtree(self.tmpdir, ignore_errors=True)

    # ------------------------------------------------------------------
    # WorkingMemory 测试
    # ------------------------------------------------------------------
    def test_working_memory_basic(self):
        """WorkingMemory 基础功能：set_current/add_to_history/get_context/clear/序列化"""
        wm = WorkingMemory(context_window=3)

        # 1. set_current 设置当前邮件
        email = {
            "id": "e1",
            "subject": "项目周报提醒",
            "sender": "boss@company.com",
            "date": "2026-08-10",
            "body": "请在周五前提交周报",
            "snippet": "请在周五前提交周报",
        }
        wm.set_current(email)
        self.assertIsNotNone(wm.current_email, "设置当前邮件后 current_email 不应为 None")
        self.assertEqual(wm.current_email["subject"], "项目周报提醒", "当前邮件主题不匹配")

        # 2. add_to_history 添加处理历史（超过 context_window=3）
        for i in range(5):
            wm.add_to_history({
                "email_id": f"h{i}",
                "category": "work" if i % 2 == 0 else "personal",
                "priority": "high" if i == 0 else "medium",
            })
        self.assertEqual(len(wm.processing_history), 5, "处理历史总数应为 5 条")

        # 3. get_context 获取上下文（窗口截断）
        ctx = wm.get_context()
        self.assertIn("current_email", ctx, "上下文应包含 current_email 字段")
        self.assertIn("recent_history", ctx, "上下文应包含 recent_history 字段")
        self.assertIn("history_count", ctx, "上下文应包含 history_count 字段")
        self.assertEqual(ctx["history_count"], 5, "history_count 应为 5")
        self.assertEqual(len(ctx["recent_history"]), 3, "recent_history 应被窗口截断为 3 条")

        # 4. 序列化 to_dict / from_dict 往返
        data = wm.to_dict()
        self.assertIsInstance(data, dict, "to_dict 应返回字典")
        self.assertIn("context_window", data, "序列化结果应包含 context_window")

        wm2 = WorkingMemory.from_dict(data)
        self.assertEqual(wm2.context_window, wm.context_window, "反序列化后 context_window 不一致")
        self.assertEqual(len(wm2.processing_history), 5, "反序列化后历史条数不一致")
        self.assertEqual(wm2.current_email["subject"], "项目周报提醒", "反序列化后当前邮件主题不一致")

        # 5. clear 清空
        wm.clear()
        self.assertIsNone(wm.current_email, "清空后 current_email 应为 None")
        self.assertEqual(len(wm.processing_history), 0, "清空后 processing_history 应为空")

    # ------------------------------------------------------------------
    # EpisodicMemory 测试
    # ------------------------------------------------------------------
    def test_episodic_memory_basic(self):
        """EpisodicMemory 基础功能：store/retrieve/search/get_recent/get_stats/save-load/clear"""
        mem = EpisodicMemory(store_path=self.epi_path, autoload=False)

        # 1. store 存储记录（两种结构：嵌套和扁平）
        mem.store("e1", {
            "subject": "项目周报提醒",
            "sender": "boss@company.com",
            "date": "2026-08-10",
        }, {
            "classification": {"category": "work", "priority": "high"},
            "summary": {"text": "提醒周五前提交周报"},
            "actions": {"items": ["周五前提交周报", "参加周一例会"]},
        })
        # 扁平结构兼容
        mem.store("e2", {
            "subject": "周末爬山约伴",
            "sender": "friend@gmail.com",
            "date": "2026-08-09",
        }, {
            "category": "personal",
            "priority": "low",
            "summary": "约周末爬香山",
            "actions": [],
        })
        self.assertEqual(mem.count(), 2, "存储 2 条记录后 count 应为 2")

        # 2. retrieve 检索
        all_records = mem.retrieve(limit=10)
        self.assertEqual(len(all_records), 2, "retrieve(limit=10) 应返回 2 条")
        # 按 email_id 检索
        e1_records = mem.retrieve(email_id="e1")
        self.assertEqual(len(e1_records), 1, "按 email_id=e1 检索应返回 1 条")
        self.assertEqual(e1_records[0]["category"], "work", "e1 类别应为 work")

        # 3. search_by_keyword 关键词搜索
        hits = mem.search_by_keyword("周报")
        self.assertTrue(len(hits) >= 1, "关键词 '周报' 应至少命中 1 条")
        hits_none = mem.search_by_keyword("不存在的关键词xyz")
        self.assertEqual(len(hits_none), 0, "不存在的关键词应返回空列表")
        hits_empty = mem.search_by_keyword("")
        self.assertEqual(len(hits_empty), 0, "空关键词应返回空列表")

        # 4. search_by_sender 按发件人搜索
        hits_sender = mem.search_by_sender("company.com")
        self.assertTrue(len(hits_sender) >= 1, "发件人含 company.com 应至少命中 1 条")
        self.assertEqual(hits_sender[0]["sender"], "boss@company.com", "发件人不匹配")

        # 5. get_recent 最近 N 天（刚写入的记录肯定在 7 天内）
        recent = mem.get_recent(days=7)
        self.assertEqual(len(recent), 2, "最近 7 天的记录应为 2 条")

        # 6. get_stats 统计
        stats = mem.get_stats()
        self.assertEqual(stats["total"], 2, "统计 total 应为 2")
        self.assertEqual(stats["by_category"].get("work", 0), 1, "work 类别应为 1 条")
        self.assertEqual(stats["unique_senders"], 2, "不同发件人数应为 2")
        self.assertIn("by_priority", stats, "统计应包含 by_priority 字段")

        # 7. save / load 持久化往返
        mem.save()
        self.assertTrue(os.path.exists(self.epi_path), "保存后文件应存在")
        mem2 = EpisodicMemory(store_path=self.epi_path, autoload=True)
        self.assertEqual(mem2.count(), 2, "重新加载后记录数应为 2")
        self.assertEqual(mem2.retrieve(email_id="e1")[0]["category"], "work",
                         "加载后 e1 类别应保持为 work")

        # 8. clear 清空
        mem.clear()
        self.assertEqual(mem.count(), 0, "清空后内存记录数应为 0")
        self.assertFalse(os.path.exists(self.epi_path), "清空后存储文件应被删除")

    # ------------------------------------------------------------------
    # MemoryManager 工作流测试
    # ------------------------------------------------------------------
    def test_memory_manager_workflow(self):
        """MemoryManager 完整工作流：start_session->build_context->record_result->get_relevant_memories->end_session（不依赖LLM）"""
        manager = MemoryManager(llm_client=None)
        # 替换 episodic_memory 的存储路径到临时目录
        manager.episodic_memory.store_path = self.epi_path
        # 清空默认加载的数据
        manager.episodic_memory.clear()

        # 1. 预置几条历史记忆（用于后续检索）
        manager.episodic_memory.store("h1", {
            "subject": "项目周报提醒",
            "sender": "boss@company.com",
            "date": "2026-08-03",
        }, {
            "classification": {"category": "work", "priority": "high"},
            "summary": {"text": "提醒周五前提交周报"},
            "actions": {"items": ["周五前提交周报"]},
        })
        manager.episodic_memory.store("h2", {
            "subject": "周末爬山约伴",
            "sender": "friend@gmail.com",
            "date": "2026-08-05",
        }, {
            "classification": {"category": "personal", "priority": "low"},
            "summary": {"text": "约周末爬香山"},
            "actions": [],
        })

        # 2. start_session 开始会话
        email = {
            "id": "e-new",
            "subject": "项目A周报提交提醒",
            "sender": "boss@company.com",
            "date": "2026-08-10",
            "body": "请在本周五前提交项目A的周报。",
            "snippet": "请在本周五前提交项目A的周报",
        }
        manager.start_session(email)
        self.assertIsNotNone(manager.working_memory.current_email, "开始会话后当前邮件不应为 None")
        self.assertEqual(manager.working_memory.current_email["id"], "e-new",
                         "当前邮件 id 不匹配")

        # 3. build_context 构建上下文（应检索到周报相关历史）
        context = manager.build_context(email)
        self.assertIsInstance(context, str, "build_context 应返回字符串")
        self.assertIn("当前邮件信息", context, "上下文应包含当前邮件信息标记")
        self.assertIn("相关历史处理经验", context, "上下文应包含相关历史处理经验标记")
        self.assertIn("周报", context, "上下文应包含 '周报' 关键词（历史记忆命中）")

        # 4. get_relevant_memories 检索相关记忆
        memories = manager.get_relevant_memories("周报 boss", top_k=3)
        self.assertIsInstance(memories, list, "get_relevant_memories 应返回列表")
        self.assertTrue(len(memories) >= 1, "检索 '周报 boss' 应至少命中 1 条记忆")
        # 空查询返回空
        empty_memories = manager.get_relevant_memories("", top_k=3)
        self.assertEqual(len(empty_memories), 0, "空查询应返回空列表")

        # 5. record_result 记录处理结果
        result = {
            "email_id": "e-new",
            "subject": "项目A周报提交提醒",
            "sender": "boss@company.com",
            "date": "2026-08-10",
            "classification": {"category": "work", "priority": "high"},
            "summary": {"text": "提醒周五前提交项目A周报"},
            "actions": {"items": ["周五前提交周报"]},
        }
        manager.record_result(result)
        self.assertEqual(manager.working_memory.get_context()["history_count"], 1,
                         "记录结果后工作记忆历史数应为 1")
        # 情节记忆应增加一条（2条历史 + 1条新记录 = 3条）
        stats = manager.episodic_memory.get_stats()
        self.assertEqual(stats["total"], 3, "记录结果后情节记忆总条数应为 3")

        # 6. get_summary 获取记忆系统摘要
        summary = manager.get_summary()
        self.assertIn("working_memory", summary, "摘要应包含 working_memory 字段")
        self.assertIn("episodic_stats", summary, "摘要应包含 episodic_stats 字段")
        self.assertEqual(summary["episodic_stats"]["total"], 3, "摘要中统计 total 应为 3")

        # 7. end_session 结束会话
        manager.end_session()
        self.assertIsNone(manager.working_memory.current_email, "结束会话后 current_email 应为 None")
        self.assertEqual(len(manager.working_memory.processing_history), 0,
                         "结束会话后 processing_history 应为空")
        # 情节记忆不应被清空
        self.assertEqual(manager.episodic_memory.count(), 3,
                         "结束会话后情节记忆仍应保留 3 条")

    # ------------------------------------------------------------------
    # MemoryTool 测试
    # ------------------------------------------------------------------
    def test_memory_tool(self):
        """MemoryTool 测试：execute 查询命中/未命中、schema 正确、空查询"""
        manager = MemoryManager(llm_client=None)
        manager.episodic_memory.store_path = self.epi_path
        manager.episodic_memory.clear()

        # 预置历史记忆
        manager.episodic_memory.store("h1", {
            "subject": "项目周报提醒",
            "sender": "boss@company.com",
            "date": "2026-08-03",
        }, {
            "classification": {"category": "work", "priority": "high"},
            "summary": {"text": "提醒周五前提交周报"},
            "actions": {"items": ["周五前提交周报"]},
        })
        manager.episodic_memory.store("h2", {
            "subject": "周末爬山约伴",
            "sender": "friend@gmail.com",
            "date": "2026-08-05",
        }, {
            "classification": {"category": "personal", "priority": "low"},
            "summary": {"text": "约周末爬香山"},
            "actions": [],
        })

        tool = MemoryTool(manager)

        # 1. 工具元信息
        self.assertEqual(tool.name, "memory_search", "工具名应为 memory_search")
        self.assertIsInstance(tool.description, str, "工具描述应为字符串")
        self.assertTrue(len(tool.description) > 0, "工具描述不应为空")

        # 2. get_schema schema 正确性
        schema = tool.get_schema()
        self.assertIsInstance(schema, dict, "schema 应为字典")
        self.assertEqual(schema["name"], "memory_search", "schema 中 name 应匹配")
        self.assertIn("description", schema, "schema 应包含 description 字段")
        self.assertIn("parameters", schema, "schema 应包含 parameters 字段")
        params = schema["parameters"]
        self.assertEqual(params.get("type"), "object", "parameters type 应为 object")
        self.assertIn("query", params.get("properties", {}), "parameters 应包含 query 属性")
        self.assertIn("query", params.get("required", []), "query 应为必填参数")
        # schema 应可被 JSON 序列化
        try:
            json.dumps(schema, ensure_ascii=False)
        except (TypeError, ValueError) as e:
            self.fail(f"schema 无法被 JSON 序列化：{e}")

        # 3. execute 命中查询
        result_hit = tool.execute("周报")
        self.assertIsInstance(result_hit, str, "execute 应返回字符串")
        self.assertIn("相关历史记忆", result_hit, "命中结果应包含 '相关历史记忆' 提示")
        self.assertIn("周报", result_hit, "命中结果应包含 '周报' 关键词")
        self.assertIn("boss@company.com", result_hit, "命中结果应包含发件人信息")

        # 4. execute 未命中查询
        result_miss = tool.execute("不存在的关键词xyz123")
        self.assertIsInstance(result_miss, str, "未命中 execute 也应返回字符串")
        self.assertIn("未检索到", result_miss, "未命中结果应包含 '未检索到' 提示")

        # 5. execute 空查询
        result_empty = tool.execute("")
        self.assertIsInstance(result_empty, str, "空查询 execute 也应返回字符串")
        self.assertIn("查询为空", result_empty, "空查询结果应包含 '查询为空' 提示")


if __name__ == "__main__":
    unittest.main(verbosity=2)
