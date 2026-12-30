# Codex Reconnect Fix · AI 助手指南

[中文说明](README.md) · [English README](README.en.md) · [Releases](https://github.com/phrpigo/Codex-Startup-Reconnect-Fix/releases)

本指南适用于 Windows 版工具的安装、排查和恢复。按用户请求的范围操作，用用户的语言回复。只需安装时，完成自检就可以结束。只有用户要求排查时才读取本机配置和连接记录。

Use this guide for Windows installation, diagnosis and recovery. Reply in the user's language. For installation alone, stop after the self-test. Inspect the real profile and activity only when the user asks for diagnostics.

## 1. 确认运行环境 / Check the target

- 确认命令运行在用户使用 Codex 的 Windows x64 电脑和用户账户下。仅能访问云端、WSL 或另一台电脑时，提供本机操作步骤，说明哪些步骤尚未执行。
- Check that you are on the user's Windows x64 PC under the account that runs Codex. If you only have a remote workspace, WSL or a different host, give local instructions and identify unperformed steps.
- 优先复用可信的已有安装。新安装放在用户可写的独立目录内。保留现有文件和虚拟环境，避免把工具放进 Codex 配置目录。无需修改系统代理、注册表、TUN 或安全策略。
- Reuse a trusted existing copy when suitable. For a new install, choose a separate user-writable folder outside the Codex profile. Preserve existing files and virtual environments. Leave system proxy, registry, TUN and security policies unchanged.

## 2. 选择一种安装方式 / Choose one installation path

### A. Windows x64 便携版 / Portable build

从本仓库的 [Releases](https://github.com/phrpigo/Codex-Startup-Reconnect-Fix/releases) 选择 Windows x64 便携包或单独的 EXE。v0.1.0 未签名。如果发布者提供校验值，下载后用 `Get-FileHash` 核对同版本、同文件名的 SHA-256。校验失败时停止使用该文件。ZIP 先解压，在含有 `Codex-Reconnect-Fix.exe` 的目录执行下方命令。

Use the Windows x64 portable archive or executable from this repository's release assets. v0.1.0 is unsigned. When checksums are published, use `Get-FileHash` to compare the downloaded file with the SHA-256 for that exact filename and release. Stop on a mismatch. Extract a ZIP first. Run the following in the directory containing the EXE.

```powershell
$check = Start-Process -FilePath '.\Codex-Reconnect-Fix.exe' -ArgumentList '--self-test' -WindowStyle Hidden -Wait -PassThru -ErrorAction Stop
if ($check.ExitCode -ne 0) { throw "Self-test failed ($($check.ExitCode))" }
Write-Output "Self-test passed (exit 0)"
```

### B. 从源码运行 / Run from source

若没有合适的发布包，可从本仓库获取源码。已有源码时跳过克隆。在空的工作目录里克隆时使用下面两行。记录使用的版本或提交。若无法访问发布页，请说明无法核实发布状态。

If no suitable build is available, use the repository source. Skip cloning if you have the source already. Otherwise run these lines from an empty working directory. Record the version or commit. If the releases page is inaccessible, report that uncertainty.

```powershell
git clone https://github.com/phrpigo/Codex-Startup-Reconnect-Fix.git
Set-Location -LiteralPath .\Codex-Startup-Reconnect-Fix
```

在包含 `main.py` 和 `requirements.txt` 的项目根目录操作。已验证的环境为 64 位 Python 3.11，包含 Tk。先检查解释器，再逐条执行。已有可用的项目虚拟环境时跳过创建步骤。命令失败时先排查原因。运行源码无需打包。

Work in the root containing `main.py` and `requirements.txt`. The tested environment is 64-bit Python 3.11 with Tk. Check the interpreter first, then run one command at a time. Skip creation for an existing compatible project environment. Resolve failures before continuing. Building an EXE is optional.

```powershell
python -c "import sys, struct, tkinter; print(sys.version, struct.calcsize('P') * 8, tkinter.TkVersion)"
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -B main.py --self-test
if ($LASTEXITCODE -ne 0) { throw "Self-test failed ($LASTEXITCODE)" }
```

## 3. 判断自检结果 / Interpret the self-test

两种方式都需要能初始化 Tk 的桌面环境。`--self-test` 在独立临时目录内测试启动、图标、代理配置写入和撤销。退出码为 0 表示自检通过。若无法运行或取不到退出码，标明「未验证」。自检不连接 Codex 服务。

Both paths need a desktop session where Tk can initialize. The self-test checks startup, the app icon, repair and undo in a temporary directory. Exit code 0 means it passed. Report an unavailable test or unknown exit code as unverified. No live Codex connection is tested.

| 用途 / Purpose | 便携版 / Portable | 源码 / Source |
| --- | --- | --- |
| 独立练习 / Practice only | `.\Codex-Reconnect-Fix.exe --practice` | `.\.venv\Scripts\python.exe -B main.py --practice` |
| 本机只读检测 / Open local diagnostics | `.\Codex-Reconnect-Fix.exe` | `.\.venv\Scripts\python.exe -B main.py` |

## 4. 只读排查 / Diagnose without changes

打开「配置详情」和「连接记录」。如果助手只能运行命令，使用下方源码检查或请用户查看界面。v0.1.0 没有静默修复命令。仅报告核实过的状态，不要把完整的 `.env`、原始日志、密钥、账号、个人路径或备份发到聊天中。

Use **Details** and **Activity**. With terminal access alone, use the optional source check below or guide the user through the GUI. v0.1.0 has no silent repair command. Report only verified findings. Keep full environment files, log text, secrets, accounts, personal paths and backups out of chat.

| 检查项 / Check | 如何判断 / Decision |
| --- | --- |
| 配置目录 / Profile | 优先核对本机绝对路径 `CODEX_HOME`，未设置时用 `%USERPROFILE%\.codex`。目录异常或启动环境冲突时先核实。<br>Check the local absolute `CODEX_HOME` or the default `%USERPROFILE%\.codex`. Resolve unexpected paths and conflicting launch environments first. |
| 多个代理 / Multiple proxies | 核对 Windows 手动代理、监听进程和代理软件中的 HTTP 或混合端口。多个候选时请用户确认，不能选第一个监听端口或照抄 `7897`。<br>Match the Windows manual proxy to the listener and the app's HTTP or mixed port. Ask which proxy to use when ambiguous. A listener alone cannot establish HTTP support. Never assume port `7897`. |
| 是否适用 / Eligibility | 仅在 HTTP 和 HTTPS 指向同一可信回环 HTTP 代理、端口已监听、配置需要调整且工具允许时考虑修复。已匹配、仅有 TUN、PAC、纯 SOCKS、端口分离或配置无法安全解析时保留原状。<br>Consider repair only for a matching pair of trusted Windows loopback HTTP endpoints with a confirmed listener and a needed change allowed by the app. Leave matching, TUN-only, PAC, SOCKS-only, split or ambiguous setups alone. |
| 连接记录 / Activity | 优先看「最近首轮记录」的时间、重试、传输方式和回复状态。「最近一次 5/5」可能来自旧对话。<br>Inspect the timestamp, retries, transport and completion of the **Latest first turn**. **Latest 5/5** can be an older, unrelated turn. |

### 可选的源码只读检查 / Optional read-only source check

仅在用户要求排查、且有对应版本的可信源码和虚拟环境时，从项目根目录执行。摘要里的 `match` 表示配置一致，`review` 表示需要人工核对。无法确认监听进程或协议时向用户说明。仅使用 EXE 时无需为此安装 Python。

Run from the trusted source root only for requested diagnostics with the matching environment. In this summary, `match` indicates matching settings and `review` requires manual inspection. Flag any unverified listener identity or protocol. EXE users can use the GUI without installing Python.

```powershell
@'
from proxy_check import inspect_config
from log_check import scan_logs

s = inspect_config()
print("windows_proxy", s.system.state, "http_port", s.system.pair.http.port or None,
      "https_port", s.system.pair.https.port or None)
print("config", s.result, "file", s.file.state, "listener", s.listener,
      "environment_conflict", s.env_conflict)
r = scan_logs(s.path.parent if s.path else None)
print("logs", r.state, "limited", r.limited)
if r.latest:
    t = r.latest
    print("latest_first", t.date, t.status, "transport", t.transport,
          "retries_observed", t.retries, "fallback", t.fallback, "reply", t.finished)
else:
    print("latest_first unavailable")
'@ | .\.venv\Scripts\python.exe -B -
```

## 5. 修复、撤销和验证 / Repair, undo and verify

### 中文

1. **先预览。** 安装和排查不授权修改真实配置。只在用户希望修复时打开「一键修复」，让用户核对目标文件、`HTTP_PROXY` 和 `HTTPS_PROXY` 的变化及撤销方式，确认后再写入。若没有按钮或预览变化，重新检测。不要直接改文件或绕过对话框。
2. **保留备份。** 「恢复上次」使用配置目录的 `reconnect-backups`，仅撤销本工具备份过的修改。恢复前同样核对预览。代理行后来被编辑或备份不可用时，保留用户的改动。
3. **检查新的首轮。** 让用户在方便时完全退出并重启 Codex，发送一条消息并等待回复。避免强行关闭当前会话。重新检测并核对记录时间晚于修改时间。日志不足就标记「待验证」。按 `.env` 修改时间分组的统计无法证明因果。

最后分别报告安装位置与启动方法、自检退出码、排查结果、实际改动及待验证事项。用用户目录变量代替个人路径。

### English

1. **Preview first.** Installation and diagnosis do not authorize real edits. For a requested repair, open **Apply fix** and review the target file, proposed `HTTP_PROXY` and `HTTPS_PROXY` changes and undo procedure with the user. Wait for confirmation before writing. If the action is unavailable or the preview changes, recheck. Never bypass the dialog or directly edit the file.
2. **Keep recovery data.** **Undo** uses `reconnect-backups` in the configuration directory and covers only changes backed up by this tool. Review and confirm the undo preview. Preserve later edits if the proxy entries changed or recovery data is unavailable.
3. **Verify a fresh first turn.** Let the user fully quit and restart Codex when ready, send one message and wait for a reply. Avoid terminating the active session. Recheck for a first turn newer than the edit. Mark missing evidence as pending. Grouping by `.env` modification time cannot establish causation.

Report the install location and launch command, self-test exit code, findings, actual changes and outstanding checks separately. Use profile variables in place of personal paths.
