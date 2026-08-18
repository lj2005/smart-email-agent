"""
SessionManager —— 会话管理器

设计目标：
    管理用户会话的生命周期：创建、查询、更新、销毁、列举。
    会话数据存储在内存中（dict），用于跨多步交互保持用户上下文
    （如多轮邮件处理中保留中间状态、用户偏好等）。

    与 WorkingMemory 的区别：
    WorkingMemory  专注于单次邮件处理的工作记忆（current_email + history），
    SessionManager 专注于跨多轮交互的用户会话（user_id + 自定义 data）。

会话数据结构：
    {
        "session_id":  str,        唯一 ID（uuid4）
        "user_id":     str,        用户标识
        "created_at":  float,     创建时间戳
        "last_active": float,     最近活跃时间戳
        "data":        dict,      自定义会话数据（业务自行约定结构）
    }

典型用法：
    sm = SessionManager()
    sid = sm.create_session(user_id="u001")
    sm.update_session(sid, {"current_email_id": "e1"})
    session = sm.get_session(sid)
    sm.end_session(sid)
"""

import copy
import logging
import time
import uuid
from typing import Any, Dict, List, Optional


# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logger = logging.getLogger("session_manager")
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
# SessionManager —— 会话管理器
# ----------------------------------------------------------------------------
class SessionManager:
    """
    会话管理器。

    管理用户会话的创建、恢复、销毁。会话数据存储在内存中（dict），
    进程重启后丢失；如需持久化可后续扩展为 Redis / DB 后端。

    属性：
        sessions: 当前活跃会话字典 {session_id: session_data}
    """

    def __init__(self):
        """初始化会话管理器。"""
        self.sessions: Dict[str, Dict[str, Any]] = {}
        logger.info("SessionManager 初始化（内存态）")

    # ------------------------------------------------------------------
    # 创建会话
    # ------------------------------------------------------------------
    def create_session(self, user_id: str = "default") -> str:
        """
        创建新会话。

        Args:
            user_id: 用户标识（默认 "default"）

        Returns:
            新创建的 session_id（uuid4 十六进制字符串）
        """
        session_id = uuid.uuid4().hex
        now = time.time()
        session = {
            "session_id": session_id,
            "user_id": user_id,
            "created_at": now,
            "last_active": now,
            "data": {},
        }
        self.sessions[session_id] = session
        logger.info("创建会话：session_id=%s, user_id=%s", session_id, user_id)
        return session_id

    # ------------------------------------------------------------------
    # 获取会话
    # ------------------------------------------------------------------
    def get_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        """
        获取指定会话。

        Args:
            session_id: 会话 ID

        Returns:
            会话数据字典；不存在返回 None
        """
        session = self.sessions.get(session_id)
        if session is None:
            logger.debug("会话不存在：session_id=%s", session_id)
            return None
        # 返回深拷贝，避免外部修改影响内部状态（data 字段是嵌套 dict）
        return copy.deepcopy(session)

    # ------------------------------------------------------------------
    # 更新会话
    # ------------------------------------------------------------------
    def update_session(self, session_id: str, data: Dict[str, Any]) -> None:
        """
        更新会话数据。

        把 data 中的键值合并到会话的 data 字段（浅合并），
        并刷新 last_active 时间戳。

        Args:
            session_id: 会话 ID
            data:      要合并的数据字典
        """
        if session_id not in self.sessions:
            logger.warning("更新失败：会话不存在 session_id=%s", session_id)
            return
        if not isinstance(data, dict):
            logger.warning("更新失败：data 必须是字典，实际 %s", type(data).__name__)
            return

        session = self.sessions[session_id]
        session["data"].update(data)
        session["last_active"] = time.time()
        logger.debug(
            "更新会话 session_id=%s，data 字段数=%d",
            session_id, len(session["data"]),
        )

    # ------------------------------------------------------------------
    # 销毁会话
    # ------------------------------------------------------------------
    def end_session(self, session_id: str) -> None:
        """
        销毁会话。

        Args:
            session_id: 会话 ID
        """
        if session_id in self.sessions:
            del self.sessions[session_id]
            logger.info("销毁会话：session_id=%s", session_id)
        else:
            logger.debug("销毁会话：不存在 session_id=%s", session_id)

    # ------------------------------------------------------------------
    # 列举会话
    # ------------------------------------------------------------------
    def list_sessions(self) -> List[Dict[str, Any]]:
        """
        列举所有活跃会话。

        Returns:
            会话列表（按 last_active 倒序，最近活跃的在前）。
            每个元素为会话数据的副本。
        """
        sessions = [copy.deepcopy(s) for s in self.sessions.values()]
        sessions.sort(key=lambda s: s.get("last_active", 0), reverse=True)
        return sessions


# ----------------------------------------------------------------------------
# 命令行自测
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("SessionManager 自测")
    print("=" * 60)

    sm = SessionManager()

    # 1. 创建会话
    sid1 = sm.create_session(user_id="u001")
    sid2 = sm.create_session(user_id="u002")
    print(f"\n创建会话：sid1={sid1[:8]}..., sid2={sid2[:8]}...")
    assert sid1 != sid2
    assert len(sm.sessions) == 2

    # 2. 获取会话
    session = sm.get_session(sid1)
    print(f"sid1 会话：{session}")
    assert session is not None
    assert session["user_id"] == "u001"
    assert session["data"] == {}
    assert session["created_at"] <= session["last_active"]

    # 不存在的会话
    assert sm.get_session("non-exist") is None
    print("不存在会话返回 None ✅")

    # 3. 更新会话
    sm.update_session(sid1, {"current_email_id": "e1", "step": "classify"})
    session = sm.get_session(sid1)
    print(f"更新后 sid1 data：{session['data']}")
    assert session["data"]["current_email_id"] == "e1"
    assert session["data"]["step"] == "classify"

    # 4. 返回副本验证（外部修改不应影响内部）
    session["data"]["current_email_id"] = "tampered"
    session_again = sm.get_session(sid1)
    assert session_again["data"]["current_email_id"] == "e1"
    print("get_session 返回副本，外部修改不影响内部 ✅")

    # 5. 列举会话
    sessions = sm.list_sessions()
    print(f"\n活跃会话数：{len(sessions)}")
    assert len(sessions) == 2
    # sid1 最后被 update，last_active 较新，应排在前面
    assert sessions[0]["session_id"] == sid1
    print(f"按 last_active 倒序：第一个 user_id={sessions[0]['user_id']}")

    # 6. 销毁会话
    sm.end_session(sid1)
    assert sm.get_session(sid1) is None
    assert len(sm.sessions) == 1
    print(f"\n销毁 sid1 后剩余会话数：{len(sm.sessions)}")

    # 7. 销毁不存在的会话不报错
    sm.end_session("non-exist")
    print("销毁不存在的会话不报错 ✅")

    # 8. 更新不存在的会话不报错
    sm.update_session("non-exist", {"k": "v"})
    print("更新不存在的会话不报错 ✅")

    print("\n✅ SessionManager 自测通过")
