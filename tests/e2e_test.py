# -*- coding: utf-8 -*-
"""端到端测试：注册→设备接入→网关调用→统计/明细/审计。"""
import json
import os
import sys
from pathlib import Path

import httpx

BASE = os.getenv("BASE_URL", "http://127.0.0.1:8000")
# 应用跑在容器里时，用 MOCK_BASE=http://host.docker.internal:8100 让容器内可达宿主机 mock
MOCK = os.getenv("MOCK_BASE", "http://127.0.0.1:8100")
EXE_FILE = Path(__file__).resolve().parent.parent / "data" / "opencode-desktop-win-x64.exe"
EXE_SIZE = EXE_FILE.stat().st_size if EXE_FILE.is_file() else 0

c = httpx.Client(base_url=BASE, timeout=30)
passed, failed = [], []


def check(name, cond, extra=""):
    if cond:
        passed.append(name)
        print(f"  PASS {name}")
    else:
        failed.append(name)
        print(f"  FAIL {name} {extra}")


print("== 1. 管理员登录与设置 ==")
r = c.post("/api/auth/login", json={"username": "admin", "password": "Admin@123456"})
check("admin login", r.status_code == 200, r.text)
admin_token = r.json()["token"]
c.headers["authorization"] = f"Bearer {admin_token}"

r = c.put("/api/admin/settings", json={
    "upstream_base_url": f"{MOCK}/v1",
    "upstream_api_key": "mock-key-123",
    # 多供应商：一个不可用（用于验证故障转移）+ 一个可用；每个供应商声明自己提供的模型
    "upstreams": [
        {"id": "dead", "name": "故障上游", "base_url": "http://127.0.0.1:65531/v1",
         "api_key": "", "weight": 1, "enabled": True,
         "models": [{"id": "test-chat", "name": "测试模型"},
                    {"id": "deepseek-v3", "name": "DeepSeek V3"}]},
        {"id": "live", "name": "主上游", "base_url": f"{MOCK}/v1",
         "api_key": "mock-key-123", "weight": 3, "enabled": True,
         "models": [{"id": "test-chat", "name": "测试模型"},
                    {"id": "deepseek-v3", "name": "DeepSeek V3"}]},
    ],
    "models": [{"id": "test-chat", "name": "测试模型"}, {"id": "deepseek-v3", "name": "DeepSeek V3"}],
    "online_threshold_minutes": 30,
    "gateway_public_url": "",
    "system_prompt": "E2E 系统提示词：请用中文回答。",
    "skills": [{"name": "e2e-skill", "description": "测试技能", "content": "# 内容"}],
    "mcps": [{"name": "e2e-mcp", "config": {"type": "remote", "url": "https://mcp.example.com/x"}}],
})
check("admin settings put", r.status_code == 200, r.text)

r = c.get("/api/admin/settings")
cfg = r.json()
check("multi upstream saved", len(cfg.get("upstreams", [])) == 2
      and all(u["api_key"] == "" for u in cfg["upstreams"]), r.text[:300])
check("provider models saved", all(
    {m["id"] for m in u.get("models", [])} == {"test-chat", "deepseek-v3"}
    for u in cfg["upstreams"]), r.text[:300])
check("global models derived", {m["id"] for m in cfg.get("models", [])} ==
      {"test-chat", "deepseek-v3"}, r.text[:300])
check("distribution saved", cfg.get("system_prompt", "").startswith("E2E")
      and cfg.get("skills") and cfg.get("mcps"), r.text[:300])

r = c.post("/api/admin/gateway-test")
check("gateway test per upstream", r.status_code == 200
      and len(r.json().get("items", [])) == 2
      and any(i["ok"] for i in r.json()["items"]), r.text[:300])

r = c.post("/api/admin/upstream-models", json={"base_url": f"{MOCK}/v1"})
probe = r.json()
check("model probe lists models", r.status_code == 200 and probe.get("ok")
      and any(m["id"] == "test-chat" for m in probe.get("models", [])), r.text[:300])
r = c.post("/api/admin/upstream-models",
           json={"base_url": f"{MOCK}/v1", "api_key": "", "upstream_id": "live"})
check("model probe reuses saved key", r.status_code == 200 and r.json().get("ok"), r.text[:200])
r = c.post("/api/admin/upstream-models", json={"base_url": "http://127.0.0.1:65531/v1"})
check("model probe failure handled", r.status_code == 200
      and not r.json().get("ok") and "连接失败" in r.json().get("message", ""), r.text[:200])
r = c.post("/api/admin/upstream-models", json={"base_url": "ftp://invalid"})
check("model probe rejects bad url", r.status_code == 422, r.text[:200])

print("== 2. 管理员新增用户（公开注册已关闭） ==")
r = c.post("/api/auth/register", json={
    "username": "52227", "password": "abc123", "email": "52227@iwk.com",
    "iwk_ticket": "IWKREQ-20261120-0008"})
check("public register disabled", r.status_code in (404, 405), r.text)

r = c.post("/api/admin/users", json={
    "username": "5223", "password": "abc123", "email": "a@b.c", "iwk_ticket": "IWKREQ-20261120-0008"})
check("reject bad username(4位)", r.status_code == 422, r.text)
r = c.post("/api/admin/users", json={
    "username": "52227", "password": "abc123", "email": "bad-email",
    "iwk_ticket": "IWKREQ-20261120-0008"})
check("reject bad email", r.status_code == 422, r.text)
r = c.post("/api/admin/users", json={
    "username": "52227", "password": "abc123", "email": "52227@iwk.com",
    "iwk_ticket": "IWKREQ-20261199-0008"})
check("reject bad iwk date", r.status_code == 422, r.text)
r = c.post("/api/admin/users", json={
    "username": "52227", "password": "abc123", "email": "52227@iwk.com",
    "iwk_ticket": "IWKREQ-20261120-0008"})
check("admin create user ok", r.status_code == 200, r.text)
r = c.post("/api/admin/users", json={
    "username": "52227", "password": "abc123", "email": "52227@iwk.com",
    "iwk_ticket": "IWKREQ-20261120-0008"})
check("reject duplicate username", r.status_code == 400, r.text)

r = c.post("/api/auth/login", json={"username": "52227", "password": "abc123"})
check("created user can login", r.status_code == 200, r.text)
user_token = r.json()["token"]

print("== 3. 设备接入 ==")
c.headers["authorization"] = f"Bearer {user_token}"
r = c.get("/api/desktop/info")
check("desktop info", r.status_code == 200 and r.json()["exe_available"], r.text)
check("desktop info plugins available", r.json().get("vscode_plugin", {}).get("available")
      and r.json().get("idea_plugin", {}).get("available")
      and r.json()["vscode_plugin"].get("size", 0) > 0, r.text[:300])
r = c.get("/api/desktop/reg-token")
check("get reg token", r.status_code == 200, r.text)
reg_token = r.json()["token"]

r = c.post("/api/devices/register", json={
    "reg_token": reg_token, "hostname": "PC-TEST-01", "ip": "10.1.1.100"})
check("device register", r.status_code == 200, r.text)
d = r.json()
device_token = d["device_token"]
check("provider config", d["config"]["provider"]["iwk"]["options"]["apiKey"] == device_token
      and "test-chat" in d["config"]["provider"]["iwk"]["models"], json.dumps(d)[:300])
# 重复注册（重装场景）应轮换令牌成功
r2 = c.post("/api/devices/register", json={
    "reg_token": reg_token, "hostname": "PC-TEST-01", "ip": "10.1.1.100"})
check("device re-register", r2.status_code == 200 and r2.json()["device_token"] != device_token, r2.text)
device_token = r2.json()["device_token"]

# 单设备限制：不同主机 + 不同 IP 拒绝接入
r3 = c.post("/api/devices/register", json={
    "reg_token": reg_token, "hostname": "PC-OTHER", "ip": "10.1.1.101"})
check("second device rejected", r3.status_code == 409 and "一台电脑" in r3.text, r3.text)
r = c.get("/api/devices")
check("still single device", len(r.json()["items"]) == 1, r.text)
# 同一主机名换 IP（DHCP 变化）允许并更新
r4 = c.post("/api/devices/register", json={
    "reg_token": reg_token, "hostname": "PC-TEST-01", "ip": "10.1.1.150"})
check("same host new ip allowed", r4.status_code == 200, r4.text)
device_token = r4.json()["device_token"]
check("register returns config version", bool(r4.json().get("config_version")), r4.text[:200])

cc = httpx.get(f"{BASE}/api/desktop/client-config",
               headers={"authorization": f"Bearer {device_token}"}, timeout=30)
ccj = cc.json()
check("client config by device token", cc.status_code == 200 and bool(ccj.get("version"))
      and ccj.get("prompt", "").startswith("E2E") and ccj.get("skills")
      and ccj.get("mcps"), cc.text[:300])
check("client config rejects bad token", httpx.get(
    f"{BASE}/api/desktop/client-config",
    headers={"authorization": "Bearer dev-bad"}, timeout=30).status_code == 401, "expected 401")
r = httpx.post(f"{BASE}/api/desktop/config-report",
               headers={"authorization": f"Bearer {device_token}"},
               json={"config_hash": "abc123", "changed_keys": ["permission", "mcp"]})
check("config report accepted", r.status_code == 200, r.text)
r = httpx.post(f"{BASE}/api/desktop/config-report",
               headers={"authorization": "Bearer dev-bad"},
               json={"config_hash": "abc123", "changed_keys": []})
check("config report rejects bad token", r.status_code == 401, r.text)

print("== 4. 网关调用（非流式） ==")
gw = httpx.Client(base_url=BASE, timeout=60)
r = gw.post("/gateway/v1/chat/completions",
            headers={"authorization": "Bearer wrong-token"},
            json={"model": "test-chat", "messages": [{"role": "user", "content": "hi"}]})
check("gateway rejects bad token", r.status_code == 401, r.text)

r = gw.post("/gateway/v1/chat/completions",
            headers={"authorization": f"Bearer {device_token}"},
            json={"model": "test-chat",
                  "messages": [{"role": "user", "content": "你好，帮我写一个快速排序"}]})
check("non-stream call 200", r.status_code == 200, r.text[:300])
body = r.json()
check("non-stream usage recorded", body.get("usage", {}).get("prompt_tokens", 0) > 0, r.text[:300])

# 系统提示词动态注入：保存的请求内容中应包含管理员配置的提示词
rr = c.get("/api/calls", params={"page_size": 1})
cid = rr.json()["items"][0]["id"]
detail = c.get(f"/api/calls/{cid}").json()
check("system prompt injected", "E2E 系统提示词" in detail.get("request_content", ""),
      detail.get("request_content", "")[:200])

r = gw.get("/gateway/v1/models")
check("gateway models list", r.status_code == 200 and
      any(m["id"] == "test-chat" for m in r.json()["data"]), r.text[:200])



print("== 5. 网关调用（流式） ==")
with gw.stream("POST", "/gateway/v1/chat/completions",
               headers={"authorization": f"Bearer {device_token}"},
               json={"model": "test-chat", "stream": True,
                     "messages": [{"role": "user", "content": "流式测试请求"}]}) as r:
    chunks = [chunk for chunk in r.iter_bytes()]
    status = r.status_code
check("stream call 200", status == 200 and b"[DONE]" in b"".join(chunks),
      f"status={status} tail={b''.join(chunks)[-200:]}")
stream_text = b"".join(chunks).decode("utf-8", "ignore")
check("stream includes usage", '"prompt_tokens": 21' in stream_text or '"prompt_tokens":21' in stream_text,
      stream_text[-300:])

print("== 6. 失败调用记录（上游不可达） ==")
c.headers["authorization"] = f"Bearer {admin_token}"
r = c.put("/api/admin/settings", json={
    "upstream_base_url": "http://127.0.0.1:9999/v1",
    "upstream_api_key": "mock-key-123",
    # 显式只保留一个不可用上游，验证全部不可用时的 502
    "upstreams": [{"id": "dead", "name": "故障上游",
                   "base_url": "http://127.0.0.1:9999/v1",
                   "api_key": "", "weight": 1, "enabled": True}],
    "models": [{"id": "test-chat", "name": "测试模型"}, {"id": "deepseek-v3", "name": "DeepSeek V3"}],
    "online_threshold_minutes": 30, "gateway_public_url": ""})
check("switch upstream to dead port", r.status_code == 200, r.text)
r = gw.post("/gateway/v1/chat/completions",
            headers={"authorization": f"Bearer {device_token}"},
            json={"model": "test-chat", "messages": [{"role": "user", "content": "触发失败"}]})
check("dead upstream returns 502", r.status_code == 502, r.text[:200])
r = c.put("/api/admin/settings", json={
    "upstream_base_url": f"{MOCK}/v1",
    "upstream_api_key": "mock-key-123",
    # 恢复：故障上游 + 可用上游，供 8.5 验证故障转移
    "upstreams": [
        {"id": "dead", "name": "故障上游", "base_url": "http://127.0.0.1:65531/v1",
         "api_key": "", "weight": 1, "enabled": True},
        {"id": "live", "name": "主上游", "base_url": f"{MOCK}/v1",
         "api_key": "mock-key-123", "weight": 3, "enabled": True},
    ],
    "models": [{"id": "test-chat", "name": "测试模型"}, {"id": "deepseek-v3", "name": "DeepSeek V3"}],
    "online_threshold_minutes": 30, "gateway_public_url": ""})
check("restore upstream", r.status_code == 200, r.text)

print("== 7. 数据查询 ==")
c.headers["authorization"] = f"Bearer {admin_token}"
r = c.get("/api/overview/summary")
s = r.json()
check("summary counts", r.status_code == 200 and s["total_calls"] == 3 and s["failed_calls"] == 1
      and s["total_tokens"] > 0 and s["connected_accounts"] == 1, r.text)
r = c.get("/api/overview/summary", params={"username": "52227"})
check("summary filter by user", r.json()["total_calls"] == 3, r.text)
r = c.get("/api/overview/chart")
check("chart series", r.status_code == 200 and len(r.json()["series"]) > 0
      and sum(x["calls"] for x in r.json()["series"]) == 3, r.text[:300])
r = c.get("/api/overview/users/options", params={"keyword": "522"})
check("users options fuzzy", r.status_code == 200 and "52227" in r.json()["items"], r.text)

r = c.get("/api/calls")
calls = r.json()
check("calls list", r.status_code == 200 and calls["total"] == 3, r.text[:300])
success_row = next(x for x in calls["items"]
                   if x["status"] == "success" and "快速排序" in x["request_preview"])
failed_row = next(x for x in calls["items"] if x["status"] == "failed")
check("call fields", success_row["model"] == "test-chat" and success_row["duration_ms"] >= 0
      and success_row["prompt_tokens"] > 0, json.dumps(success_row)[:300])
r = c.get(f"/api/calls/{failed_row['id']}")
err_msg = r.json().get("error_msg", "")
check("failed call recorded", "上游连接失败" in err_msg or "所有上游不可用" in err_msg, r.text[:300])
r = c.get(f"/api/calls/{success_row['id']}")
check("call detail", r.status_code == 200 and "帮我写一个快速排序" in r.json()["request_content"], r.text[:300])
r = c.get("/api/calls", params={"status": "failed"})
check("calls filter status", r.json()["total"] == 1, r.text)

r = c.get("/api/devices")
devs = r.json()["items"]
check("devices list online", r.status_code == 200 and len(devs) == 1
      and devs[0]["online"] is True and devs[0]["hostname"] == "PC-TEST-01"
      and devs[0]["install_modes"] == ["desktop"], r.text)

r = c.get("/api/admin/audit-logs")
logs = r.json()
actions = {x["action"] for x in logs["items"]}
check("audit logs", r.status_code == 200 and logs["total"] >= 6 and
      {"LOGIN", "USER_CREATE", "DEVICE_REGISTER", "SETTINGS_UPDATE"} <= actions,
      str(actions))
check("audit has ip", all(x["ip"] for x in logs["items"]), "")

print("== 8. 普通用户权限隔离 ==")
c.headers["authorization"] = f"Bearer {user_token}"
r = c.get("/api/overview/summary")
check("user summary scoped", r.json()["total_calls"] == 3, r.text)  # 该用户是唯一数据来源
r = c.get("/api/admin/audit-logs")
check("user cannot access audit", r.status_code == 403, r.text)
r = c.get("/api/devices")
check("user devices scoped", len(r.json()["items"]) == 1, r.text)

print("== 8.5 多上游故障转移与用户并发上限 ==")
adm = httpx.Client(base_url=BASE, timeout=30)
adm.headers["authorization"] = f"Bearer {admin_token}"
gwx = httpx.Client(base_url=BASE, timeout=60)
fails = 0
for _ in range(6):
    rr = gwx.post("/gateway/v1/chat/completions",
                  headers={"authorization": f"Bearer {device_token}"},
                  json={"model": "test-chat",
                        "messages": [{"role": "user", "content": "failover"}]})
    if rr.status_code != 200:
        fails += 1
check("upstream failover always succeeds", fails == 0, f"failed {fails}/6")

uid = next(u["id"] for u in adm.get("/api/admin/users").json()["items"]
           if u["username"] == "52227")
adm.patch(f"/api/admin/users/{uid}/concurrency-limit", json={"concurrency_limit": 1})
import concurrent.futures as _cf


def _slow_call(_):
    return gwx.post("/gateway/v1/chat/completions",
                    headers={"authorization": f"Bearer {device_token}"},
                    json={"model": "test-chat",
                          "messages": [{"role": "user", "content": "slow 并发测试"}]}).status_code


with _cf.ThreadPoolExecutor(max_workers=2) as ex:
    codes = sorted(ex.map(_slow_call, range(2)))
check("user concurrency limit enforced", codes == [200, 429], str(codes))
check("users list has concurrency", any(
    u.get("concurrency_limit") == 1 for u in adm.get("/api/admin/users").json()["items"]),
    "not found")
adm.patch(f"/api/admin/users/{uid}/concurrency-limit", json={"concurrency_limit": 0})

print("== 8.6 模型与供应商绑定 ==")
r = adm.put("/api/admin/settings", json={
    "upstreams": [
        {"id": "dead", "name": "故障上游", "base_url": "http://127.0.0.1:65531/v1",
         "api_key": "", "weight": 1, "enabled": True,
         "models": [{"id": "deepseek-v3", "name": "DeepSeek V3"}]},
        {"id": "live", "name": "主上游", "base_url": f"{MOCK}/v1",
         "api_key": "mock-key-123", "weight": 3, "enabled": True,
         "models": [{"id": "test-chat", "name": "测试模型"}]},
    ],
})
check("bind models to providers", r.status_code == 200, r.text)
cfg = adm.get("/api/admin/settings").json()
check("global models union", {m["id"] for m in cfg.get("models", [])} ==
      {"test-chat", "deepseek-v3"}, r.text[:200])
r = gwx.post("/gateway/v1/chat/completions",
             headers={"authorization": f"Bearer {device_token}"},
             json={"model": "deepseek-v3",
                   "messages": [{"role": "user", "content": "只绑定故障上游"}]})
check("model routed only to its provider", r.status_code == 502, r.text[:200])
r = gwx.post("/gateway/v1/chat/completions",
             headers={"authorization": f"Bearer {device_token}"},
             json={"model": "unknown-model",
                   "messages": [{"role": "user", "content": "未知模型"}]})
check("unknown model 404", r.status_code == 404 and "model_not_found" in r.text,
      r.text[:200])
r = gwx.get("/gateway/v1/models")
ids = {m["id"] for m in r.json().get("data", [])}
check("models endpoint reflects providers",
      ids == {"test-chat", "deepseek-v3"}, str(ids))
r = gwx.post("/gateway/v1/chat/completions",
             headers={"authorization": f"Bearer {device_token}"},
             json={"model": "test-chat",
                   "messages": [{"role": "user", "content": "绑定模型正常调用"}]})
check("bound model still works", r.status_code == 200, r.text[:200])

print("== 9. 一键安装脚本与下载 ==")
r = c.get("/api/desktop/setup-script")
check("setup script stub", r.status_code == 200
      and "opencode-setup.bat" in r.headers.get("content-disposition", "")
      and "/api/desktop/setup-ps?token=" in r.text
      and "#PS:BEGIN" not in r.text
      and r.text.isascii(), r.text[:200])
with c.stream("GET", "/api/desktop/download") as r:
    head = next(r.iter_bytes(1024))
    total = int(r.headers.get("content-length", 0))
check("exe download streams", head[:2] == b"MZ" and total > 100 * 1024 * 1024
      and (EXE_SIZE == 0 or total == EXE_SIZE),
      f"head={head[:2]} len={total} expect={EXE_SIZE}")
r = c.get("/api/desktop/reg-token")
reg = r.json()["token"]
with c.stream("GET", "/api/desktop/package", params={"token": reg}) as r:
    head = next(r.iter_bytes(1024))
    total = int(r.headers.get("content-length", 0))
check("installer package by reg token", head[:2] == b"MZ" and total > 100 * 1024 * 1024
      and (EXE_SIZE == 0 or total == EXE_SIZE),
      f"head={head[:2]} len={total} expect={EXE_SIZE}")
r = c.get("/api/desktop/package", params={"token": "invalid"})
check("package rejects invalid token", r.status_code == 401, r.text)
r = c.get("/api/desktop/package-meta", params={"token": reg})
meta = r.json() if r.status_code == 200 else {}
meta_ok = (r.status_code == 200 and meta.get("size") == total
           and len(meta.get("sha256", "")) == 64)
check("package meta by reg token", meta_ok, r.text[:200])
r = c.get("/api/desktop/package-meta", params={"token": "invalid"})
check("package meta rejects invalid token", r.status_code == 401, r.text)
# CLI 元信息：未下发时 available=False；下发后可按注册码下载并校验 SHA256
r = c.get("/api/desktop/cli-meta", params={"token": reg})
cli_meta = r.json() if r.status_code == 200 else {}
check("cli meta by reg token", r.status_code == 200 and "available" in cli_meta, r.text[:200])
r = c.get("/api/desktop/cli-meta", params={"token": "invalid"})
check("cli meta rejects invalid token", r.status_code == 401, r.text)
# 整包：元信息与下载（安装包 + CLI + IDE 插件一次到位）
r = c.get("/api/desktop/bundle-meta", params={"token": reg})
bmeta = r.json() if r.status_code == 200 else {}
check("bundle meta by reg token", r.status_code == 200 and bmeta.get("size", 0) > 100 * 1024 * 1024
      and len(bmeta.get("sha256", "")) == 64 and "opencode-desktop-win-x64.exe" in bmeta.get("files", []),
      r.text[:200])
r = c.get("/api/desktop/bundle-meta", params={"token": "invalid"})
check("bundle meta rejects invalid token", r.status_code == 401, r.text)
r = c.get("/api/desktop/bundle", params={"token": reg})
check("bundle download by reg token", r.status_code == 200 and r.content[:2] == b"PK"
      and len(r.content) == bmeta.get("size"), f"len={len(r.content)}")
if cli_meta.get("available"):
    r = c.get("/api/desktop/cli", params={"token": reg})
    check("cli download by reg token", r.status_code == 200
          and len(r.content) == cli_meta.get("size"), f"len={len(r.content)}")
else:
    r = c.get("/api/desktop/cli", params={"token": reg})
    check("cli download 404 when not deployed", r.status_code == 404, r.text)
r = c.get("/api/desktop/setup-ps", params={"token": reg})
check("setup ps by reg token", r.status_code == 200 and "#PS:BEGIN" in r.text
      and "api/devices/register" in r.text
      and "install_mode = 'desktop'" in r.text
      and "DisallowStartIfOnBatteries" in r.text
      and "sync-hidden.vbs" in r.text and "wscript.exe" in r.text
      and "package-meta" in r.text and "Stop-OpenCodeProcesses" in r.text
      and "-Verb RunAs" in r.text and "WindowsBuiltInRole" in r.text
      and "Get-OpenCodeInstallDirs" in r.text and "Find-CliSource" in r.text
      and "Remove-OpenCodeInstallation" in r.text and "cli-meta" in r.text
      and "opencode-cli" in r.text and "OC_SKIP_PATH_SETUP" in r.text, r.text[:200])
r = c.get("/api/desktop/setup-ps", params={"token": "invalid"})
check("setup ps rejects invalid token", r.status_code == 401, r.text)

print("== 9.1 IDE 插件下载与安装方式标记 ==")
r = c.get("/api/desktop/plugin/vscode")
check("vscode plugin download", r.status_code == 200 and r.content[:2] == b"PK"
      and r.headers.get("x-install-mode") == "vscode"
      and r.headers.get("x-device-matched") == "1",
      f"status={r.status_code} mode={r.headers.get('x-install-mode')} "
      f"matched={r.headers.get('x-device-matched')}")
r = c.get("/api/devices")
modes = next(d["install_modes"] for d in r.json()["items"] if d["hostname"] == "PC-TEST-01")
check("device marks vscode cumulatively", modes == ["desktop", "vscode"], str(modes))
r = c.get("/api/desktop/plugin/idea")
check("idea plugin download", r.status_code == 200 and r.content[:2] == b"PK"
      and r.headers.get("x-install-mode") == "idea", f"status={r.status_code}")
r = c.get("/api/devices")
modes = next(d["install_modes"] for d in r.json()["items"] if d["hostname"] == "PC-TEST-01")
check("device marks all install modes", modes == ["desktop", "vscode", "idea"], str(modes))
r = c.get("/api/desktop/plugin/unknown")
check("plugin rejects unknown mode", r.status_code == 404, r.text)
r = c.get("/api/desktop/uninstall-script")
check("uninstall script stub", r.status_code == 200
      and "uninstall-opencode.bat" in r.headers.get("content-disposition", "")
      and "/api/desktop/uninstall-ps?token=" in r.text and r.text.isascii(), r.text[:200])
r = c.get("/api/desktop/uninstall-ps", params={"token": reg})
check("uninstall ps by reg token", r.status_code == 200 and "OpenCode 卸载" in r.text
      and "Remove-UserData" in r.text
      and ".local\\share\\opencode" in r.text
      and "ai.opencode.desktop" in r.text
      and "-Verb RunAs" in r.text and "WindowsBuiltInRole" in r.text, r.text[:200])
r = c.get("/api/desktop/uninstall-ps", params={"token": "invalid"})
check("uninstall ps rejects invalid token", r.status_code == 401, r.text)

print("== 9.5 卸载自动注销（独立用户） ==")
c.headers["authorization"] = f"Bearer {admin_token}"
r = c.post("/api/admin/users", json={"username": "52228", "password": "abc123",
                                     "email": "u2@iwk.com",
                                     "iwk_ticket": "IWKREQ-20261120-0002"})
check("create user2", r.status_code == 200, r.text)
c2 = httpx.Client(base_url=BASE, timeout=30)
ut2 = c2.post("/api/auth/login", json={"username": "52228", "password": "abc123"}).json()["token"]
c2.headers["authorization"] = f"Bearer {ut2}"
reg2 = c2.get("/api/desktop/reg-token").json()["token"]
d2 = c2.post("/api/devices/register", json={
    "reg_token": reg2, "hostname": "PC-UNREG", "ip": "10.2.2.2"}).json()
# 先产生一条调用记录，验证有历史调用的设备也能正常自动注销
gw2 = httpx.Client(base_url=BASE, timeout=30)
r = gw2.post("/gateway/v1/chat/completions",
             headers={"authorization": f"Bearer {d2['device_token']}"},
             json={"model": "test-chat",
                   "messages": [{"role": "user", "content": "unregister with call"}]})
check("call before unregister", r.status_code == 200, r.text[:200])
r = httpx.post(f"{BASE}/api/devices/unregister", json={},
               headers={"authorization": f"Bearer {d2['device_token']}"})
check("device self unregister", r.status_code == 200, r.text)
r = httpx.post(f"{BASE}/api/devices/unregister", json={},
               headers={"authorization": "Bearer dev-invalid"})
check("unregister rejects bad token", r.status_code == 401, r.text)
r = c2.get("/api/desktop/plugin/vscode")
check("plugin download without device", r.status_code == 200
      and r.headers.get("x-device-matched") == "0", r.text[:200])
r = c2.get("/api/desktop/plugin/idea")
check("plugin download no device still serves file", r.status_code == 200
      and r.content[:2] == b"PK", str(r.status_code))

print("== 10. 审计日志（下载动作） ==")
c.headers["authorization"] = f"Bearer {admin_token}"
r = c.get("/api/admin/audit-logs")
actions = {x["action"] for x in r.json()["items"]}
check("audit download actions", {"EXE_DOWNLOAD", "SCRIPT_DOWNLOAD",
                                 "CLIENT_CONFIG_MODIFIED"} <= actions, str(actions))

print()
print(f"===== 结果: {len(passed)} 通过 / {len(failed)} 失败 =====")
if failed:
    print("失败项:", failed)
    sys.exit(1)
