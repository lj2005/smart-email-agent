"""
Gmail 初始化配置脚本

功能：
1. 检查并提示 credentials.json 是否存在
2. 检查 .env 中的 GMAIL_CREDENTIALS_PATH / GMAIL_TOKEN_PATH / GMAIL_SCOPES 配置
3. 提示用户是否需要调整 OAuth 权限范围
4. 调用 GmailClient 启动浏览器OAuth授权（读取第一封邮件触发）
5. 读取 3 封邮件验证是否成功
6. 打印成功总结（token 路径、权限范围、邮件数量）
7. 出错时给出解决建议（代理配置、OAuth测试用户）

运行方式：
    python scripts/setup_gmail.py
"""

import sys
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import os
import json
from dotenv import load_dotenv


def print_banner():
    """打印欢迎横幅"""
    print("=" * 70)
    print("  Gmail API 初始化配置向导")
    print("=" * 70)
    print()


def check_credentials_file(env_credentials_path: str) -> bool:
    """检查 credentials.json 是否存在

    Args:
        env_credentials_path: .env 中配置的路径

    Returns:
        bool: 是否存在
    """
    credentials_path = Path(env_credentials_path)
    if not credentials_path.is_absolute():
        credentials_path = Path(_ROOT) / credentials_path

    if credentials_path.exists():
        print(f"✅ 找到 credentials.json：{credentials_path}")
        try:
            with open(credentials_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if "installed" in data or "web" in data:
                print(f"   文件格式正确（OAuth 客户端类型："
                      f"{'installed' if 'installed' in data else 'web'}）")
            else:
                print("⚠  文件格式可能不正确，请确认是从 Google Cloud Console 下载的")
        except Exception as e:
            print(f"⚠  credentials.json 读取失败：{e}")
            return False
        return True
    else:
        print(f"❌ 未找到 credentials.json：{credentials_path}")
        print()
        print("【解决建议】")
        print("  1. 访问 Google Cloud Console：https://console.cloud.google.com/")
        print("  2. 创建项目 → 启用 Gmail API")
        print("  3. 创建 OAuth 2.0 客户端 ID（选择「桌面应用」）")
        print("  4. 下载 JSON 密钥，重命名为 credentials.json")
        print(f"  5. 放到以下路径之一：")
        print(f"     - 项目根目录：{Path(_ROOT) / 'credentials.json'}")
        print(f"     - 或在 .env 中修改 GMAIL_CREDENTIALS_PATH 为自定义路径")
        return False


def check_env_config() -> dict:
    """检查 .env 中的 Gmail 相关配置

    Returns:
        dict: 当前配置字典
    """
    print("\n--- 检查 .env 配置 ---")
    load_dotenv(Path(_ROOT) / ".env")

    config = {
        "GMAIL_CREDENTIALS_PATH": os.getenv("GMAIL_CREDENTIALS_PATH", "credentials.json"),
        "GMAIL_TOKEN_PATH": os.getenv("GMAIL_TOKEN_PATH", "external/token.json"),
        "GMAIL_SCOPES": os.getenv("GMAIL_SCOPES", "https://mail.google.com/"),
        "HTTP_PROXY": os.getenv("HTTP_PROXY", ""),
        "HTTPS_PROXY": os.getenv("HTTPS_PROXY", ""),
    }

    for key, value in config.items():
        if key in ("HTTP_PROXY", "HTTPS_PROXY") and not value:
            print(f"  ⚠  {key}: (未配置)")
        else:
            display_value = value
            if key in ("HTTP_PROXY", "HTTPS_PROXY"):
                display_value = value
            print(f"  ✅ {key}: {display_value}")

    return config


def ask_scopes_adjustment(current_scopes: str) -> str:
    """询问用户是否需要调整 OAuth 权限范围

    Args:
        current_scopes: 当前权限范围字符串

    Returns:
        str: 最终的权限范围（逗号分隔）
    """
    print("\n--- OAuth 权限范围 ---")
    print("当前权限范围：")
    for s in [s.strip() for s in current_scopes.split(",") if s.strip()]:
        print(f"  - {s}")

    PRESET_SCOPES = {
        "1": ("完整权限（读取/发送/修改/删除/草稿，推荐）",
              "https://mail.google.com/"),
        "2": ("只读权限（仅读取邮件，最安全）",
              "https://www.googleapis.com/auth/gmail.readonly"),
        "3": ("读+发送+修改（不含永久删除）",
              "https://www.googleapis.com/auth/gmail.readonly,"
              "https://www.googleapis.com/auth/gmail.send,"
              "https://www.googleapis.com/auth/gmail.modify"),
    }

    print("\n预设权限选项：")
    for k, (desc, _) in PRESET_SCOPES.items():
        print(f"  [{k}] {desc}")
    print("  [回车] 保持当前配置不变")

    choice = input("\n请选择权限范围（输入编号，回车保持不变）：").strip()

    if choice in PRESET_SCOPES:
        desc, scopes = PRESET_SCOPES[choice]
        print(f"✅ 已选择：{desc}")
        return scopes
    elif choice == "" or not choice:
        print("✅ 保持当前权限范围")
        return current_scopes
    else:
        print("⚠  无效选择，保持当前配置")
        return current_scopes


def check_proxy_config(http_proxy: str, https_proxy: str) -> None:
    """检查代理配置并给出建议"""
    if not http_proxy and not https_proxy:
        print("\n⚠  代理未配置！国内访问 Gmail API 通常需要代理")
        print("【代理配置建议】")
        print("  Clash/V2Ray 等代理工具启动后，在 .env 中设置：")
        print("    HTTP_PROXY=http://127.0.0.1:7890")
        print("    HTTPS_PROXY=http://127.0.0.1:7890")
        print("  常见端口：Clash=7890, V2RayN=10808, SSR=1080")
        confirm = input("是否继续（不使用代理）？(y/N): ").strip().lower()
        if confirm != "y":
            print("已终止。请配置代理后重新运行。")
            sys.exit(1)


def run_oauth_auth(config: dict, final_scopes: str):
    """执行 OAuth 授权流程

    Args:
        config: 配置字典
        final_scopes: 最终权限范围

    Returns:
        GmailClient: 已认证的客户端实例
    """
    print("\n--- 启动 OAuth 2.0 浏览器授权 ---")
    print("即将打开浏览器，在 Google 授权页面：")
    print("  1. 选择要授权的 Google 账号")
    print("  2. 点击「允许」授予权限")
    print("  3. 授权成功后浏览器会自动关闭/提示成功")
    print()

    # OAuth 测试用户提示
    print("⚠  如果你的 OAuth 应用是「测试模式」：")
    print("   请先在 Google Cloud Console → OAuth 同意屏幕 → 测试用户")
    print("   添加你要授权的 Google 账号邮箱，否则会提示「Google 未验证此应用」")
    print()

    input("按 Enter 继续（将打开浏览器）...")
    print()

    from external.gmail_client import GmailClient, GmailClientError

    scopes_list = [s.strip() for s in final_scopes.split(",") if s.strip()]
    credentials_path = config["GMAIL_CREDENTIALS_PATH"]
    token_path = config["GMAIL_TOKEN_PATH"]

    token_path_full = Path(token_path)
    if not token_path_full.is_absolute():
        token_path_full = Path(_ROOT) / token_path_full

    try:
        client = GmailClient(
            credentials_path=credentials_path,
            token_path=str(token_path_full),
            scopes=scopes_list,
            auto_auth=True,
        )
        print("✅ OAuth 授权成功！")
        return client
    except GmailClientError as e:
        print(f"\n❌ OAuth 授权失败：{e}")
        print("\n【解决建议】")
        print("  1. 检查网络代理是否正确配置并已启动")
        print("  2. 检查 credentials.json 是否是最新的（重新下载试试）")
        print("  3. 如果提示「Google 未验证此应用」：")
        print("     - 在 OAuth 同意屏幕添加测试用户")
        print("     - 或在「高级」→「继续前往 xxx（不安全）」继续授权")
        print("  4. 尝试删除旧的 token.json 后重新授权：")
        print(f"     删除：{token_path_full}")
        print("  5. 检查浏览器是否能正常访问 accounts.google.com")
        sys.exit(1)


def verify_read_emails(client, count: int = 3) -> list:
    """读取邮件验证授权是否成功

    Args:
        client: GmailClient 实例
        count: 读取邮件数量

    Returns:
        list: 读取到的邮件列表
    """
    print(f"\n--- 验证：读取最近 {count} 封邮件 ---")
    try:
        emails = client.read_emails(limit=count, include_body=False)
        if emails:
            print(f"✅ 成功读取 {len(emails)} 封邮件：")
            for i, mail in enumerate(emails, 1):
                subject = mail.get("subject", "(无主题)") or "(无主题)"
                sender = mail.get("from", "(未知发件人)") or "(未知发件人)"
                date = mail.get("date", "")
                is_unread = "🔴 " if mail.get("is_unread") else "   "
                if len(subject) > 50:
                    subject = subject[:47] + "..."
                print(f"  {is_unread}[{i}] {subject}")
                print(f"       ← {sender}  {date}")
        else:
            print("⚠  没有读取到任何邮件（邮箱可能为空）")
        return emails
    except Exception as e:
        print(f"❌ 读取邮件失败：{e}")
        print("\n【解决建议】")
        print("  1. 检查网络代理是否正常")
        print("  2. 确认授权账号是否有邮件")
        print("  3. 检查 GMAIL_SCOPES 是否包含读权限")
        sys.exit(1)


def print_summary(config: dict, final_scopes: str, emails: list) -> None:
    """打印成功总结"""
    print("\n" + "=" * 70)
    print("  🎉 Gmail 初始化配置完成！")
    print("=" * 70)

    token_path = Path(config["GMAIL_TOKEN_PATH"])
    if not token_path.is_absolute():
        token_path = Path(_ROOT) / token_path

    print(f"\n📁 Token 保存路径：{token_path}")
    print(f"   文件存在：{'✅ 是' if token_path.exists() else '❌ 否'}")

    print(f"\n🔑 权限范围（{len([s for s in final_scopes.split(',') if s.strip()])} 项）：")
    for s in [s.strip() for s in final_scopes.split(",") if s.strip()]:
        print(f"   - {s}")

    print(f"\n📧 成功读取邮件数量：{len(emails)} 封")

    if config.get("HTTP_PROXY") or config.get("HTTPS_PROXY"):
        print(f"\n🌐 代理：已配置")
        print(f"   HTTP_PROXY  = {config.get('HTTP_PROXY', '')}")
        print(f"   HTTPS_PROXY = {config.get('HTTPS_PROXY', '')}")
    else:
        print(f"\n🌐 代理：未配置（直连）")

    print("\n💡 下一步：")
    print("   1. 运行 python scripts/setup_mcp.py 配置 MCP 工具")
    print("   2. 运行 python scripts/run_evaluation.py 评估 Agent 效果")
    print("=" * 70)


def main():
    print_banner()

    # 步骤 1-2：检查配置
    config = check_env_config()

    # 步骤 1：检查 credentials.json
    if not check_credentials_file(config["GMAIL_CREDENTIALS_PATH"]):
        sys.exit(1)

    # 步骤 3：询问权限范围调整
    final_scopes = ask_scopes_adjustment(config["GMAIL_SCOPES"])

    # 代理检查
    check_proxy_config(config.get("HTTP_PROXY", ""), config.get("HTTPS_PROXY", ""))

    # 步骤 4：OAuth 授权
    client = run_oauth_auth(config, final_scopes)

    # 步骤 5：读取 3 封邮件验证
    try:
        emails = verify_read_emails(client, count=3)
    finally:
        client.close()

    # 步骤 6：打印总结
    print_summary(config, final_scopes, emails)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n用户中断，已退出。")
        sys.exit(0)
