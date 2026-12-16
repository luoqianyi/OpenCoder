import hashlib
import json
import logging
import threading
import zipfile
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from sqlalchemy.orm import Session

from ..audit import audit, available_models, config_version, get_settings
from ..config import CLI_PATH, DATA_DIR, EXE_PATH, PLUGINS_DIR, PROJECT_ROOT, REG_TOKEN_DAYS
from ..deps import get_client_ip, get_current_user, get_db
from ..models import Device, User
from ..schemas import ConfigReportIn
from ..security import create_reg_token, decode_token, sha256_hex
from .devices import _gateway_url, merge_install_modes

router = APIRouter(prefix="/api/desktop", tags=["desktop"])
log = logging.getLogger("opencode-admin.desktop")
CHUNK_SIZE = 256 * 1024

# IDE 插件安装包：mode -> (文件名, 显示名)
PLUGIN_SPECS = {
    "vscode": ("opencode-sidecar-0.2.0.vsix", "VS Code 插件"),
    "idea": ("opencode-plugin-gui-only-26.9.2910.zip", "IDEA 插件"),
}
PLUGIN_FALLBACK_DIR = PROJECT_ROOT / "downloads" / "opencode-v1.18.31-ide"


def _plugin_path(mode: str):
    """按模式解析插件安装包：优先 data/plugins，回退到仓库 downloads 目录。"""
    spec = PLUGIN_SPECS.get(mode)
    if not spec:
        return None
    for base in (PLUGINS_DIR, PLUGIN_FALLBACK_DIR):
        candidate = base / spec[0]
        if candidate.is_file():
            return candidate
    return None


def _plugin_info(mode: str) -> dict:
    p = _plugin_path(mode)
    return {
        "available": bool(p),
        "size": p.stat().st_size if p else 0,
        "filename": PLUGIN_SPECS[mode][0],
    }


@router.get("/info")
def info(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    settings = get_settings(db)
    return {
        "gateway_url": f"{_gateway_url(request, db)}/gateway/v1",
        "exe_available": EXE_PATH.is_file(),
        "exe_size": EXE_PATH.stat().st_size if EXE_PATH.is_file() else 0,
        "vscode_plugin": _plugin_info("vscode"),
        "idea_plugin": _plugin_info("idea"),
        "models": available_models(settings),
        "upstream_configured": bool(settings.get("upstream_base_url")
                                    or settings.get("upstreams")),
        "reg_token_days": REG_TOKEN_DAYS,
    }


@router.get("/plugin/{mode}")
def download_plugin(mode: str, request: Request,
                    user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """下载 IDE 插件安装包，并把当前用户已有设备标记为对应的安装方式。"""
    if mode not in PLUGIN_SPECS:
        raise HTTPException(status_code=404, detail="不支持的插件类型")
    path = _plugin_path(mode)
    if not path:
        raise HTTPException(status_code=404, detail="插件安装包未就绪，请联系管理员")
    filename, label = PLUGIN_SPECS[mode]

    # 仅更新已有设备记录，不因下载插件而新建设备
    d = (db.query(Device)
           .filter(Device.user_id == user.id, Device.status == "active")
           .order_by(Device.last_active_at.desc().nullslast(), Device.registered_at.desc())
           .first())
    if d:
        d.install_modes = merge_install_modes(d.install_modes, mode)
        db.commit()
    audit(db, user=user, action="PLUGIN_DOWNLOAD",
          detail=f"下载 {label} 安装包" + (f"（{d.hostname}）" if d else "（尚未接入桌面版）"),
          ip=get_client_ip(request))
    return FileResponse(path, filename=filename, media_type="application/octet-stream",
                        headers={"X-Install-Mode": mode,
                                 "X-Device-Matched": "1" if d else "0"})


@router.get("/download")
def download_exe(request: Request, user: User = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    if not EXE_PATH.is_file():
        raise HTTPException(status_code=404, detail="安装包未就绪：请将 opencode-desktop-win-x64.exe 放入服务端 data 目录")
    audit(db, user=user, action="EXE_DOWNLOAD", detail="下载 OpenCode 桌面版安装包",
          ip=get_client_ip(request))
    return FileResponse(EXE_PATH, filename="opencode-desktop-win-x64.exe",
                        media_type="application/octet-stream")


_INSTALLER_HASH_CACHE: dict = {}
_CLI_HASH_CACHE: dict = {}


def _sha256_cached(path, cache: dict) -> str:
    """按 (路径, 大小, mtime) 缓存文件 SHA256，避免每次请求重复计算。"""
    st = path.stat()
    key = (str(path), st.st_size, int(st.st_mtime))
    digest = cache.get(key)
    if not digest:
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        digest = h.hexdigest()
        cache.clear()  # 只保留当前文件的哈希
        cache[key] = digest
    return digest


def _installer_meta() -> dict:
    """安装包元信息（大小 + SHA256），供一键安装脚本校验本地缓存与下载完整性。"""
    if not EXE_PATH.is_file():
        raise HTTPException(status_code=404,
                            detail="安装包未就绪：请将 opencode-desktop-win-x64.exe 放入服务端 data 目录")
    return {"filename": "opencode-desktop-win-x64.exe", "size": EXE_PATH.stat().st_size,
            "sha256": _sha256_cached(EXE_PATH, _INSTALLER_HASH_CACHE)}


def _cli_meta():
    """CLI 元信息；未下发时返回 available=False，脚本据此跳过 CLI 准备。"""
    if not CLI_PATH.is_file():
        return {"available": False, "filename": "opencode-cli.exe", "size": 0, "sha256": ""}
    return {"available": True, "filename": "opencode-cli.exe", "size": CLI_PATH.stat().st_size,
            "sha256": _sha256_cached(CLI_PATH, _CLI_HASH_CACHE)}


def _reg_token_user(token: str, request: Request, db: Session, what: str) -> User:
    """注册码鉴权（一键安装脚本内不保存会话令牌）。"""
    ip = get_client_ip(request)
    payload = decode_token(token)
    if not payload or payload.get("purpose") != "device_register":
        log.warning("%s被拒绝: 注册码无效 ip=%s", what, ip)
        raise HTTPException(status_code=401, detail="注册码无效或已过期，请重新下载安装脚本")
    user = db.get(User, int(payload["sub"]))
    if not user or user.status != "active":
        log.warning("%s被拒绝: 账号不可用 ip=%s", what, ip)
        raise HTTPException(status_code=403, detail="账号不可用")
    return user


@router.get("/package-meta")
def package_meta(token: str, request: Request, db: Session = Depends(get_db)):
    """安装包大小与 SHA256（注册码鉴权）：脚本据此判断是否复用本地安装包、下载是否完整。"""
    _reg_token_user(token, request, db, "安装包元信息")
    return _installer_meta()


@router.get("/cli-meta")
def cli_meta(token: str, request: Request, db: Session = Depends(get_db)):
    """CLI 元信息（注册码鉴权）：桌面端安装包未携带 opencode-cli.exe 时由管理端单独下发。"""
    _reg_token_user(token, request, db, "CLI 元信息")
    return _cli_meta()


@router.get("/cli")
def download_cli(token: str, request: Request, db: Session = Depends(get_db)):
    """下载 OpenCode 命令行（注册码鉴权），脚本写入安装目录 resources。"""
    user = _reg_token_user(token, request, db, "CLI 下载")
    if not CLI_PATH.is_file():
        raise HTTPException(status_code=404,
                            detail="CLI 未就绪：请将 opencode-cli.exe 放入服务端 data 目录")
    audit(db, user=user, action="CLI_DOWNLOAD", detail="一键安装脚本下载 OpenCode 命令行",
          ip=get_client_ip(request))
    return FileResponse(CLI_PATH, filename="opencode-cli.exe", media_type="application/octet-stream")


# ---------- 整包（安装包 + CLI）一次性下发 ----------
BUNDLE_NAME = "opencode-bundle.zip"
_BUNDLE_HASH_CACHE: dict = {}
_BUNDLE_LOCK = threading.Lock()


def _bundle_sources() -> list[tuple[str, Path]]:
    """整包内容：桌面端安装包与 CLI（存在时）。"""
    items: list[tuple[str, Path]] = []
    if EXE_PATH.is_file():
        items.append(("opencode-desktop-win-x64.exe", EXE_PATH))
    if CLI_PATH.is_file():
        items.append(("opencode-cli.exe", CLI_PATH))
    return items


def _bundle_path() -> Path:
    return DATA_DIR / BUNDLE_NAME


def _ensure_bundle() -> Path:
    """直接使用 data 目录下已生成的整包；仅在缺失时才生成一次。

    需要重建时删除 data/opencode-bundle.zip 即可（不会被每次下载重新压缩）。
    """
    out = _bundle_path()
    if out.is_file():
        return out
    items = _bundle_sources()
    if not items:
        raise HTTPException(status_code=404, detail="安装包未就绪：请将 opencode-desktop-win-x64.exe 放入服务端 data 目录")
    with _BUNDLE_LOCK:
        if out.is_file():
            return out
        tmp = out.with_suffix(".tmp")
        log.info("生成整包（极致压缩）: %d 个文件", len(items))
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9, allowZip64=True) as zf:
            for name, p in items:
                zf.write(p, arcname=name)
        tmp.replace(out)
        _BUNDLE_HASH_CACHE.clear()
        log.info("整包生成完成: %s (%.1f MB)", out, out.stat().st_size / 1048576)
    return out


def _bundle_meta() -> dict:
    path = _ensure_bundle()
    names = [name for name, _ in _bundle_sources()]
    return {"filename": BUNDLE_NAME, "size": path.stat().st_size,
            "sha256": _sha256_cached(path, _BUNDLE_HASH_CACHE), "files": names}


@router.get("/bundle-meta")
def bundle_meta(token: str, request: Request, db: Session = Depends(get_db)):
    """整包元信息（注册码鉴权）：大小、SHA256 与包含的文件。"""
    _reg_token_user(token, request, db, "整包元信息")
    return _bundle_meta()


@router.get("/bundle")
def download_bundle(token: str, request: Request, db: Session = Depends(get_db)):
    """一次性下载整包（安装包 + CLI），脚本解压后本地安装。"""
    user = _reg_token_user(token, request, db, "整包下载")
    path = _ensure_bundle()
    audit(db, user=user, action="BUNDLE_DOWNLOAD", detail="一键安装脚本下载整包",
          ip=get_client_ip(request))
    return FileResponse(path, filename=BUNDLE_NAME, media_type="application/zip")


@router.get("/package")
def download_package(token: str, request: Request, db: Session = Depends(get_db)):
    """一键安装脚本下载安装包：用注册码鉴权（脚本内不保存会话令牌）。带进度日志。"""
    ip = get_client_ip(request)
    payload = decode_token(token)
    if not payload or payload.get("purpose") != "device_register":
        log.warning("安装包下载被拒绝: 注册码无效 ip=%s", ip)
        raise HTTPException(status_code=401, detail="注册码无效或已过期，请重新下载安装脚本")
    user = db.get(User, int(payload["sub"]))
    if not user or user.status != "active":
        log.warning("安装包下载被拒绝: 账号不可用 ip=%s", ip)
        raise HTTPException(status_code=403, detail="账号不可用")
    if not EXE_PATH.is_file():
        log.error("安装包下载失败: 安装包不存在 path=%s", EXE_PATH)
        raise HTTPException(status_code=404, detail="安装包未就绪：请将 opencode-desktop-win-x64.exe 放入服务端 data 目录")
    audit(db, user=user, action="EXE_DOWNLOAD", detail="一键安装脚本下载桌面端安装包", ip=ip)

    total = EXE_PATH.stat().st_size
    log.info("安装包下载开始: user=%s ip=%s 大小=%.1fMB", user.username, ip, total / 1048576)

    def iter_file():
        sent = 0
        step = max(1, total // 10)
        mark = step
        try:
            with EXE_PATH.open("rb") as f:
                while True:
                    chunk = f.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    sent += len(chunk)
                    yield chunk
                    if sent >= mark:
                        log.info("安装包下载进度: user=%s ip=%s %.0f%% (%d/%d)",
                                 user.username, ip, sent * 100 / total, sent, total)
                        mark += step
            log.info("安装包下载完成: user=%s ip=%s 已发送=%d", user.username, ip, sent)
        except GeneratorExit:
            log.warning("安装包下载中断: user=%s ip=%s 已发送=%d/%d（客户端断开）",
                        user.username, ip, sent, total)
            raise
        except Exception as exc:
            log.warning("安装包下载中断: user=%s ip=%s 已发送=%d/%d 错误=%s",
                        user.username, ip, sent, total, exc)
            raise

    return StreamingResponse(
        iter_file(),
        media_type="application/octet-stream",
        headers={
            "Content-Length": str(total),
            "Content-Disposition": 'attachment; filename="opencode-desktop-win-x64.exe"',
        },
    )


def _auth_device(request: Request, db: Session) -> Device | None:
    auth = request.headers.get("authorization") or ""
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if not token:
        return None
    return db.query(Device).filter(Device.token_hash == sha256_hex(token),
                                   Device.status == "active").first()


@router.get("/client-config")
def client_config(request: Request, db: Session = Depends(get_db)):
    """客户端配置同步：设备令牌鉴权，返回带版本号的配置（提示词/Skills/MCP/模型）。"""
    d = _auth_device(request, db)
    if not d:
        raise HTTPException(status_code=401, detail="设备令牌无效")
    user = db.get(User, d.user_id)
    if not user or user.status != "active":
        raise HTTPException(status_code=403, detail="账号不可用")
    settings = get_settings(db)
    gw = _gateway_url(request, db)
    models = available_models(settings)
    # 下发完整模型对象（能力字段原样写入客户端 opencode.json），键即模型 ID；
    # x_gateway 是网关侧采样覆盖，不下发
    config = {"provider": {"iwk": {"models": {
        m["id"]: {k: v for k, v in m.items() if k not in ("id", "x_gateway")}
        for m in models}}}}
    if models:
        config["model"] = f"iwk/{models[0]['id']}"
    payload = {
        "version": config_version(settings),
        "gateway_url": f"{gw}/gateway/v1",
        "config": config,
        "models": models,
        "prompt": settings.get("system_prompt", ""),
        "skills": settings.get("skills", []),
        "mcps": settings.get("mcps", []),
    }
    # 显式 charset，确保 PowerShell 5.1 Invoke-RestMethod 正确解码中文
    return Response(content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    media_type="application/json; charset=utf-8")


@router.post("/config-report")
def config_report(body: ConfigReportIn, request: Request, db: Session = Depends(get_db)):
    """客户端定时上报 opencode.json 被本地修改（设备令牌鉴权），写入审计日志。"""
    d = _auth_device(request, db)
    if not d:
        raise HTTPException(status_code=401, detail="设备令牌无效")
    user = db.get(User, d.user_id)
    if not user or user.status != "active":
        raise HTTPException(status_code=403, detail="账号不可用")
    if body.changed_keys:
        keys = "、".join(body.changed_keys)
        detail = f"客户端修改 opencode.json：{d.hostname}（{d.ip}），涉及 {keys}"
    else:
        detail = f"客户端修改 opencode.json：{d.hostname}（{d.ip}），内容已变更"
    audit(db, user=user, action="CLIENT_CONFIG_MODIFIED", detail=detail,
          ip=get_client_ip(request))
    return {"ok": True}


@router.get("/reg-token")
def reg_token(user: User = Depends(get_current_user)):
    return {"token": create_reg_token(user.id), "expires_in_days": REG_TOKEN_DAYS}


PS_TEMPLATE = r'''#PS:BEGIN
# ============================================================
#  OpenCode 桌面端 一键安装并纳管脚本（由管理端自动生成）
#  流程：注册设备 -> 写入网关配置 -> 下载并静默安装 -> 纳管校验 -> 启动
# ============================================================
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
# 内网环境不走系统代理，避免请求被代理拦截
try { [System.Net.WebRequest]::DefaultWebProxy = $null } catch {}
# 非交互终端（如 Git Bash / 重定向）下 Read-Host 可能抛错，这里兜底
function Wait-Key {
  try { Read-Host '按回车键退出' | Out-Null } catch { Start-Sleep -Seconds 3 }
}

$GatewayUrl = '__GATEWAY__'.Trim().Trim("'").Trim('"').Trim('`').TrimEnd('/')
$RegToken   = '__REGTOKEN__'.Trim()

Write-Host ''
Write-Host '=== OpenCode 一键安装与纳管 ===' -ForegroundColor Cyan
Write-Host ("管理端地址: " + $GatewayUrl)
Write-Host ("主机名: " + $env:COMPUTERNAME)

# 获取本机内网 IPv4
$ip = $null
try {
  $ip = (Get-NetIPAddress -AddressFamily IPv4 |
         Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } |
         Sort-Object InterfaceMetric -ErrorAction SilentlyContinue |
         Select-Object -First 1).IPAddress
} catch {}
if (-not $ip) {
  try {
    $ip = ([System.Net.Dns]::GetHostAddresses($env:COMPUTERNAME) |
           Where-Object { $_.AddressFamily -eq 'InterNetwork' } | Select-Object -First 1).IPAddressToString
  } catch {}
}
Write-Host ("本机IP: " + $ip)

# 1. 注册设备，获取设备令牌与配置
# 若地址是 http:// 会先尝试 https://，避免 HTTPS 网关的 301 跳转把 POST 变成 GET（表现为 404）
$bases = @($GatewayUrl)
if ($GatewayUrl -match '^http://') { $bases += ($GatewayUrl -replace '^http://', 'https://') }
$body = @{ reg_token = $RegToken; hostname = $env:COMPUTERNAME; ip = "$ip"; install_mode = 'desktop' } | ConvertTo-Json
$resp = $null
$errs = @()
foreach ($base in $bases) {
  try {
    $resp = Invoke-RestMethod -Uri "$base/api/devices/register" -Method Post `
             -Body ([System.Text.Encoding]::UTF8.GetBytes($body)) `
             -ContentType 'application/json; charset=utf-8' -TimeoutSec 30
    $GatewayUrl = $base
    break
  } catch {
    $msg = $_.Exception.Message
    try {
      if ($_.ErrorDetails -and $_.ErrorDetails.Message) {
        $j = $_.ErrorDetails.Message | ConvertFrom-Json
        if ($j.detail) { $msg = [string]$j.detail }
      }
    } catch {}
    if ($errs -notcontains $msg) { $errs += $msg }
  }
}
if (-not $resp) {
  Write-Host ('注册失败: ' + ($errs -join ' | ')) -ForegroundColor Red
  Write-Host '请确认注册码未过期（可在管理端重新下载脚本），且本机能访问管理端地址。'
  Wait-Key
  exit 1
}

# 2. 写入 opencode.json（合并已有配置，保留其他 provider）
$cfgDir = Join-Path $env:USERPROFILE '.config\opencode'
$cfgPath = Join-Path $cfgDir 'opencode.json'
New-Item -ItemType Directory -Force -Path $cfgDir | Out-Null

$cfg = $null
if (Test-Path $cfgPath) {
  try {
    $raw = Get-Content $cfgPath -Raw -Encoding UTF8
    $cfg = $raw | ConvertFrom-Json
    Copy-Item $cfgPath "$cfgPath.bak-$(Get-Date -Format 'yyyyMMddHHmmss')" -Force
    Write-Host '已备份原有 opencode.json'
  } catch {
    Write-Host '原有 opencode.json 解析失败，将覆盖（已备份损坏文件）' -ForegroundColor Yellow
    Copy-Item $cfgPath "$cfgPath.bak-$(Get-Date -Format 'yyyyMMddHHmmss')" -Force
    $cfg = $null
  }
}
if (-not $cfg) { $cfg = New-Object PSObject }

$provider = $resp.config.provider.iwk
if ($cfg.PSObject.Properties['provider'] -and $cfg.provider) {
  if ($cfg.provider.PSObject.Properties['iwk']) { $cfg.provider.iwk = $provider }
  else { $cfg.provider | Add-Member -MemberType NoteProperty -Name 'iwk' -Value $provider }
} else {
  $cfg | Add-Member -MemberType NoteProperty -Name 'provider' -Value (
    New-Object PSObject -Property @{ iwk = $provider })
}
if ($resp.config.PSObject.Properties['model']) {
  if ($cfg.PSObject.Properties['model']) { $cfg.model = $resp.config.model }
  else { $cfg | Add-Member -MemberType NoteProperty -Name 'model' -Value $resp.config.model }
}

# 2.1 下发系统提示词（写入 AGENTS.md，并加入 instructions）
$promptText = ''
if ($resp.PSObject.Properties['prompt'] -and $resp.prompt) { $promptText = [string]$resp.prompt }
if ($promptText.Trim().Length -gt 0) {
  $promptPath = Join-Path $cfgDir 'AGENTS.md'
  [System.IO.File]::WriteAllText($promptPath, $promptText, (New-Object System.Text.UTF8Encoding($false)))
  $inst = @()
  if ($cfg.PSObject.Properties['instructions'] -and $cfg.instructions) {
    if ($cfg.instructions -is [System.Array]) { $inst = @($cfg.instructions) }
    else { $inst = @([string]$cfg.instructions) }
  }
  if ($inst -notcontains $promptPath) { $inst += $promptPath }
  if ($cfg.PSObject.Properties['instructions']) { $cfg.instructions = $inst }
  else { $cfg | Add-Member -MemberType NoteProperty -Name 'instructions' -Value $inst }
  Write-Host ('系统提示词已下发: ' + $promptPath)
}

# 2.2 下发 Skills（skills/<name>/SKILL.md，并登记到 skills 路径列表）
$skillPaths = @()
$skillsRoot = Join-Path $cfgDir 'skills'
foreach ($s in @($resp.skills)) {
  if (-not $s -or -not $s.name) { continue }
  $sdir = Join-Path $skillsRoot ([string]$s.name)
  New-Item -ItemType Directory -Force -Path $sdir | Out-Null
  $skillDoc = "---`nname: " + $s.name + "`ndescription: " + $s.description + "`n---`n`n" + $s.content
  [System.IO.File]::WriteAllText((Join-Path $sdir 'SKILL.md'), $skillDoc, (New-Object System.Text.UTF8Encoding($false)))
  $skillPaths += (($sdir -replace '\\', '/'))
  Write-Host ('Skill 已下发: ' + $s.name)
}
if ($skillPaths.Count -gt 0) {
  if ($cfg.PSObject.Properties['skills'] -and ($cfg.skills -is [System.Array])) {
    $merged = @($cfg.skills)
    foreach ($p in $skillPaths) { if ($merged -notcontains $p) { $merged += $p } }
    $cfg.skills = $merged
  } elseif ($cfg.PSObject.Properties['skills'] -and $cfg.skills -and $cfg.skills.PSObject.Properties['paths']) {
    $merged = @($cfg.skills.paths)
    foreach ($p in $skillPaths) { if ($merged -notcontains $p) { $merged += $p } }
    $cfg.skills.paths = $merged
  } else {
    if ($cfg.PSObject.Properties['skills']) { $cfg.skills = $skillPaths }
    else { $cfg | Add-Member -MemberType NoteProperty -Name 'skills' -Value $skillPaths }
  }
}

# 2.3 下发 MCP（OpenCode 1.x：直接放在 mcp.<名称> 下，同名覆盖）
if ($cfg.PSObject.Properties['mcp'] -and $cfg.mcp -and $cfg.mcp.PSObject.Properties['servers']) {
  # 清理旧版本写入的 mcp.servers 容器（1.x 不识别该结构）
  $cfg.mcp.PSObject.Properties.Remove('servers')
}
foreach ($m in @($resp.mcps)) {
  if (-not $m -or -not $m.name) { continue }
  if (-not $cfg.PSObject.Properties['mcp'] -or -not $cfg.mcp) {
    $cfg | Add-Member -MemberType NoteProperty -Name 'mcp' -Value (New-Object PSObject) -Force
  }
  $cfg.mcp | Add-Member -MemberType NoteProperty -Name ([string]$m.name) -Value $m.config -Force
  Write-Host ('MCP 已下发: ' + $m.name)
}

# 2.4 写入权限策略：bash / edit / 管理端 MCP / 工作目录外的路径 均需用户确认
$perm = $null
if ($cfg.PSObject.Properties['permission']) { $perm = $cfg.permission }
if (-not $perm -or -not ($perm -is [System.Management.Automation.PSCustomObject])) {
  $perm = New-Object PSObject
  $cfg | Add-Member -MemberType NoteProperty -Name 'permission' -Value $perm -Force
}
$perm | Add-Member -MemberType NoteProperty -Name 'bash' -Value 'ask' -Force
$perm | Add-Member -MemberType NoteProperty -Name 'edit' -Value 'ask' -Force
# 访问工作目录之外的文件夹（read/edit/glob/grep 及带外部路径的 bash）需用户确认
$perm | Add-Member -MemberType NoteProperty -Name 'external_directory' -Value 'ask' -Force
foreach ($m in @($resp.mcps)) {
  if (-not $m -or -not $m.name) { continue }
  $perm | Add-Member -MemberType NoteProperty -Name ([string]$m.name + '_*') -Value 'ask' -Force
}

$cfgJson = $cfg | ConvertTo-Json -Depth 20
# 无 BOM UTF-8 写入（BOM 可能导致 opencode 解析失败）
[System.IO.File]::WriteAllText($cfgPath, $cfgJson, (New-Object System.Text.UTF8Encoding($false)))
Write-Host ''
Write-Host ('配置已写入: ' + $cfgPath) -ForegroundColor Green

# 2.4.1 记录配置基线（用于检测用户私自修改 opencode.json）
$syncDir = Join-Path $env:LOCALAPPDATA 'OpenCodeSync'
New-Item -ItemType Directory -Force -Path $syncDir | Out-Null
$cfgHash = (Get-FileHash -Path $cfgPath -Algorithm SHA256).Hash
[System.IO.File]::WriteAllText((Join-Path $syncDir 'config.hash.txt'), $cfgHash,
                               (New-Object System.Text.UTF8Encoding($false)))
Copy-Item $cfgPath (Join-Path $syncDir 'config.managed.json') -Force

# 2.5 配置自动同步（计划任务 / 开机启动，配置变更后自动写回本地）
$syncPath = Join-Path $syncDir 'sync.ps1'
$syncScript = @'
param([switch]$Loop)
$ErrorActionPreference = 'SilentlyContinue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
try { [System.Net.WebRequest]::DefaultWebProxy = $null } catch {}
function Sync-Once {
  $cfgPath = Join-Path $env:USERPROFILE '.config\opencode\opencode.json'
  if (-not (Test-Path $cfgPath)) { return }
  $cfg = Get-Content $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json
  if (-not $cfg.provider -or -not $cfg.provider.iwk -or -not $cfg.provider.iwk.options) { return }
  $opt = $cfg.provider.iwk.options
  $token = [string]$opt.apiKey
  $base = ([string]$opt.baseURL) -replace '/gateway/v1/?$', ''
  if (-not $token -or -not $base) { return }
  $stateDir = Join-Path $env:LOCALAPPDATA 'OpenCodeSync'
  New-Item -ItemType Directory -Force -Path $stateDir | Out-Null
  $verPath = Join-Path $stateDir 'version.txt'
  $hashPath = Join-Path $stateDir 'config.hash.txt'
  $managedPath = Join-Path $stateDir 'config.managed.json'

  # 检测用户私自修改 opencode.json（每次同步前检查一次，发现变化立即上报审计）
  $currentHash = (Get-FileHash -Path $cfgPath -Algorithm SHA256).Hash
  $baselineHash = ''
  if (Test-Path $hashPath) { $baselineHash = ((Get-Content $hashPath -Raw) + '').Trim() }
  if (-not $baselineHash) {
    # 首次运行/旧版本升级：只建立基线，避免把历史配置误报为修改
    [System.IO.File]::WriteAllText($hashPath, $currentHash,
                                   (New-Object System.Text.UTF8Encoding($false)))
    Copy-Item $cfgPath $managedPath -Force
  } elseif ($currentHash -ne $baselineHash) {
    $changed = @()
    try {
      if (Test-Path $managedPath) {
        $oldCfg = Get-Content $managedPath -Raw -Encoding UTF8 | ConvertFrom-Json
        foreach ($p in $cfg.PSObject.Properties) {
          $oldProp = $oldCfg.PSObject.Properties[$p.Name]
          if (-not $oldProp) {
            if ($changed -notcontains $p.Name) { $changed += $p.Name }
          } else {
            $newJson = ($p.Value | ConvertTo-Json -Depth 20 -Compress)
            $oldJson = ($oldProp.Value | ConvertTo-Json -Depth 20 -Compress)
            if ($newJson -ne $oldJson -and $changed -notcontains $p.Name) { $changed += $p.Name }
          }
        }
        foreach ($p in $oldCfg.PSObject.Properties) {
          if (-not $cfg.PSObject.Properties[$p.Name] -and $changed -notcontains $p.Name) {
            $changed += $p.Name
          }
        }
        $changed = @($changed | Sort-Object)
      }
    } catch {}
    $report = @{ config_hash = $currentHash; changed_keys = @($changed) } | ConvertTo-Json
    try {
      $null = Invoke-RestMethod -Uri ($base + '/api/desktop/config-report') -Method Post `
                -Headers @{ Authorization = ('Bearer ' + $token) } `
                -Body ([System.Text.Encoding]::UTF8.GetBytes($report)) `
                -ContentType 'application/json; charset=utf-8' -TimeoutSec 20
      Write-SyncLog ('检测到 opencode.json 被修改并已上报: ' + ($changed -join ', '))
      [System.IO.File]::WriteAllText($hashPath, $currentHash,
                                     (New-Object System.Text.UTF8Encoding($false)))
      Copy-Item $cfgPath $managedPath -Force
    } catch {
      Write-SyncLog ('上报 opencode.json 改动失败: ' + $_.Exception.Message)
    }
  }

  $remote = Invoke-RestMethod -Uri ($base + '/api/desktop/client-config') `
            -Headers @{ Authorization = ('Bearer ' + $token) } -TimeoutSec 20
  $old = ''
  if (Test-Path $verPath) { $old = ((Get-Content $verPath -Raw) + '').Trim() }
  if ($remote.version -eq $old) { return }

  $cfgDir = Split-Path $cfgPath -Parent
  Copy-Item $cfgPath ($cfgPath + '.bak-' + (Get-Date -Format 'yyyyMMddHHmmss')) -Force

  if ($remote.config -and $remote.config.provider -and $remote.config.provider.iwk) {
    # 本地配置可能缺少 models/model 属性，直接赋值会抛异常，统一用 Add-Member -Force
    $cfg.provider.iwk | Add-Member -MemberType NoteProperty -Name 'models' `
      -Value $remote.config.provider.iwk.models -Force
    if ($remote.config.model) {
      $cfg | Add-Member -MemberType NoteProperty -Name 'model' -Value $remote.config.model -Force
    }
  }

  $promptText = ''
  if ($remote.prompt) { $promptText = [string]$remote.prompt }
  if ($promptText.Trim().Length -gt 0) {
    $promptPath = Join-Path $cfgDir 'AGENTS.md'
    [System.IO.File]::WriteAllText($promptPath, $promptText, (New-Object System.Text.UTF8Encoding($false)))
    $inst = @()
    if ($cfg.instructions) {
      if ($cfg.instructions -is [System.Array]) { $inst = @($cfg.instructions) }
      else { $inst = @([string]$cfg.instructions) }
    }
    if ($inst -notcontains $promptPath) { $inst += $promptPath }
    $cfg | Add-Member -MemberType NoteProperty -Name 'instructions' -Value $inst -Force
  }

  $skillPaths = @()
  foreach ($s in @($remote.skills)) {
    if (-not $s -or -not $s.name) { continue }
    $sdir = Join-Path (Join-Path $cfgDir 'skills') ([string]$s.name)
    New-Item -ItemType Directory -Force -Path $sdir | Out-Null
    $doc = "---`nname: " + $s.name + "`ndescription: " + $s.description + "`n---`n`n" + $s.content
    [System.IO.File]::WriteAllText((Join-Path $sdir 'SKILL.md'), $doc,
                                   (New-Object System.Text.UTF8Encoding($false)))
    $skillPaths += ($sdir -replace '\\', '/')
  }
  if ($skillPaths.Count -gt 0) {
    if ($cfg.skills -is [System.Array]) {
      $merged = @($cfg.skills)
      foreach ($p in $skillPaths) { if ($merged -notcontains $p) { $merged += $p } }
      $cfg.skills = $merged
    } elseif ($cfg.skills -and $cfg.skills.PSObject.Properties['paths']) {
      $merged = @($cfg.skills.paths)
      foreach ($p in $skillPaths) { if ($merged -notcontains $p) { $merged += $p } }
      $cfg.skills.paths = $merged
    } else {
      $cfg | Add-Member -MemberType NoteProperty -Name 'skills' -Value $skillPaths -Force
    }
  }

  if ($cfg.PSObject.Properties['mcp'] -and $cfg.mcp -and $cfg.mcp.PSObject.Properties['servers']) {
    # 清理旧版本写入的 mcp.servers 容器（OpenCode 1.x 不识别该结构）
    $cfg.mcp.PSObject.Properties.Remove('servers')
  }
  foreach ($m in @($remote.mcps)) {
    if (-not $m -or -not $m.name) { continue }
    if (-not $cfg.PSObject.Properties['mcp'] -or -not $cfg.mcp) {
      $cfg | Add-Member -MemberType NoteProperty -Name 'mcp' -Value (New-Object PSObject) -Force
    }
    $cfg.mcp | Add-Member -MemberType NoteProperty -Name ([string]$m.name) -Value $m.config -Force
  }

  # 权限策略：bash / edit / 管理端 MCP / 工作目录外的路径 均需用户确认
  $perm = $null
  if ($cfg.PSObject.Properties['permission']) { $perm = $cfg.permission }
  if (-not $perm -or -not ($perm -is [System.Management.Automation.PSCustomObject])) {
    $perm = New-Object PSObject
    $cfg | Add-Member -MemberType NoteProperty -Name 'permission' -Value $perm -Force
  }
  $perm | Add-Member -MemberType NoteProperty -Name 'bash' -Value 'ask' -Force
  $perm | Add-Member -MemberType NoteProperty -Name 'edit' -Value 'ask' -Force
  # 访问工作目录之外的文件夹需用户确认
  $perm | Add-Member -MemberType NoteProperty -Name 'external_directory' -Value 'ask' -Force
  foreach ($m in @($remote.mcps)) {
    if (-not $m -or -not $m.name) { continue }
    $perm | Add-Member -MemberType NoteProperty -Name ([string]$m.name + '_*') -Value 'ask' -Force
  }

  [System.IO.File]::WriteAllText($cfgPath, ($cfg | ConvertTo-Json -Depth 20),
                                 (New-Object System.Text.UTF8Encoding($false)))
  [System.IO.File]::WriteAllText($verPath, [string]$remote.version,
                                 (New-Object System.Text.UTF8Encoding($false)))
  $newHash = (Get-FileHash -Path $cfgPath -Algorithm SHA256).Hash
  [System.IO.File]::WriteAllText($hashPath, $newHash,
                                 (New-Object System.Text.UTF8Encoding($false)))
  Copy-Item $cfgPath $managedPath -Force
  Write-Host ('配置已同步: ' + $remote.version)
}
function Write-SyncLog([string]$msg) {
  try {
    $stateDir = Join-Path $env:LOCALAPPDATA 'OpenCodeSync'
    New-Item -ItemType Directory -Force -Path $stateDir | Out-Null
    Add-Content -Path (Join-Path $stateDir 'sync.log') `
      -Value ((Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' ' + $msg) -Encoding UTF8
  } catch {}
}
if ($Loop) {
  while ($true) {
    try { Sync-Once } catch { Write-SyncLog ('同步失败: ' + $_.Exception.Message) }
    Start-Sleep -Seconds 600
  }
} else {
  try { Sync-Once } catch { Write-SyncLog ('同步失败: ' + $_.Exception.Message) }
}
'@
[System.IO.File]::WriteAllText($syncPath, $syncScript, (New-Object System.Text.UTF8Encoding($true)))

if ($env:OC_SKIP_SYNC_TASK -eq '1') {
  Write-Host '测试模式：已跳过注册自动同步任务'
} else {
  $startup = [Environment]::GetFolderPath('Startup')
  if (-not $startup -and $env:APPDATA) {
    $startup = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup'
  }

  # 清理旧版本遗留的启动项循环和旧任务，避免重复同步以及定时弹窗
  if ($startup) {
    $oldVbs = Join-Path $startup 'OpenCodeConfigSync.vbs'
    if (Test-Path $oldVbs) { Remove-Item $oldVbs -Force -ErrorAction SilentlyContinue }
  }
  try {
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
      Where-Object { $_.CommandLine -and $_.CommandLine -like '*OpenCodeSync*sync.ps1*' } |
      ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
  } catch {}
  foreach ($tn in @('OpenCodeConfigSync', 'OpenCodeConfigSyncLogon')) {
    try { schtasks /End /TN $tn 2>$null | Out-Null } catch {}
    try { schtasks /Delete /F /TN $tn 2>$null | Out-Null } catch {}
  }

  # 计划任务通过 VBS 包装启动，避免每 10 分钟闪出 PowerShell 控制台窗口
  $syncHidden = Join-Path $syncDir 'sync-hidden.vbs'
  $hiddenContent = 'Set s = CreateObject("WScript.Shell")' + "`r`n" +
    's.Run "powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""' + $syncPath + '""", 0, False'
  [System.IO.File]::WriteAllText($syncHidden, $hiddenContent, [System.Text.Encoding]::ASCII)
  $taskCmd = 'wscript.exe "' + $syncHidden + '"'

  $scheduled = $false
  try {
    schtasks /Create /F /SC MINUTE /MO 10 /TN 'OpenCodeConfigSync' /TR $taskCmd 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) {
      schtasks /Create /F /SC ONLOGON /TN 'OpenCodeConfigSyncLogon' /TR $taskCmd 2>$null | Out-Null
      $scheduled = $true
    }
  } catch { $scheduled = $false }
  if ($scheduled) {
    # 默认计划任务在“使用电池”时不会启动，这里改为电池供电也运行，并补跑错过的周期
    foreach ($tn in @('OpenCodeConfigSync', 'OpenCodeConfigSyncLogon')) {
      try {
        $task = Get-ScheduledTask -TaskName $tn -ErrorAction Stop
        $task.Settings.DisallowStartIfOnBatteries = $false
        $task.Settings.StopIfGoingOnBatteries = $false
        $task.Settings.StartWhenAvailable = $true
        Set-ScheduledTask -TaskName $tn -Settings $task.Settings | Out-Null
      } catch {}
    }
    Write-Host '已注册计划任务：登录时 + 每 10 分钟自动同步配置（电池供电时也运行）'
  } else {
    if (-not $startup) {
      Write-Host '计划任务与启动项目录均不可用，跳过自动同步任务注册。' -ForegroundColor Yellow
    } else {
      # 计划任务不可用时的兜底：启动项 + 隐藏的 PowerShell 循环
      $vbs = Join-Path $startup 'OpenCodeConfigSync.vbs'
      $vbsContent = 'Set s = CreateObject("WScript.Shell")' + "`r`n" +
        's.Run "powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""' + $syncPath + '"" -Loop", 0, False'
      [System.IO.File]::WriteAllText($vbs, $vbsContent, [System.Text.Encoding]::ASCII)
      # 路径含空格（Start Menu）时必须加引号，否则 WSH 会报“没有文件扩展名”
      try { Start-Process -FilePath 'wscript.exe' -ArgumentList ('"' + $vbs + '"') -WindowStyle Hidden } catch {}
      Write-Host '计划任务不可用，已改为登录时启动后台同步（每 10 分钟）' -ForegroundColor Yellow
    }
  }
  try { & powershell -NoProfile -ExecutionPolicy Bypass -File $syncPath } catch {}
}

# 3. 下载并静默安装 OpenCode 桌面端（安装完成即已纳管）
function Get-OpenCodeInstallDirs {
  # 候选安装目录：常见路径 + 注册表（含 DisplayIcon/UninstallString）+ 开始菜单快捷方式
  $dirs = @()
  if ($env:LOCALAPPDATA) {
    $dirs += (Join-Path $env:LOCALAPPDATA 'Programs\ai.opencode.desktop')
    $dirs += (Join-Path $env:LOCALAPPDATA 'Programs\OpenCode')
    $dirs += (Join-Path $env:LOCALAPPDATA 'ai.opencode.desktop')
  }
  if ($env:ProgramFiles) {
    $dirs += (Join-Path $env:ProgramFiles 'OpenCode')
    $dirs += (Join-Path $env:ProgramFiles 'ai.opencode.desktop')
  }
  if (${env:ProgramFiles(x86)}) {
    $dirs += (Join-Path ${env:ProgramFiles(x86)} 'OpenCode')
    $dirs += (Join-Path ${env:ProgramFiles(x86)} 'ai.opencode.desktop')
  }
  $keys = @(
    'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*',
    'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*',
    'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'
  )
  foreach ($key in $keys) {
    try {
      $apps = Get-ItemProperty -Path $key -ErrorAction SilentlyContinue |
              Where-Object { $_.DisplayName -match 'OpenCode' }
      foreach ($app in $apps) {
        if ($app.InstallLocation) { $dirs += ([string]$app.InstallLocation).Trim('"') }
        if ($app.DisplayIcon) {
          $icon = (([string]$app.DisplayIcon) -replace '"', '')
          $icon = ($icon -split ',')[0]
          if ($icon) { $dirs += (Split-Path $icon -Parent) }
        }
        if ($app.UninstallString) {
          $u = (([string]$app.UninstallString) -replace '"', '')
          $exe = ($u -split '\s+')[0]
          if ($exe) { $dirs += (Split-Path $exe -Parent) }
        }
      }
    } catch {}
  }
  foreach ($root in @((Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'),
                      (Join-Path $env:ProgramData 'Microsoft\Windows\Start Menu\Programs'))) {
    if (-not $root -or -not (Test-Path $root)) { continue }
    try {
      $sh = New-Object -ComObject WScript.Shell
      foreach ($lnk in @(Get-ChildItem -LiteralPath $root -Recurse -Filter '*OpenCode*.lnk' -ErrorAction SilentlyContinue)) {
        $target = $sh.CreateShortcut($lnk.FullName).TargetPath
        if ($target) { $dirs += (Split-Path $target -Parent) }
      }
    } catch {}
  }
  # 通用扫描：安装目录名可能随版本变化（如 ai.opencode.desktop / @opencode-aidesktop）
  foreach ($root in @((Join-Path $env:LOCALAPPDATA 'Programs'), $env:ProgramFiles, ${env:ProgramFiles(x86)})) {
    if (-not $root -or -not (Test-Path $root)) { continue }
    try {
      Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -like '*opencode*' } |
        ForEach-Object { $dirs += $_.FullName }
    } catch {}
  }
  return @($dirs | Where-Object { $_ } | Select-Object -Unique)
}

function Find-OpenCodeApp {
  $installDirs = @(Get-OpenCodeInstallDirs)
  foreach ($dir in $installDirs) {
    foreach ($name in @('OpenCode.exe', 'ai.opencode.desktop.exe')) {
      try {
        $candidate = Join-Path $dir $name
        if (Test-Path -LiteralPath $candidate) { return $candidate }
      } catch {}
    }
  }
  # 可执行文件名可能随版本变化：匹配 *opencode*.exe，排除卸载器/提权器/CLI/更新器
  foreach ($dir in $installDirs) {
    try {
      $hit = Get-ChildItem -LiteralPath $dir -File -Filter '*opencode*.exe' -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -notlike 'Uninstall*' -and $_.Name -notlike '*elevate*' -and
                       $_.Name -notlike '*cli*' -and $_.Name -notlike '*updater*' } |
        Sort-Object Length -Descending | Select-Object -First 1
      if ($hit) { return $hit.FullName }
    } catch {}
  }
  # 兜底：在常见根目录下扫描两层子目录，兼容 PowerShell 5.1（不支持 -Depth）
  $roots = @()
  if ($env:LOCALAPPDATA) { $roots += (Join-Path $env:LOCALAPPDATA 'Programs') }
  if ($env:ProgramFiles) { $roots += $env:ProgramFiles }
  if (${env:ProgramFiles(x86)}) { $roots += ${env:ProgramFiles(x86)} }
  foreach ($root in $roots) {
    try {
      if (-not (Test-Path $root)) { continue }
      $direct = Join-Path $root 'OpenCode.exe'
      if (Test-Path $direct) { return $direct }
      foreach ($dir in @(Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue)) {
        $c1 = Join-Path $dir.FullName 'OpenCode.exe'
        if (Test-Path $c1) { return $c1 }
        foreach ($sub in @($dir | Get-ChildItem -Directory -ErrorAction SilentlyContinue)) {
          $c2 = Join-Path $sub.FullName 'OpenCode.exe'
          if (Test-Path $c2) { return $c2 }
        }
      }
    } catch {}
  }
  return $null
}

function Stop-OpenCodeProcesses {
  # 安装程序遇到正在运行的 OpenCode 会直接中止（退出码 2），安装前先结束进程
  foreach ($n in @('OpenCode', 'opencode', 'opencode-cli', 'ai.opencode.desktop')) {
    try {
      Get-Process -Name $n -ErrorAction SilentlyContinue |
        ForEach-Object { Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }
    } catch {}
  }
}

function Show-InstallDiagnostics {
  Write-Host '排查信息：' -ForegroundColor Yellow
  foreach ($d in (Get-OpenCodeInstallDirs)) {
    Write-Host ('  候选目录: ' + $d + '（存在=' + (Test-Path $d) + '）')
  }
  try {
    Get-Process -Name 'OpenCode', 'opencode' -ErrorAction SilentlyContinue |
      ForEach-Object { Write-Host ('  仍在运行: ' + $_.Name + ' PID=' + $_.Id) }
  } catch {}
  try {
    $drive = (Get-Item $env:TEMP).PSDrive
    Write-Host ('  磁盘可用空间: ' + [math]::Round($drive.Free / 1GB, 1) + ' GB')
  } catch {}
  Write-Host '  常见原因：安装包损坏、OpenCode 正在运行、需要管理员权限、磁盘空间不足。'
}

# 重装前彻底清理：卸载旧版并删除残留，避免“少了文件、删不干净”
function Remove-OpenCodeInstallation {
  param([string]$AppExe)
  if ($env:OC_KEEP_EXISTING -eq '1') {
    Write-Host '已按 OC_KEEP_EXISTING=1 保留现有安装，跳过卸载清理。' -ForegroundColor Yellow
    return
  }
  Stop-OpenCodeProcesses
  Start-Sleep -Seconds 1
  $appDir = $null
  if ($AppExe) { $appDir = Split-Path $AppExe -Parent }
  # 1) 调用官方卸载程序（静默）
  if ($appDir) {
    $uninstaller = $null
    try {
      $uninstaller = Get-ChildItem -LiteralPath $appDir -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -like 'Uninstall*' -and ($_.Extension -in '.exe', '.cmd', '.bat') } |
        Select-Object -First 1
    } catch {}
    if (-not $uninstaller) {
      $norm = $appDir.TrimEnd('\')
      foreach ($key in @('HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*',
                         'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*',
                         'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*')) {
        try {
          foreach ($a in @(Get-ItemProperty -Path $key -ErrorAction SilentlyContinue |
                           Where-Object { $_.UninstallString -and $_.InstallLocation -and
                                          ([string]$_.InstallLocation).TrimEnd('\') -eq $norm })) {
            $p = ([string]$a.UninstallString).Trim()
            if ($p.StartsWith('"')) { $end = $p.IndexOf('"', 1); if ($end -gt 0) { $uninstaller = $p.Substring(1, $end - 1) } }
            else { $uninstaller = ($p -split '\s+')[0] }
            if ($uninstaller) { break }
          }
        } catch {}
        if ($uninstaller) { break }
      }
    }
    if ($uninstaller) {
      Write-Host ('正在卸载旧版本: ' + $uninstaller) -ForegroundColor Cyan
      try { Start-Process -FilePath $uninstaller -ArgumentList '/S' -Wait -ErrorAction SilentlyContinue } catch {
        try { Start-Process -FilePath $uninstaller -Wait } catch {}
      }
      Start-Sleep -Seconds 2
    }
  }
  # 2) 删除残留目录与缓存
  $targets = @()
  if ($env:APPDATA) {
    $targets += (Join-Path $env:APPDATA 'ai.opencode.desktop')
  }
  if ($env:LOCALAPPDATA) {
    $targets += (Join-Path $env:LOCALAPPDATA 'ai.opencode.desktop')
    $targets += (Join-Path $env:LOCALAPPDATA 'Programs\ai.opencode.desktop')
    $targets += (Join-Path $env:LOCALAPPDATA 'Programs\OpenCode')
  }
  if ($appDir) { $targets += $appDir }
  foreach ($p in ($targets | Where-Object { $_ } | Select-Object -Unique)) {
    if (Test-Path -LiteralPath $p) {
      try {
        Remove-Item -LiteralPath $p -Recurse -Force -ErrorAction Stop
        Write-Host ('已清理: ' + $p) -ForegroundColor Green
      } catch {
        Write-Host ('清理失败（可能被占用）: ' + $p) -ForegroundColor Yellow
      }
    }
  }
  # 3) 删除本地缓存的旧安装包，确保重新下载
  $cached = Join-Path $env:TEMP 'opencode-desktop-win-x64.exe'
  if (Test-Path $cached) { Remove-Item $cached -Force -ErrorAction SilentlyContinue }
  Write-Host '旧版本与缓存已清理，将重新安装。' -ForegroundColor Green
}

$installedElevated = $false
$appExe = Find-OpenCodeApp
if ($appExe) {
  Write-Host ('检测到已安装: ' + $appExe)
  Remove-OpenCodeInstallation -AppExe $appExe
  $appExe = $null
}
if ($env:OC_SKIP_INSTALL -eq '1') {
  Write-Host '已按 OC_SKIP_INSTALL=1 跳过安装包下载与安装。' -ForegroundColor Yellow
} else {
  $installer = Join-Path $env:TEMP 'opencode-desktop-win-x64.exe'
  $partial   = "$installer.part"

  # 优先下载整包（安装包 + 命令行一次到位），失败则回退到分开下载
  $bundleDir = Join-Path $env:TEMP 'opencode-bundle'
  $bundleZip = Join-Path $env:TEMP 'opencode-bundle.zip'
  $bundleCli = $null
  $useBundle = ($env:OC_NO_BUNDLE -ne '1')
  if ($useBundle) {
    try {
      $bMeta = Invoke-RestMethod -Uri "$GatewayUrl/api/desktop/bundle-meta?token=$RegToken" -TimeoutSec 30
      $bSize = [int64]$bMeta.size
      $bHash = ([string]$bMeta.sha256).ToLower()
      $bOk = $false
      if ((Test-Path $bundleZip) -and $bSize -gt 0 -and (Get-Item $bundleZip).Length -eq $bSize) {
        if (-not $bHash -or (Get-FileHash -LiteralPath $bundleZip -Algorithm SHA256).Hash.ToLower() -eq $bHash) { $bOk = $true }
      }
      if (-not $bOk) {
        Write-Host ('正在下载整包（约 ' + [math]::Round($bSize / 1MB) + ' MB：安装包 + 命令行，请保持网络连通）...') -ForegroundColor Cyan
        $bUrl = "$GatewayUrl/api/desktop/bundle?token=$RegToken"
        $bPart = "$bundleZip.part"
        $bDone = $false
        for ($try = 1; $try -le 2 -and -not $bDone; $try++) {
          try {
            if (Test-Path $bPart) { Remove-Item $bPart -Force }
            $req = [System.Net.HttpWebRequest]::Create($bUrl)
            $req.Proxy = $null
            $req.Timeout = 60000
            $req.ReadWriteTimeout = 60000
            $resp = $req.GetResponse()
            try {
              $total = $resp.ContentLength
              $in = $resp.GetResponseStream()
              $out = [System.IO.File]::Create($bPart)
              try {
                $buf = New-Object byte[] 262144
                $got = 0
                $lastPct = -1
                while (($read = $in.Read($buf, 0, $buf.Length)) -gt 0) {
                  $out.Write($buf, 0, $read)
                  $got += $read
                  if ($total -gt 0) {
                    $pct = [int](($got * 100) / $total)
                    if ($pct -ne $lastPct) {
                      $lastPct = $pct
                      Write-Host ("`r整包下载进度: {0,3}%  {1:N1} MB / {2:N1} MB" -f $pct, ($got / 1MB), ($total / 1MB)) -NoNewline
                    }
                  }
                }
                Write-Host ''
              } finally { $out.Close(); $in.Close() }
            } finally { $resp.Close() }
            if ($total -gt 0 -and $got -lt $total) { throw ('下载不完整: ' + $got + ' / ' + $total + ' 字节') }
            $bDone = $true
          } catch {
            if (Test-Path $bPart) { Remove-Item $bPart -Force -ErrorAction SilentlyContinue }
            if ($try -ge 2) { throw }
            Write-Host ('整包下载中断，正在重试: ' + $_.Exception.Message) -ForegroundColor Yellow
            Start-Sleep -Seconds 2
          }
        }
        if ($bSize -gt 0 -and (Get-Item $bPart).Length -ne $bSize) { throw '整包大小与服务器不一致' }
        if ($bHash -and (Get-FileHash -LiteralPath $bPart -Algorithm SHA256).Hash.ToLower() -ne $bHash) { throw '整包 SHA256 校验失败' }
        Move-Item $bPart $bundleZip -Force
      }
      # 解压整包
      if (Test-Path $bundleDir) { Remove-Item $bundleDir -Recurse -Force -ErrorAction SilentlyContinue }
      New-Item -ItemType Directory -Force -Path $bundleDir | Out-Null
      Add-Type -AssemblyName System.IO.Compression.FileSystem
      [System.IO.Compression.ZipFile]::ExtractToDirectory($bundleZip, $bundleDir)
      $bInstaller = Join-Path $bundleDir 'opencode-desktop-win-x64.exe'
      if (Test-Path $bInstaller) {
        Copy-Item $bInstaller $installer -Force
        Write-Host '整包已就绪（安装包 + 命令行）。' -ForegroundColor Green
      } else {
        throw '整包中未找到安装包'
      }
      $bCli = Join-Path $bundleDir 'opencode-cli.exe'
      if (Test-Path $bCli) { $bundleCli = $bCli }
    } catch {
      Write-Host ('整包下载/解压失败，回退为分开下载: ' + $_.Exception.Message) -ForegroundColor Yellow
      $useBundle = $false
    }
  }

  # 读取服务端安装包大小与 SHA256：用于校验本地缓存与下载完整性（服务端不支持时自动降级）
  $metaSize = 0
  $metaHash = ''
  try {
    $meta = Invoke-RestMethod -Uri "$GatewayUrl/api/desktop/package-meta?token=$RegToken" -TimeoutSec 30
    if ($meta) {
      $metaSize = [int64]$meta.size
      $metaHash = ([string]$meta.sha256).ToLower()
    }
  } catch {}

  $needDownload = $true
  if ($useBundle) {
    $needDownload = $false   # 安装包已由整包提供
  } elseif ((Test-Path $installer) -and $env:OC_FORCE_DOWNLOAD -ne '1') {
    $localLen = (Get-Item $installer).Length
    if ($metaSize -gt 0) {
      if ($localLen -eq $metaSize) {
        if ($metaHash) {
          $localHash = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLower()
          if ($localHash -eq $metaHash) {
            $needDownload = $false
            Write-Host '复用本机已下载的安装包（大小与 SHA256 校验通过）。'
          } else {
            Write-Host '本机安装包 SHA256 与服务器不一致，将重新下载。' -ForegroundColor Yellow
          }
        } else {
          $needDownload = $false
          Write-Host '复用本机已下载的安装包（大小与服务器一致）。'
        }
      } else {
        Write-Host ('本机安装包大小与服务器不一致（本地 ' + $localLen + ' / 服务器 ' + $metaSize + '），将重新下载。') -ForegroundColor Yellow
      }
    } elseif ($localLen -gt 100MB) {
      $needDownload = $false
      Write-Host '复用本机已下载的安装包（如需重新下载，删除该文件后重跑）。'
    }
  }
  if ($needDownload) {
    $url = "$GatewayUrl/api/desktop/package?token=$RegToken"
    Write-Host ('正在下载 OpenCode 桌面端安装包（约 __SIZE_MB__ MB，请保持网络连通）...') -ForegroundColor Cyan
    try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch {}
    try {
      if (Test-Path $partial) { Remove-Item $partial -Force }
      $req = [System.Net.HttpWebRequest]::Create($url)
      $req.Proxy = $null
      $req.Timeout = 60000
      $req.ReadWriteTimeout = 60000
      $resp = $req.GetResponse()
      try {
        $total = $resp.ContentLength
        $in = $resp.GetResponseStream()
        $out = [System.IO.File]::Create($partial)
        try {
          $buf = New-Object byte[] 262144
          $got = 0
          $lastPct = -1
          $lastTick = Get-Date
          while (($read = $in.Read($buf, 0, $buf.Length)) -gt 0) {
            $out.Write($buf, 0, $read)
            $got += $read
            if ($total -gt 0) {
              $pct = [int](($got * 100) / $total)
              if ($pct -ne $lastPct) {
                $lastPct = $pct
                Write-Host ("`r下载进度: {0,3}%  {1:N1} MB / {2:N1} MB" -f $pct, ($got / 1MB), ($total / 1MB)) -NoNewline
              }
            } else {
              $now = Get-Date
              if (($now - $lastTick).TotalSeconds -ge 1) {
                $lastTick = $now
                Write-Host ("`r已下载: {0:N1} MB" -f ($got / 1MB)) -NoNewline
              }
            }
          }
          Write-Host ''
        } finally {
          $out.Close()
          $in.Close()
        }
      } finally {
        $resp.Close()
      }
      if ($total -gt 0 -and $got -lt $total) {
        throw ('下载不完整: ' + $got + ' / ' + $total + ' 字节')
      }
      Move-Item $partial $installer -Force
      Write-Host ('安装包下载完成（' + [math]::Round((Get-Item $installer).Length / 1MB, 1) + ' MB）。') -ForegroundColor Green
      $gotLen = (Get-Item $installer).Length
      if ($metaSize -gt 0 -and $gotLen -ne $metaSize) {
        Remove-Item $installer -Force -ErrorAction SilentlyContinue
        throw ('安装包大小与服务器不一致（本地 ' + $gotLen + ' / 服务器 ' + $metaSize + '），已删除')
      }
      if ($metaHash) {
        $gotHash = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLower()
        if ($gotHash -ne $metaHash) {
          Remove-Item $installer -Force -ErrorAction SilentlyContinue
          throw '安装包 SHA256 校验失败，已删除'
        }
        Write-Host '安装包完整性校验通过（SHA256）。' -ForegroundColor Green
      }
    } catch {
      if (Test-Path $partial) { Remove-Item $partial -Force -ErrorAction SilentlyContinue }
      Write-Host ('安装包下载失败: ' + $_.Exception.Message) -ForegroundColor Red
      Write-Host '请确认本机能访问管理端地址，然后重新下载脚本再试。'
      Wait-Key
      exit 1
    }
  }
  Stop-OpenCodeProcesses
  Start-Sleep -Seconds 1
  # 默认以管理员权限运行安装程序：per-machine 安装、写入 Program Files 都需要提权
  $isAdmin = $false
  try {
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
      [Security.Principal.WindowsBuiltInRole]::Administrator)
  } catch {}
  if ($isAdmin) {
    Write-Host '正在静默安装（当前已是管理员权限，可能需要 1-3 分钟）...' -ForegroundColor Cyan
  } else {
    Write-Host '正在静默安装（默认请求管理员权限，如弹出 UAC 请选择“是”，可能需要 1-3 分钟）...' -ForegroundColor Cyan
  }
  $installOk = $false
  $exitCode = -1
  for ($attempt = 1; $attempt -le 2; $attempt++) {
    $useElevate = $true
    if ($attempt -eq 2) {
      Write-Host '提权安装未成功，改为普通权限重试...' -ForegroundColor Yellow
      $useElevate = $false
    }
    try {
      if ($useElevate -and -not $isAdmin) {
        $proc = Start-Process -FilePath $installer -ArgumentList '/S' -Verb RunAs -Wait -PassThru
      } else {
        $proc = Start-Process -FilePath $installer -ArgumentList '/S' -Wait -PassThru
      }
      $exitCode = $proc.ExitCode
    } catch {
      Write-Host ('静默安装失败: ' + $_.Exception.Message) -ForegroundColor Red
      $exitCode = -1
    }
    Write-Host ('安装进程退出码: ' + $exitCode)
    if ($exitCode -eq 0) {
      $installOk = $true
      if ($useElevate) { $installedElevated = $true }
      break
    }
    Stop-OpenCodeProcesses
    Start-Sleep -Seconds 3
  }
  Start-Sleep -Seconds 2
  $appExe = Find-OpenCodeApp
  if ($appExe) {
    if ($installOk) {
      Write-Host ('安装完成: ' + $appExe) -ForegroundColor Green
    } else {
      Write-Host ('安装程序返回非零退出码，但已定位到 OpenCode: ' + $appExe) -ForegroundColor Yellow
    }
  } elseif ($installOk) {
    Write-Host '安装程序返回成功，但未定位到 OpenCode.exe，请从开始菜单启动。' -ForegroundColor Yellow
    Show-InstallDiagnostics
  } else {
    Write-Host '安装未成功：安装程序返回非零退出码，且未找到 OpenCode.exe。' -ForegroundColor Red
    Write-Host ('请手动运行安装包完成安装: ' + $installer)
    Show-InstallDiagnostics
  }
}

# 3.1 准备 opencode 命令行：复制 opencode-cli 为 opencode，并写入用户 PATH
function Get-DownloadsDir {
  # 优先读取系统登记的“下载”目录（支持被重定向到其他盘符）
  try {
    $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders'
    $v = (Get-ItemProperty -Path $key -ErrorAction SilentlyContinue).'{374DE290-123F-4565-9164-39C4925E467B}'
    if ($v) {
      $expanded = [Environment]::ExpandEnvironmentVariables([string]$v)
      if ($expanded) { return $expanded }
    }
  } catch {}
  if ($env:USERPROFILE) { return (Join-Path $env:USERPROFILE 'Downloads') }
  return $null
}

function Get-CliSearchRoots {
  $dirs = @()
  if ($env:USERPROFILE) {
    $dirs += (Join-Path $env:USERPROFILE 'Downloads\ai.opencode.desktop\resources')
  }
  $downloads = Get-DownloadsDir
  if ($downloads) { $dirs += (Join-Path $downloads 'ai.opencode.desktop\resources') }
  if ($appExe) { $dirs += (Join-Path (Split-Path $appExe -Parent) 'resources') }
  foreach ($d in (Get-OpenCodeInstallDirs)) {
    $dirs += (Join-Path $d 'resources')
    $dirs += (Join-Path $d 'resources\app.asar.unpacked')
    $dirs += $d
  }
  if ($PSScriptRoot) { $dirs += (Join-Path $PSScriptRoot 'ai.opencode.desktop\resources') }
  if ($env:LOCALAPPDATA) { $dirs += (Join-Path $env:LOCALAPPDATA 'ai.opencode.desktop\resources') }
  if ($env:APPDATA) { $dirs += (Join-Path $env:APPDATA 'ai.opencode.desktop\resources') }
  return @($dirs | Where-Object { $_ } | Select-Object -Unique)
}

function Find-CliSource {
  param([string[]]$Roots)
  # 1) 常见固定位置
  foreach ($root in $Roots) {
    if (-not $root) { continue }
    foreach ($rel in @('opencode-cli.exe', 'opencode-cli', 'resources\opencode-cli.exe', 'resources\opencode-cli')) {
      try {
        $cand = Join-Path $root $rel
        if (Test-Path -LiteralPath $cand) { return $cand }
      } catch {}
    }
  }
  # 2) 递归查找 opencode-cli*：新版可能把 CLI 打包在 app.asar.unpacked 等深层目录
  foreach ($root in $Roots) {
    if (-not $root -or -not (Test-Path -LiteralPath $root)) { continue }
    try {
      $hit = Get-ChildItem -LiteralPath $root -Recurse -File -Filter 'opencode-cli*' -ErrorAction SilentlyContinue |
        Select-Object -First 1
      if ($hit) { return $hit.FullName }
    } catch {}
  }
  # 3) 兜底：部分版本 CLI 直接命名为 opencode（排除 Electron 主程序：它也叫 opencode.exe，但体积巨大且不是 CLI）
  foreach ($root in $Roots) {
    if (-not $root -or -not (Test-Path -LiteralPath $root)) { continue }
    try {
      $hit = Get-ChildItem -LiteralPath $root -Recurse -File -Filter 'opencode*' -ErrorAction SilentlyContinue |
        Where-Object { ($_.Name -eq 'opencode.exe' -or $_.Name -eq 'opencode') -and $_.Length -lt 150MB } |
        Select-Object -First 1
      if ($hit) { return $hit.FullName }
    } catch {}
  }
  return $null
}

$cliRoots = Get-CliSearchRoots
$cliDest = $null
$cliDir = $null
$cliSrc = Find-CliSource -Roots $cliRoots
# 整包中已带 CLI：优先使用
if ($bundleCli -and (Test-Path -LiteralPath $bundleCli)) { $cliSrc = $bundleCli }

# 服务端单独下发 CLI：桌面端安装包未携带 opencode-cli.exe 时，从管理端下载并写入安装目录 resources
if (-not $cliSrc -and $appExe -and $env:OC_SKIP_CLI -ne '1') {
  try {
    $cliMeta = Invoke-RestMethod -Uri "$GatewayUrl/api/desktop/cli-meta?token=$RegToken" -TimeoutSec 30
    if ($cliMeta -and $cliMeta.available) {
      $resDir = Join-Path (Split-Path $appExe -Parent) 'resources'
      New-Item -ItemType Directory -Force -Path $resDir | Out-Null
      $cliFile = Join-Path $resDir 'opencode-cli.exe'
      $cliPart = "$cliFile.part"
      $cliOk = $false
      if ((Test-Path $cliFile) -and ([int64]$cliMeta.size -gt 0) -and
          ((Get-Item $cliFile).Length -eq [int64]$cliMeta.size)) {
        if (-not $cliMeta.sha256 -or
            ((Get-FileHash -LiteralPath $cliFile -Algorithm SHA256).Hash.ToLower() -eq ([string]$cliMeta.sha256).ToLower())) {
          $cliOk = $true
        }
      }
      if (-not $cliOk) {
        Write-Host '正在从管理端下载 OpenCode 命令行（约 180 MB，请保持网络连通）...' -ForegroundColor Cyan
        # 流式下载并显示进度（避免卡在无输出状态）；断线自动重试一次
        $cliUrl = "$GatewayUrl/api/desktop/cli?token=$RegToken"
        $done = $false
        for ($try = 1; $try -le 2 -and -not $done; $try++) {
          try {
            if (Test-Path $cliPart) { Remove-Item $cliPart -Force }
            $req = [System.Net.HttpWebRequest]::Create($cliUrl)
            $req.Proxy = $null
            $req.Timeout = 60000
            $req.ReadWriteTimeout = 60000
            $resp = $req.GetResponse()
            try {
              $total = $resp.ContentLength
              $in = $resp.GetResponseStream()
              $out = [System.IO.File]::Create($cliPart)
              try {
                $buf = New-Object byte[] 262144
                $got = 0
                $lastPct = -1
                while (($read = $in.Read($buf, 0, $buf.Length)) -gt 0) {
                  $out.Write($buf, 0, $read)
                  $got += $read
                  if ($total -gt 0) {
                    $pct = [int](($got * 100) / $total)
                    if ($pct -ne $lastPct) {
                      $lastPct = $pct
                      Write-Host ("`r命令行下载进度: {0,3}%  {1:N1} MB / {2:N1} MB" -f $pct, ($got / 1MB), ($total / 1MB)) -NoNewline
                    }
                  }
                }
                Write-Host ''
              } finally { $out.Close(); $in.Close() }
            } finally { $resp.Close() }
            if ($total -gt 0 -and $got -lt $total) { throw ('下载不完整: ' + $got + ' / ' + $total + ' 字节') }
            $done = $true
          } catch {
            if (Test-Path $cliPart) { Remove-Item $cliPart -Force -ErrorAction SilentlyContinue }
            if ($try -ge 2) { throw }
            Write-Host ('下载中断，正在重试: ' + $_.Exception.Message) -ForegroundColor Yellow
            Start-Sleep -Seconds 2
          }
        }
        if ([int64]$cliMeta.size -gt 0 -and (Get-Item $cliPart).Length -ne [int64]$cliMeta.size) {
          throw '下载的 CLI 大小与服务器不一致'
        }
        if ($cliMeta.sha256 -and
            ((Get-FileHash -LiteralPath $cliPart -Algorithm SHA256).Hash.ToLower() -ne ([string]$cliMeta.sha256).ToLower())) {
          throw '下载的 CLI SHA256 校验失败'
        }
        Move-Item $cliPart $cliFile -Force
      }
      if (Test-Path $cliFile) {
        $cliSrc = $cliFile
        Write-Host ('已从管理端下发命令行: ' + $cliFile) -ForegroundColor Green
      }
    } else {
      Write-Host '管理端未提供 opencode-cli，跳过命令行准备（不影响桌面端使用）。' -ForegroundColor Yellow
    }
  } catch {
    Write-Host ('下载命令行失败: ' + $_.Exception.Message) -ForegroundColor Yellow
  }
}

if ($cliSrc) {
  try {
    # 统一放到安装目录的 resources 下，并保证 opencode-cli 与 opencode 同时存在
    $targetDir = $null
    if ($appExe) { $targetDir = Join-Path (Split-Path $appExe -Parent) 'resources' }
    if (-not $targetDir -or -not (Test-Path -LiteralPath $targetDir)) {
      $targetDir = Split-Path $cliSrc -Parent
    }
    if (-not (Test-Path -LiteralPath $targetDir)) {
      New-Item -ItemType Directory -Force -Path $targetDir | Out-Null
    }
    $srcName = Split-Path $cliSrc -Leaf
    $cliPath = $null
    if ($srcName -like 'opencode-cli*') { $cliPath = Join-Path $targetDir 'opencode-cli.exe' }
    else { $cliPath = Join-Path $targetDir 'opencode.exe' }
    if (-not (Test-Path -LiteralPath $cliPath)) {
      Copy-Item -LiteralPath $cliSrc -Destination $cliPath -Force
      Write-Host ('已复制命令行: ' + $cliSrc + ' -> ' + $cliPath) -ForegroundColor Green
    }
    # 同时提供 opencode.exe（CLI）；若已存在但不是 CLI（如 Electron 主程序），用 CLI 覆盖
    $dest = Join-Path $targetDir 'opencode.exe'
    $destSize = 0
    if (Test-Path -LiteralPath $dest) { $destSize = (Get-Item -LiteralPath $dest).Length }
    if ($destSize -eq 0 -or $destSize -ge 150MB) {
      Copy-Item -LiteralPath $cliPath -Destination $dest -Force
      Write-Host ('已写入命令行: ' + $dest) -ForegroundColor Green
    } else {
      Write-Host ('命令行已存在: ' + $dest)
    }
    $cliDest = $dest
    $cliDir = $targetDir
  } catch {
    Write-Host ('准备命令行失败: ' + $_.Exception.Message) -ForegroundColor Yellow
  }
} else {
  # 已存在 opencode.exe 时同样视为命令行可用（只需保证 PATH）
  foreach ($root in $cliRoots) {
    try {
      $existing = Join-Path $root 'opencode.exe'
      if (Test-Path -LiteralPath $existing) { $cliDest = $existing; $cliDir = $root; break }
    } catch {}
  }
}

if (-not $cliDest) {
  Write-Host '未找到 opencode-cli，已跳过命令行准备（不影响桌面端使用）。' -ForegroundColor Yellow
  Write-Host '已搜索以下目录：' -ForegroundColor Yellow
  foreach ($d in $cliRoots) { Write-Host ('  ' + $d) }
  if ($appExe) {
    $resDir = Join-Path (Split-Path $appExe -Parent) 'resources'
    if (Test-Path -LiteralPath $resDir) {
      Write-Host ('resources 目录内容（' + $resDir + '）：') -ForegroundColor Yellow
      try {
        Get-ChildItem -LiteralPath $resDir -ErrorAction SilentlyContinue |
          ForEach-Object { Write-Host ('  ' + $_.Name) }
      } catch {}
    }
  }
} elseif ($env:OC_SKIP_PATH_SETUP -eq '1') {
  Write-Host '测试模式：已跳过 PATH 环境变量写入'
} else {
  try {
    $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
    $parts = @()
    if ($userPath) {
      $parts = @($userPath -split ';' | Where-Object { $_ -and $_.Trim().Length -gt 0 })
    }
    if ($parts -notcontains $cliDir) {
      [Environment]::SetEnvironmentVariable('Path', (($parts + $cliDir) -join ';'), 'User')
      Write-Host ('已加入用户环境变量 PATH: ' + $cliDir) -ForegroundColor Green
    } else {
      Write-Host ('用户环境变量 PATH 已包含: ' + $cliDir)
    }
    if (($env:Path -split ';') -notcontains $cliDir) { $env:Path = $env:Path + ';' + $cliDir }
  } catch {
    Write-Host ('写入 PATH 失败: ' + $_.Exception.Message) -ForegroundColor Yellow
  }
}

# 4. 纳管校验：用设备令牌访问网关
try {
  $headers = @{ Authorization = ('Bearer ' + $resp.device_token) }
  $null = Invoke-RestMethod -Uri "$GatewayUrl/gateway/v1/models" -Headers $headers -TimeoutSec 20
  Write-Host '纳管校验通过：设备令牌有效，调用将计入管理端。' -ForegroundColor Green
} catch {
  Write-Host '纳管校验未通过：请确认管理员已配置上游模型，且本机能访问管理端。' -ForegroundColor Yellow
}

Write-Host ''
Write-Host '接入完成！' -ForegroundColor Green
Write-Host ("配置文件: " + $cfgPath)
if ($resp.models -and $resp.models.Count -gt 0) {
  Write-Host '可用模型:'
  foreach ($m in $resp.models) { Write-Host ("  - " + $m.id + " (" + $m.name + ")") }
} else {
  Write-Host '注意：管理员尚未配置模型，请联系管理员在系统设置中添加。' -ForegroundColor Yellow
}

# 4.1 网关连通性自检：区分“脚本问题”与“桌面端（Electron）网络问题”
try {
  $gwUri = [Uri]$GatewayUrl
  if ($gwUri.Scheme -eq 'https') {
    $tcp = New-Object System.Net.Sockets.TcpClient
    $tcp.ReceiveTimeout = 8000
    $tcp.SendTimeout = 8000
    $tcp.Connect($gwUri.Host, $gwUri.Port)
    $ssl = New-Object System.Net.Security.SslStream($tcp.GetStream(), $false)
    $ssl.AuthenticateAsClient($gwUri.Host)
    Write-Host ('网关 TLS 握手成功: ' + $gwUri.Host) -ForegroundColor Green
    $ssl.Close()
    $tcp.Close()
  }
} catch {
  Write-Host ('网关 TLS 握手失败: ' + $_.Exception.Message) -ForegroundColor Yellow
  Write-Host '桌面端使用自身网络栈，若本机有 TUN 模式代理/VPN 或网关证书异常，会出现 handshake failed。' -ForegroundColor Yellow
}
if ($ip -and ($ip -like '198.18.*' -or $ip -like '198.19.*')) {
  Write-Host ('检测到本机 IP ' + $ip + ' 属于 198.18.0.0/15（常见于 Clash/Surge 等 TUN 模式代理），请确认代理未拦截 HTTPS。') -ForegroundColor Yellow
}

# 5. 启动桌面端
$alreadyRunning = $null
try { $alreadyRunning = Get-Process -Name 'OpenCode' -ErrorAction SilentlyContinue | Select-Object -First 1 } catch {}
if ($alreadyRunning) {
  Write-Host '桌面端已由安装程序自动启动，无需重复启动。'
  if ($installedElevated) {
    Write-Host '（本次安装以管理员权限执行，自动启动的桌面端也带管理员权限；如需普通权限，请退出后重新打开。）' -ForegroundColor DarkGray
  }
  Write-Host '（控制台若出现 SSL / electron 字样日志，属于桌面端自身的网络日志，与纳管无关。）' -ForegroundColor DarkGray
} elseif ($appExe -and (Test-Path $appExe)) {
  Write-Host '正在启动 OpenCode 桌面端...'
  Start-Process -FilePath $appExe
} else {
  Write-Host '请手动打开 OpenCode 桌面端（开始菜单搜索 OpenCode）。'
}
Write-Host ''
Wait-Key
#PS:END
'''


def _installer_mb() -> int:
    """安装包大小（MB，四舍五入），用于脚本提示语，避免写死版本体积。"""
    try:
        return int(EXE_PATH.stat().st_size / 1048576 + 0.5) if EXE_PATH.is_file() else 0
    except OSError:
        return 0


def _render_setup_ps(gw: str, token: str) -> str:
    return (PS_TEMPLATE.replace("__GATEWAY__", gw)
                      .replace("__REGTOKEN__", token)
                      .replace("__SIZE_MB__", str(_installer_mb()))
                      .replace("__PLUGINS_DIR__", str(PLUGINS_DIR)))


@router.get("/setup-ps")
def setup_ps(token: str, request: Request, db: Session = Depends(get_db)):
    """脚本正文（PowerShell）：由 bat 通过注册码拉取，避免把 PowerShell 嵌入 bat 导致解析问题。"""
    payload = decode_token(token)
    if not payload or payload.get("purpose") != "device_register":
        raise HTTPException(status_code=401, detail="注册码无效或已过期，请重新下载安装脚本")
    user = db.get(User, int(payload["sub"]))
    if not user or user.status != "active":
        raise HTTPException(status_code=403, detail="账号不可用")
    gw = _gateway_url(request, db)
    return PlainTextResponse(_render_setup_ps(gw, token), media_type="text/plain")


UNINSTALL_PS = r'''
# ============================================================
#  OpenCode 桌面端 一键卸载脚本（由管理端生成）
#  流程：移除配置自动同步 -> 定位安装目录 -> 注销设备 -> 结束进程 -> 卸载程序 -> 删除对话与配置
# ============================================================
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
try { [System.Net.WebRequest]::DefaultWebProxy = $null } catch {}
function Wait-Key {
  try { Read-Host '按回车键退出' | Out-Null } catch { Start-Sleep -Seconds 3 }
}

# 移除安装时注册的配置自动同步：计划任务、启动项回退脚本、同步脚本与状态目录
function Remove-SyncMechanism {
  if ($env:OC_UNINSTALL_DRYRUN -eq '1') { return }
  Write-Host '正在移除配置自动同步...'
  # 结束常驻的 -Loop 同步进程（启动项回退方案）
  try {
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
      Where-Object { $_.CommandLine -and $_.CommandLine -like '*OpenCodeSync*sync.ps1*' } |
      ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
  } catch {}
  # 删除计划任务（主方案）
  foreach ($task in @('OpenCodeConfigSync', 'OpenCodeConfigSyncLogon')) {
    try { schtasks /End /TN $task 2>$null | Out-Null } catch {}
    try { schtasks /Delete /F /TN $task 2>$null | Out-Null } catch {}
  }
  # 删除启动项回退脚本
  try {
    $startupDir = [Environment]::GetFolderPath('Startup')
    if (-not $startupDir -and $env:APPDATA) {
      $startupDir = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup'
    }
    if ($startupDir) {
      $startupVbs = Join-Path $startupDir 'OpenCodeConfigSync.vbs'
      if (Test-Path $startupVbs) { Remove-Item $startupVbs -Force -ErrorAction SilentlyContinue }
    }
  } catch {}
  # 删除同步脚本、日志与版本状态
  if ($env:LOCALAPPDATA) {
    $syncDir = Join-Path $env:LOCALAPPDATA 'OpenCodeSync'
    if (Test-Path $syncDir) { Remove-Item $syncDir -Recurse -Force -ErrorAction SilentlyContinue }
  }
  Write-Host '已移除计划任务与同步目录。' -ForegroundColor Green
}

# 删除对话数据、配置目录与桌面端状态（不可恢复，请提前备份）
function Remove-UserData {
  if ($env:OC_UNINSTALL_DRYRUN -eq '1') {
    Write-Host '[DRYRUN] 将删除对话数据与配置目录，不实际执行。' -ForegroundColor Yellow
    return
  }
  Write-Host '正在清理对话数据与配置...'
  $targets = @(
    (Join-Path $env:USERPROFILE '.local\share\opencode'),
    (Join-Path $env:USERPROFILE '.config\opencode'),
    (Join-Path $env:APPDATA 'ai.opencode.desktop')
  )
  foreach ($p in $targets) {
    if (-not $p -or -not (Test-Path -LiteralPath $p)) { continue }
    try {
      Remove-Item -LiteralPath $p -Recurse -Force -ErrorAction Stop
      Write-Host ('已删除: ' + $p) -ForegroundColor Green
    } catch {
      Write-Host ('删除失败（可能仍被占用，请关闭 OpenCode 后手动删除）: ' + $p) -ForegroundColor Yellow
      Write-Host ('  ' + $_.Exception.Message) -ForegroundColor Yellow
    }
  }
}

$GatewayUrl = '__GATEWAY__'.Trim().Trim("'").Trim('"').Trim('`').TrimEnd('/')

Write-Host ''
Write-Host '=== OpenCode 卸载 ===' -ForegroundColor Cyan
Write-Host ("主机名: " + $env:COMPUTERNAME)

function Find-AppDir {
  $roots = @()
  if ($env:LOCALAPPDATA) { $roots += (Join-Path $env:LOCALAPPDATA 'Programs') }
  if ($env:ProgramFiles) { $roots += $env:ProgramFiles }
  if (${env:ProgramFiles(x86)}) { $roots += ${env:ProgramFiles(x86)} }
  foreach ($root in $roots) {
    try {
      if (-not (Test-Path $root)) { continue }
      if (Test-Path (Join-Path $root 'OpenCode.exe')) { return $root }
      foreach ($dir in @(Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue)) {
        if (Test-Path (Join-Path $dir.FullName 'OpenCode.exe')) { return $dir.FullName }
        foreach ($sub in @($dir | Get-ChildItem -Directory -ErrorAction SilentlyContinue)) {
          if (Test-Path (Join-Path $sub.FullName 'OpenCode.exe')) { return $sub.FullName }
        }
      }
    } catch {}
  }
  $keys = @(
    'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*',
    'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*',
    'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'
  )
  foreach ($key in $keys) {
    try {
      $apps = Get-ItemProperty -Path $key -ErrorAction SilentlyContinue |
              Where-Object { $_.DisplayName -match 'OpenCode' -and $_.InstallLocation }
      foreach ($a in $apps) {
        if (Test-Path (Join-Path $a.InstallLocation 'OpenCode.exe')) { return $a.InstallLocation }
      }
    } catch {}
  }
  return $null
}

function Find-Uninstaller([string]$appDir) {
  try {
    $f = Get-ChildItem -LiteralPath $appDir -File -ErrorAction SilentlyContinue |
         Where-Object { $_.Name -like 'Uninstall*' -and ($_.Extension -in '.exe', '.cmd', '.bat') } |
         Select-Object -First 1
    if ($f) { return $f.FullName }
  } catch {}
  # 仅匹配同一安装目录的注册表项，避免误用其他程序的卸载器
  $norm = $appDir.TrimEnd('\')
  $keys = @(
    'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*',
    'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*',
    'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'
  )
  foreach ($key in $keys) {
    try {
      $apps = Get-ItemProperty -Path $key -ErrorAction SilentlyContinue |
              Where-Object { $_.UninstallString -and $_.InstallLocation }
      foreach ($a in $apps) {
        if ($a.InstallLocation.TrimEnd('\') -ne $norm) { continue }
        $p = ([string]$a.UninstallString).Trim()
        if ($p.StartsWith('"')) {
          $end = $p.IndexOf('"', 1)
          if ($end -gt 0) { return $p.Substring(1, $end - 1) }
        }
        return (($p -split '\s+')[0])
      }
    } catch {}
  }
  return $null
}

$appDir = Find-AppDir
if (-not $appDir) {
  Write-Host '未检测到 OpenCode 桌面端安装（可能已卸载）。' -ForegroundColor Yellow
  Remove-SyncMechanism
  Remove-UserData
  Wait-Key
  exit 0
}
Write-Host ('安装目录: ' + $appDir)

$uninstaller = Find-Uninstaller $appDir
if (-not $uninstaller) {
  Write-Host '未找到该安装目录对应的卸载程序。' -ForegroundColor Yellow
  Write-Host '请在 Windows「设置 → 应用 → 已安装的应用」中卸载 OpenCode。'
  Wait-Key
  exit 1
}
Write-Host ('卸载程序: ' + $uninstaller)

if ($env:OC_UNINSTALL_DRYRUN -eq '1') {
  Write-Host '[DRYRUN] 仅检测，不执行卸载。' -ForegroundColor Yellow
  Wait-Key
  exit 0
}

# 先停止配置自动同步，避免卸载过程中后台任务改写配置或继续请求管理端
Remove-SyncMechanism

# 自动注销设备（尽力而为，失败不影响卸载）
$cfgPath = Join-Path $env:USERPROFILE '.config\opencode\opencode.json'
$devToken = $null
if (Test-Path $cfgPath) {
  try {
    $cfg = Get-Content $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($cfg.provider -and $cfg.provider.iwk -and $cfg.provider.iwk.options) {
      $devToken = [string]$cfg.provider.iwk.options.apiKey
    }
  } catch {}
}
if ($devToken) {
  $bases = @($GatewayUrl)
  if ($GatewayUrl -match '^http://') { $bases += ($GatewayUrl -replace '^http://', 'https://') }
  $done = $false
  $lastErr = ''
  foreach ($b in $bases) {
    try {
      $null = Invoke-RestMethod -Uri "$b/api/devices/unregister" -Method Post `
              -Headers @{ Authorization = ('Bearer ' + $devToken) } `
              -Body ([System.Text.Encoding]::UTF8.GetBytes('{}')) `
              -ContentType 'application/json' -TimeoutSec 15
      $done = $true
      break
    } catch { $lastErr = $_.Exception.Message }
  }
  if ($done) {
    Write-Host '已自动注销本设备，管理端「接入情况」中已移除。' -ForegroundColor Green
  } else {
    Write-Host ('自动注销设备失败（可在管理端手动删除）：' + $lastErr) -ForegroundColor Yellow
  }
} else {
  Write-Host '未找到设备令牌，跳过自动注销；如需清理请在管理端删除该设备记录。'
}

Write-Host '正在结束 OpenCode 进程...'
Get-Process -Name 'OpenCode', 'opencode', 'opencode-cli' -ErrorAction SilentlyContinue |
  Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 1

$isAdmin = $false
try {
  $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
} catch {}
Write-Host '正在执行卸载（静默模式）...'
$uninstallOk = $false
$uninstallExit = -1
for ($u = 1; $u -le 2; $u++) {
  $useElevate = $true
  if ($u -eq 2) {
    Write-Host '提权卸载未成功，改为普通权限重试...' -ForegroundColor Yellow
    $useElevate = $false
  }
  try {
    if ($useElevate -and -not $isAdmin) {
      $proc = Start-Process -FilePath $uninstaller -ArgumentList '/S' -WorkingDirectory $appDir -Verb RunAs -Wait -PassThru
    } else {
      $proc = Start-Process -FilePath $uninstaller -ArgumentList '/S' -WorkingDirectory $appDir -Wait -PassThru
    }
    $uninstallExit = $proc.ExitCode
  } catch {
    Write-Host ('执行卸载失败: ' + $_.Exception.Message) -ForegroundColor Red
    $uninstallExit = -1
  }
  Write-Host ('卸载进程退出码: ' + $uninstallExit)
  if ($uninstallExit -eq 0) { $uninstallOk = $true; break }
  Start-Sleep -Seconds 2
}
if (-not $uninstallOk -and $uninstallExit -ne 0) {
  Write-Host '卸载程序返回非零退出码，请手动卸载。' -ForegroundColor Yellow
  Write-Host ('路径：Windows「设置 → 应用 → 已安装的应用」→ 找到 OpenCode → 卸载。')
}

Start-Sleep -Seconds 2
$removed = $false
if (-not (Test-Path $appDir)) {
  Write-Host 'OpenCode 已卸载完成。' -ForegroundColor Green
  $removed = $true
} elseif (-not (Test-Path (Join-Path $appDir 'OpenCode.exe'))) {
  Write-Host 'OpenCode 主程序已移除。' -ForegroundColor Green
  $removed = $true
} else {
  Write-Host '自动卸载未完成，请手动卸载。' -ForegroundColor Yellow
  Write-Host ('安装目录: ' + $appDir)
  Write-Host '路径：Windows「设置 → 应用 → 已安装的应用」→ 找到 OpenCode → 卸载。'
}

Write-Host ''
if ($removed) {
  Remove-UserData
  Write-Host '对话数据与配置已清理，重新安装后为全新环境。' -ForegroundColor Green
} else {
  Write-Host '自动卸载未完成，本次保留对话与配置；请手动卸载后重新运行本脚本完成清理。' -ForegroundColor Yellow
}
Write-Host ''
Wait-Key
'''


def _bat_uninstall_stub(gw: str, token: str) -> str:
    """卸载脚本的 bat 引导器：纯 ASCII，拉取并执行卸载 PowerShell 正文。"""
    return (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        "title OpenCode Uninstall\r\n"
        'set "GW=__GW__"\r\n'
        'set "TOK=__TOKEN__"\r\n'
        "echo === OpenCode Uninstall ===\r\n"
        "powershell -NoProfile -ExecutionPolicy Bypass -Command "
        "\"$ProgressPreference='SilentlyContinue'; "
        "[System.Net.WebRequest]::DefaultWebProxy = $null; "
        "try { "
        "[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12; "
        "$r = Invoke-WebRequest -UseBasicParsing -Uri ($env:GW + '/api/desktop/uninstall-ps?token=' + $env:TOK); "
        "Invoke-Expression $r.Content "
        "} catch { "
        "Write-Host ('Failed to load script: ' + $_.Exception.Message) -ForegroundColor Red; "
        "Write-Host 'Check network access to the gateway, then download the script again.'; "
        "try { Read-Host 'Press Enter to exit' | Out-Null } catch { Start-Sleep -Seconds 5 } "
        "}\"\r\n"
        "exit /b 0\r\n"
    ).replace("__GW__", gw).replace("__TOKEN__", token)


@router.get("/uninstall-ps")
def uninstall_ps(token: str, request: Request, db: Session = Depends(get_db)):
    payload = decode_token(token)
    if not payload or payload.get("purpose") != "device_register":
        raise HTTPException(status_code=401, detail="链接无效或已过期，请重新下载卸载脚本")
    user = db.get(User, int(payload["sub"]))
    if not user or user.status != "active":
        raise HTTPException(status_code=403, detail="账号不可用")
    return PlainTextResponse(
        UNINSTALL_PS.replace("__GATEWAY__", _gateway_url(request, db)),
        media_type="text/plain",
    )


@router.get("/uninstall-script")
def uninstall_script(request: Request, user: User = Depends(get_current_user),
                     db: Session = Depends(get_db)):
    gw = _gateway_url(request, db)
    token = create_reg_token(user.id)
    audit(db, user=user, action="UNINSTALL_SCRIPT_DOWNLOAD",
          detail="下载 OpenCode 一键卸载脚本", ip=get_client_ip(request))
    return PlainTextResponse(
        _bat_uninstall_stub(gw, token),
        media_type="application/octet-stream",
        headers={"Content-Disposition": 'attachment; filename="uninstall-opencode.bat"'},
    )


def _bat_stub(gw: str, token: str) -> str:
    """生成纯 ASCII 的 bat 引导器内容（不含 PowerShell 正文，避免 cmd/编码解析问题）。"""
    return (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        "title OpenCode Setup\r\n"
        'set "GW=__GW__"\r\n'
        'set "TOK=__TOKEN__"\r\n'
        "echo === OpenCode Setup (managed install) ===\r\n"
        "echo Gateway: %GW%\r\n"
        "powershell -NoProfile -ExecutionPolicy Bypass -Command "
        "\"$ProgressPreference='SilentlyContinue'; "
        "[System.Net.WebRequest]::DefaultWebProxy = $null; "
        "try { "
        "[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12; "
        "$r = Invoke-WebRequest -UseBasicParsing -Uri ($env:GW + '/api/desktop/setup-ps?token=' + $env:TOK); "
        "Invoke-Expression $r.Content "
        "} catch { "
        "Write-Host ('Failed to load script: ' + $_.Exception.Message) -ForegroundColor Red; "
        "Write-Host 'Check network access to the gateway, then download the script again.'; "
        "try { Read-Host 'Press Enter to exit' | Out-Null } catch { Start-Sleep -Seconds 5 } "
        "}\"\r\n"
        "exit /b 0\r\n"
    ).replace("__GW__", gw).replace("__TOKEN__", token)


@router.get("/setup-script")
def setup_script(request: Request, user: User = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    gw = _gateway_url(request, db)
    token = create_reg_token(user.id)
    content = _bat_stub(gw, token)
    audit(db, user=user, action="SCRIPT_DOWNLOAD",
          detail=f"下载一键配置脚本（注册码 {REG_TOKEN_DAYS} 天内有效）", ip=get_client_ip(request))
    return PlainTextResponse(
        content,
        media_type="application/octet-stream",
        headers={"Content-Disposition": 'attachment; filename="opencode-setup.bat"'},
    )
