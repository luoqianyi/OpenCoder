# -*- coding: utf-8 -*-
"""验证一键安装并纳管脚本（真实 bat 流程）：下载 bat → cmd 执行 → 检查 opencode.json 与设备注册。

设置 OC_SKIP_INSTALL=1 跳过安装包下载与静默安装，避免测试消耗大量流量。
"""
import json
import os
import subprocess
import sys
import tempfile

import httpx

BASE = "http://127.0.0.1:8000"

c = httpx.Client(base_url=BASE, timeout=30)
# 脚本测试使用独立用户，避免受“一个账号仅一台电脑”限制影响（52227 已被 e2e 占用）
admin = httpx.Client(base_url=BASE, timeout=30)
at = admin.post("/api/auth/login", json={"username": "admin", "password": "Admin@123456"})
assert at.status_code == 200, at.text
admin.headers["authorization"] = f"Bearer {at.json()['token']}"
admin.post("/api/admin/users", json={
    "username": "52301", "password": "abc123",
    "email": "script@iwk.com", "iwk_ticket": "IWKREQ-20261120-0003"})

r = c.post("/api/auth/login", json={"username": "52301", "password": "abc123"})
assert r.status_code == 200, r.text
token = r.json()["token"]
c.headers["authorization"] = f"Bearer {token}"

r = c.get("/api/desktop/setup-script")
assert r.status_code == 200, r.text
bat = r.content.decode("utf-8")

tmp_home = tempfile.mkdtemp(prefix="oc_test_home_")
bat_path = os.path.join(tmp_home, "opencode-setup.bat")
with open(bat_path, "w", encoding="utf-8", newline="") as f:
    f.write(bat)

env = os.environ.copy()
env["USERPROFILE"] = tmp_home
env["LOCALAPPDATA"] = tmp_home
env["COMPUTERNAME"] = "PC-SCRIPT-TEST"
# 自动化测试跳过安装包下载与真实安装，其余流程（注册/写配置/校验）照常执行
env["OC_SKIP_INSTALL"] = "1"
# 测试模式不注册系统计划任务，避免污染本机
env["OC_SKIP_SYNC_TASK"] = "1"
# 测试模式不写入用户 PATH，避免污染本机环境变量
env["OC_SKIP_PATH_SETUP"] = "1"

# 模拟双击运行（stdin 提供回车给 Read-Host）
cmd = f'cmd /c "echo. | "{bat_path}""'
result = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=180,
                        encoding="utf-8", errors="replace", shell=True)
print("=== BAT 输出 ===")
print(result.stdout[-1800:])
if result.returncode != 0:
    print("STDERR:", result.stderr[-800:])
    sys.exit(1)

cfg_path = os.path.join(tmp_home, ".config", "opencode", "opencode.json")
assert os.path.exists(cfg_path), f"opencode.json 未生成: {cfg_path}"
with open(cfg_path, encoding="utf-8-sig") as f:
    cfg = json.load(f)

provider = cfg["provider"]["iwk"]
assert provider["npm"] == "@ai-sdk/openai-compatible"
assert provider["options"]["baseURL"].endswith("/gateway/v1")
assert provider["options"]["apiKey"].startswith("dev-")
assert "test-chat" in provider["models"]
assert cfg["model"] == "iwk/test-chat"

# 配置自动同步：生成 sync.ps1；系统提示词/Skills/MCP 已下发
sync_ps = os.path.join(tmp_home, "OpenCodeSync", "sync.ps1")
assert os.path.exists(sync_ps), f"自动同步脚本未生成: {sync_ps}"
agents = os.path.join(tmp_home, ".config", "opencode", "AGENTS.md")
assert os.path.exists(agents), "AGENTS.md 未生成"
assert "E2E 系统提示词" in open(agents, encoding="utf-8").read()
assert os.path.exists(os.path.join(tmp_home, ".config", "opencode", "skills",
                                   "e2e-skill", "SKILL.md")), "Skill 未下发"
assert cfg.get("mcp", {}).get("servers", {}).get("e2e-mcp"), "MCP 未合并"
print("=== opencode.json 校验通过 ===")
print(json.dumps(cfg, ensure_ascii=False, indent=2)[:600])

# 设备已注册
r = c.get("/api/devices")
devices = r.json()["items"]
hostnames = [d["hostname"] for d in devices]
assert "PC-SCRIPT-TEST" in hostnames, f"设备未注册: {hostnames}"
dev = next(d for d in devices if d["hostname"] == "PC-SCRIPT-TEST")
assert dev["install_modes"] == ["desktop"], f"安装方式错误: {dev}"
print("=== 设备 PC-SCRIPT-TEST 已注册（桌面版） ===")

# 合并逻辑：预置已有配置再跑一遍
existing = {
    "$schema": "https://opencode.ai/config.json",
    "theme": "dark",
    "provider": {"other": {"npm": "@ai-sdk/openai", "options": {"apiKey": "keep-me"}}},
}
with open(cfg_path, "w", encoding="utf-8") as f:
    json.dump(existing, f, ensure_ascii=False)

result2 = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=180,
                         encoding="utf-8", errors="replace", shell=True)
assert result2.returncode == 0, result2.stderr[-500:]
with open(cfg_path, encoding="utf-8-sig") as f:
    cfg2 = json.load(f)
assert cfg2["theme"] == "dark", "原配置丢失！"
assert cfg2["provider"]["other"]["options"]["apiKey"] == "keep-me", "原 provider 丢失！"
assert cfg2["provider"]["iwk"]["options"]["apiKey"].startswith("dev-"), "iwk 未写入！"
print("=== 合并已有配置校验通过（theme/other provider 保留，iwk 更新） ===")
print()
print("ALL SCRIPT TESTS PASSED")
