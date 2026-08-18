"""后端一键启动脚本（无需手动设置 PYTHONPATH）。

用法：
    cd smart_email_agent
    python run.py

解决的问题：
    直接运行 `uvicorn backend.main:app` 会报
    `ModuleNotFoundError: No module named 'backend'`，
    因为 smart_email_agent 根目录不在 sys.path 上。
    本脚本把根目录加入 sys.path 并写入 PYTHONPATH 环境变量，
    让 uvicorn 及其 --reload 子进程都能正确导入 backend / external 包。
"""

import os
import sys
from pathlib import Path

# smart_email_agent 根目录 = 本文件所在目录
_ROOT = str(Path(__file__).resolve().parent)

# 1) 当前进程加入 sys.path
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

# 2) 写入 PYTHONPATH，让 uvicorn --reload 子进程继承
_existing = os.environ.get("PYTHONPATH", "")
if _ROOT not in _existing.split(os.pathsep):
    os.environ["PYTHONPATH"] = _ROOT + (os.pathsep + _existing if _existing else "")


def main():
    import uvicorn
    from backend.config import settings

    print("=" * 60)
    print("Smart Email Agent 后端启动")
    print(f"  工作目录 : {os.getcwd()}")
    print(f"  根目录   : {_ROOT}")
    print(f"  主机:端口 : {settings.HOST}:{settings.PORT}")
    print(f"  reload  : {settings.DEBUG}")
    print(f"  PYTHONPATH: {os.environ.get('PYTHONPATH')}")
    print("=" * 60)

    uvicorn.run(
        "backend.main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.DEBUG,
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    main()
