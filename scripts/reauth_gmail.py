"""重新授权 Gmail OAuth，获取新的 token.json。"""
import sys
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import os
from dotenv import load_dotenv

load_dotenv()

# 设置代理（与 .env 一致）
os.environ.setdefault("HTTP_PROXY", "http://127.0.0.1:10808")
os.environ.setdefault("HTTPS_PROXY", "http://127.0.0.1:10808")

from external.gmail_client import GmailClient

print("=" * 60)
print("Gmail OAuth 重新授权")
print("=" * 60)
print()
print("即将打开浏览器，请完成 Google 账户授权。")
print("授权完成后会自动保存 token.json。")
print()

client = GmailClient(
    credentials_path=os.getenv("GMAIL_CREDENTIALS_PATH", "credentials.json"),
    token_path=os.getenv("GMAIL_TOKEN_PATH", "external/token.json"),
    # 不显式传 scopes，让 GmailClient 按 .env 的 GMAIL_SCOPES 解析
    # （当前为 gmail.modify，不含永久删除权限）
)

print("✅ 授权成功！正在读取邮件验证...")

# 读取最近 1 封邮件验证
emails = client.read_emails(limit=1)
print(f"✅ 验证成功，读取到 {len(emails)} 封邮件")
if emails:
    e = emails[0]
    print(f"   最新邮件: {e.get('subject', '(无主题)')}")
    print(f"   发件人: {e.get('from', '(未知)')}")

print()
print("✅ token.json 已重新生成，可正常使用。")
print(f"   位置: {os.getenv('GMAIL_TOKEN_PATH', 'external/token.json')}")
