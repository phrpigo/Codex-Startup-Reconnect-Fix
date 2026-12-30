"""Codex Startup Reconnect Fix | Local proxy inspection and reversible edits."""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
from tempfile import TemporaryDirectory
from threading import Thread

# A windowed build has no console. Some CustomTkinter font fallbacks write
# a warning to stderr even when Python is started without one.
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

import customtkinter as ctk

from proxy_check import Endpoint, Snapshot, inspect_config, parse_system, read_env
from log_check import Report, scan_logs
import repair
from confirm_ui import ConfirmWindow, set_icon


# CustomTkinter color pairs are (light, dark).
PAPER = ("#FFFFFF", "#202020")
INK = ("#1D1D1C", "#F5F5F4")
SECONDARY = ("#656562", "#B9B9B4")
RULE = ("#E6E6E3", "#40403E")
PANEL = ("#F8F8F7", "#292928")
HOVER = ("#EEEEEC", "#393938")
GREEN = ("#10714F", "#6FDDAD")
AMBER = ("#A45305", "#FFBC68")
BLUE = ("#355F9C", "#99C3F7")

# Short values only. Never display a raw registry or .env value.
VALUES = {
    "local": ("本地代理", "Local proxy"),
    "unset": ("未设置", "Not set"),
    "empty": ("值为空", "Empty"),
    "private": ("含凭据，已隐藏", "Credentials hidden"),
    "invalid": ("无法解析", "Unsupported value"),
    "scheme": ("非 HTTP 代理", "Not an HTTP proxy"),
    "external": ("非回环地址，已隐藏", "Non-loopback address hidden"),
    "duplicate": ("存在重复项", "Duplicate entries"),
    "off": ("手动代理关闭", "Manual proxy off"),
    "pac": ("已配置自动脚本", "PAC script configured"),
    "unsupported": ("非常规代理设置", "Custom proxy settings"),
    "registry_error": ("无法读取", "Read failed"),
    "found": ("已找到", "Found"),
    "missing": ("未找到", "Not found"),
    "path_error": ("目录无法确定", "Unknown directory"),
    "not_regular": ("不是普通文件", "Not a regular file"),
    "forbidden": ("无读取权限", "Access denied"),
    "format": ("格式暂不支持", "Unsupported format"),
    "large": ("文件超过 1 MB", "File exceeds 1 MB"),
    "io_error": ("读取失败", "Read failed"),
    "listening": ("已监听", "Listening"),
    "unknown": ("无法确认", "Unknown"),
    "wildcard": ("仅发现 IPv6 通配监听", "IPv6 wildcard only"),
    "not_seen": ("未检测到监听", "No listener found"),
    "skip": ("未检查", "Not checked"),
}


REASONS = {
    "file": ("无法安全读取 .env，请检查文件类型和权限。", "Check the .env file type and permissions."),
    "directory": ("请检查 Codex 目录及备份目录，暂不支持链接目录。", "Check the Codex and backup folders. Linked folders are unsupported."),
    "same": ("两项代理值已匹配，无需重复写入。", "Both proxy settings already match."),
    "complex": ("有重复项、凭据或特殊格式，请手动核对。", "Check for duplicate, private or unsupported entries."),
    "proxy": ("仅支持 Windows 已设置的本机 HTTP 代理。", "A local Windows HTTP proxy is required."),
    "split": ("两个协议使用不同地址，请手动核对。", "The two protocol addresses differ. Check manually."),
    "listener": ("未能确认本机端口监听，请检查代理后重新检测。", "Local listener unconfirmed. Check your proxy and recheck."),
    "changed": ("配置或备份已变化，请重新检测后再试。", "Settings or backup changed. Recheck before trying again."),
    "conflict": ("代理行已被修改或删除，未覆盖后续改动。", "Proxy entries changed or were removed. Your edits were kept."),
    "backup": ("备份无法校验，已停止操作。", "Could not validate the backup. Operation stopped."),
    "no_backup": ("没有本工具创建的可用备份。", "No active backup created by this tool."),
    "archive": ("代理值已恢复，但备份未能归档。", "Settings restored, but the backup could not be archived."),
    "io": ("请检查目录权限、磁盘空间或文件占用，再重新检测。", "Check file access, free space and locks, then recheck."),
}


def practice_config(home: Path):
    """Synthetic proxy, real temporary file. Never resolve the user's CODEX_HOME."""
    path = home / ".env"
    return Snapshot(path, parse_system(True, "127.0.0.1:7897"), read_env(path), "listening")


class ReconnectWindow(ctk.CTk):
    def __init__(self, detector=inspect_config, log_detector=scan_logs, *, practice_home=None):
        super().__init__()
        self.configure(fg_color=PAPER)
        self.resizable(False, False)
        set_icon(self)
        self._local_detectors = detector, log_detector
        self._practice_dir = None
        self._practice_only = practice_home is not None
        self.confirming = False
        self.notice = None
        self.practice = practice_home is not None
        if self.practice:
            self.detector = lambda: practice_config(practice_home)
            self.log_detector = lambda _: Report("missing")
        else:
            self.detector = detector
            self.log_detector = log_detector
        self.can_restore = False
        self.block = ""
        self.report = Report("unavailable")
        self.log_page = False
        self.activity_tab = 0
        self.snapshot: Snapshot | None = None
        self.results = Queue()
        self.busy = self.en = self.expanded = False
        self.checked_at = ""
        self.surface = None
        self.bind("<Escape>", self.collapse)
        self.bind("<F5>", self.refresh)
        self.refresh()

    def refresh(self, event=None, *, notice=None):
        if self.busy or self.confirming:
            return
        self.notice = notice
        self.busy = True
        self.render()
        # No Tk calls from the worker thread. Discard stale snapshots on errors.
        def scan():
            try:
                config = self.detector()
            except Exception:
                config = None
            try:
                report = (self.log_detector(config.path.parent)
                          if config and config.path else Report("missing"))
            except Exception:
                # Do not display database errors, raw records or private paths.
                report = Report("unavailable")
            backup, block = False, ""
            if config and config.path:
                try:
                    backup = repair.last_backup(config.path) is not None
                except (OSError, repair.Blocked):
                    block = "directory"
            self.results.put((config, report, backup, block))
        Thread(target=scan, daemon=True).start()
        self.after(60, self.collect)

    def collect(self):
        try:
            self.snapshot, self.report, self.can_restore, self.block = self.results.get_nowait()
        except Empty:
            self.after(60, self.collect)
            return
        self.busy = False
        self.checked_at = datetime.now().strftime("%H:%M:%S")
        self.render()

    def tr(self, zh, en):
        return en if self.en else zh

    def value(self, key):
        return self.tr(*VALUES[key])

    def address(self, item: Endpoint):
        return item.address or self.value(item.state)

    def switch_mode(self):
        if self.busy or self.confirming:
            return
        if self._practice_only:
            self.destroy()
            return
        try:
            if self.practice:
                self._practice_dir.cleanup()
                self._practice_dir = None
                self.detector, self.log_detector = self._local_detectors
            else:
                self._practice_dir = TemporaryDirectory(prefix="codex-reconnect-practice-")
                home = Path(self._practice_dir.name).resolve()
                self.detector = lambda: practice_config(home)
                self.log_detector = lambda _: Report("missing")
        except OSError:
            self.notice = "io"
            self.render()
            return
        self.practice = not self.practice
        self.snapshot = None
        self.report = Report("unavailable")
        self.can_restore = self.log_page = self.expanded = False
        self.activity_tab = 0
        self.block = ""
        self.refresh()

    def destroy(self):
        try:
            super().destroy()
        finally:
            if self._practice_dir:
                self._practice_dir.cleanup()

    def edit(self, undo=False):
        if self.busy or self.confirming or self.log_page or self.snapshot is None:
            return
        self.confirming = True
        try:
            plan = repair.preview(self.snapshot, undo)
            colors = PAPER, INK, SECONDARY, RULE, PANEL, BLUE, AMBER
            if not ConfirmWindow(self, plan, colors).ask():
                return
            repair.commit(plan, self.detector)
            notice = "restored" if undo else "applied"
        except (repair.Blocked, OSError, ValueError) as error:
            notice = str(error) if isinstance(error, repair.Blocked) else "io"
        finally:
            self.confirming = False
        self.refresh(notice=notice)

    @property
    def record(self):
        return self.report.last_five if self.activity_tab == 1 else self.report.latest

    @property
    def comparing(self):
        return self.log_page and self.activity_tab == 2 and not self.busy

    def log_summary(self):
        t, report, record = self.tr, self.report, self.record
        if report.state != "ok":
            reasons = {
                "missing": t("没有找到本地 Codex 日志库。", "No local Codex log database was found."),
                "schema": t("暂不支持该版本的日志结构。", "Unsupported log database format."),
                "busy": t("日志库正忙，请稍后重新检测。", "Log database busy. Try again shortly."),
                "unavailable": t("请检查日志文件的读取权限和完整性。", "Check log permissions and file integrity."),
            }
            return "info", t("无法读取日志", "Logs unavailable"), reasons[report.state]
        if self.comparing:
            c = report.comparison
            if not c:
                return "info", t("暂时无法分组", "No comparison available"), t(
                    "未找到可用于分组的 .env 修改时间。", "No usable .env modification time was found.")
            title = t("配置变更前后", "Before and after")
            if not c.after.turns:
                title = t("等待变更后的首轮记录", "Waiting for a new first turn")
            elif not c.before.turns:
                title = t("缺少变更前的首轮记录", "No earlier first turns")
            return "info", title, t(".env 最后修改时间  ", ".env last modified  ") + c.date
        if not record:
            if self.history:
                return "info", t("未查到 5/5 记录", "No 5/5 entry found"), t(
                    "仅覆盖本次扫描的本地记录。", "Applies only to the scanned logs.")
            if report.prewarm_only:
                return "info", t("发现预热超时", "Prewarm timed out"), t(
                    "缺少正式请求结果，无法判断实际重试次数。", "Not enough evidence to determine retries.")
            return "info", t("首轮证据不足", "Insufficient evidence"), t(
                "重启 Codex，等第一条消息回复后重新检测。", "Recheck after your first reply following a restart.")
        titles = {
            "five": t("检测到 5/5 重试", "5/5 retries recorded"),
            "fallback": t("已回退到 HTTP", "HTTP fallback recorded"),
            "retry": t("检测到重试", "Retries recorded"),
            "timeout": t("检测到超时", "Timeout recorded"),
            "ws_reply": t("首轮已收到回复", "First reply completed"),
            "http_reply": t("首轮通过 HTTP 回复", "First HTTP reply completed"),
            "uncertain": t("传输方式待确认", "Transport uncertain"),
        }
        kind = ("good" if record.status == "ws_reply" else "info"
                if record.status in ("http_reply", "uncertain") else "alert")
        scope = (t("首轮已确认", "First turn") if record.first else
                 t("首轮未确认", "First turn unconfirmed"))
        return kind, titles[record.status], f"{record.date}   ·   {scope}"

    def log_rows(self):
        t, r = self.tr, self.record
        if not r:
            return
        absent = t("未见记录", "Not observed")
        route = {"ws": "WebSocket", "http": "HTTP", "mixed": "WebSocket + HTTP",
                 "unknown": t("无法确认", "Unknown")}[r.transport]
        yield t("请求记录", "Transport"), route, False
        yield t("最高重试计数", "Peak retries"), (
            f"{r.retries}/{r.limit}" if r.retries else absent), False
        reasons = []
        if r.warm_timeout:
            reasons.append(t("预热", "Prewarm"))
        if r.timed_out:
            reasons.append(t("请求", "Request"))
        yield t("超时记录", "Timeouts"), " / ".join(reasons) or absent, False
        yield t("回退到 HTTP", "HTTP fallback"), t("有记录", "Recorded") if r.fallback else absent, False
        yield t("回复完成", "Reply complete"), t("已确认", "Confirmed") if r.finished else absent, False

    def summary(self):
        t, s = self.tr, self.snapshot
        if self.busy:
            return "info", t("正在检测配置", "Checking settings"), t(
                "正在读取代理配置和本地连接记录。", "Reading proxy settings and local logs.")
        if self.log_page:
            return self.log_summary()
        if self.notice in REASONS:
            return "alert", t("请核对配置", "Check settings"), t(*REASONS[self.notice])
        if self.notice in ("applied", "restored") and s:
            if self.practice and self.notice == "restored":
                return "good", t("临时配置已恢复", "Practice settings restored"), t(
                    "已撤销练习中的修改，本机配置未变。", "Practice changes undone. Local settings were untouched.")
            if not self.practice:
                title = (t("已恢复上次配置", "Previous settings restored") if self.notice == "restored"
                         else t("代理配置已写入", "Proxy settings saved"))
                return "info", title, t(
                    "完全退出并重启 Codex，发一条消息后检查新的连接记录。",
                    "Restart Codex and send a message, then check the new activity.")
        if self.practice and s:
            if s.result == "match":
                return "good", t("临时配置已写入", "Practice settings saved"), t(
                    "点击「恢复上次」试用撤销，不影响真实配置。", "Select Undo to restore the practice settings.")
            return "info", t("试用修复与恢复", "Practice repair and undo"), t(
                "使用模拟代理和独立临时目录，不读取真实配置。", "Using a simulated proxy and an isolated temporary folder.")
        if not s:
            return "alert", t("检测未完成", "Check incomplete"), t(
                "未能获取配置，请重新检测。", "Could not read configuration. Try again.")
        result = s.result
        if result == "match":
            if s.listener == "not_seen":
                return "alert", t("地址一致，未发现监听", "No listener found"), t(
                    "请确认代理软件已启动，并核对本地端口。", "Addresses match. Check your proxy app and local port.")
            return "good", t("代理地址一致", "Proxy addresses match"), t(
                "两项代理配置均与 Windows 手动代理一致。", "Both proxy entries match Windows manual settings.")
        if result == "different":
            return "alert", t("代理地址不一致", "Addresses differ"), t(
                "请核对 .env 中的端口是否仍是你要使用的端口。", "Check whether the .env ports are still intended.")
        if result == "conflict":
            return "alert", t("环境变量与文件不一致", "Environment differs"), t(
                "启动本工具的环境含有不同的代理设置。", "The launch environment has different proxy settings.")
        if result in ("unconfigured", "missing"):
            return "info", t("未单独配置代理", "No proxy in .env"), t(
                "仅在首次消息反复重连时考虑单独配置。", "Consider this only if the first message keeps retrying.")
        if result == "review":
            return "alert", t("请核对代理配置", "Review proxy entries"), t(
                "两项配置中有缺失、重复或无法比较的值。", "A value is missing, duplicated or unsupported.")
        if result == "read_error":
            return "alert", t("无法检查 .env", "Cannot check .env"), t(
                "请查看文件状态和配置目录。", "Check the file status and location.")
        if result == "off":
            return "info", t("手动代理已关闭", "Manual proxy off"), t(
                "未检查自动发现、VPN 或 TUN 设置。", "Auto-detection, VPN and TUN are not checked.")
        if result == "pac":
            return "info", t("已设置自动配置脚本", "PAC script configured"), t(
                "代理地址可能随网站而变，本工具不执行脚本。", "Routes can vary by site. This tool does not run PAC scripts.")
        if result == "registry_error":
            return "alert", t("无法读取系统代理", "Windows proxy unavailable"), t(
                "请检查当前用户的 Windows 代理设置。", "Check your Windows user proxy settings.")
        return "info", t("无法直接比较", "Comparison unavailable"), t(
            "仅比较使用本机回环地址的 HTTP 代理。", "Only local loopback HTTP proxies are compared.")

    def rows(self):
        t, s = self.tr, self.snapshot
        if self.log_page and not self.busy:
            if not self.comparing:
                yield from self.log_rows()
            return
        system = t("Windows 手动代理", "Windows manual proxy")
        if self.practice:
            system = t("示例代理", "Sample proxy")
        file_label = t("配置文件 .env", "Codex .env file")
        if not s or self.busy:
            for key in (system, file_label, "HTTP_PROXY", "HTTPS_PROXY"):
                yield key, "—", False
            return
        pair = s.system.pair
        if s.system.state != "manual":
            yield system, self.value(s.system.state), False
        elif pair.http != pair.https:
            yield "Windows · HTTP", self.address(pair.http), bool(pair.http.address)
            yield "Windows · HTTPS", self.address(pair.https), bool(pair.https.address)
        else:
            yield system, self.address(pair.http), bool(pair.http.address)
        yield file_label, self.value(s.file.state), False
        for key, target in (("HTTP_PROXY", s.file.pair.http), ("HTTPS_PROXY", s.file.pair.https)):
            yield key, self.address(target) if s.file.state == "found" else "—", bool(target.address)
        if s.listener != "skip":
            status = t("模拟监听", "Simulated") if self.practice else self.value(s.listener)
            yield f"TCP {pair.http.port}", status, False

    @staticmethod
    def label(parent, text, size=14, color=INK, bold=False, face="Microsoft YaHei UI", **kw):
        font = ctk.CTkFont(family=face, size=size, weight="bold" if bold else "normal")
        return ctk.CTkLabel(parent, text=text, font=font, text_color=color,
                            height=20, anchor="w", justify="left", **kw)

    def button(self, parent, text, command, primary=False, icon=False):
        font = ctk.CTkFont(family="Segoe MDL2 Assets" if icon else "Microsoft YaHei UI",
                           size=16 if icon else 13, weight="bold" if primary else "normal")
        return ctk.CTkButton(
            parent, text=text, font=font, command=command,
            fg_color=INK if primary else PAPER, text_color=PAPER if primary else SECONDARY,
            hover_color=("#363635", "#DFDFDC") if primary else HOVER,
            corner_radius=9, width=110 if primary else 34, height=38 if primary else 32,
            state="disabled" if self.busy and primary else "normal",
        )

    def render(self):
        t = self.tr
        self.title(t("Codex 首次连接诊断", "Codex first connection"))
        if self.surface:
            self.surface.destroy()
        self.surface = ctk.CTkFrame(self, fg_color=PAPER, corner_radius=0)
        self.surface.pack(fill="both", expand=True)
        top = ctk.CTkFrame(self.surface, fg_color=PAPER)
        top.pack(fill="x", padx=20, pady=10)
        ctk.CTkLabel(top, text="\uE72C", font=("Segoe MDL2 Assets", 15), text_color=PAPER,
                     fg_color=INK, width=27, height=27, corner_radius=7).pack(side="left")
        self.label(top, "Codex Reconnect Fix", 16, bold=True,
                   face="Segoe UI").pack(side="left", padx=(9, 8))
        badge = t(" 练习模式 ", " Practice ") if self.practice else t(" 本机 ", " Local ")
        self.label(top, badge, 12, BLUE if self.practice else SECONDARY,
                   fg_color=HOVER, corner_radius=5).pack(side="left")
        dark = ctk.get_appearance_mode() == "Dark"
        self.button(top, "\uE706" if dark else "\uE708", self.toggle_theme,
                    icon=True).pack(side="right")
        self.button(top, t("EN", "中文"), self.toggle_language).pack(side="right", padx=4)
        mode = (t("结束练习", "Close") if self._practice_only else
                t("返回本机", "Back to local") if self.practice else t("进入练习", "Practice"))
        switch = self.button(top, mode, self.switch_mode)
        switch.configure(state="disabled" if self.busy else "normal", text_color=BLUE)
        switch.pack(side="right", padx=4)
        ctk.CTkFrame(self.surface, height=1, fg_color=RULE).pack(fill="x")

        body = ctk.CTkFrame(self.surface, fg_color=PAPER)
        body.pack(fill="x", padx=25, pady=(21, 18))
        tone, title, subtitle = self.summary()
        color, tint, glyph = {
            "good": (GREEN, ("#E6F6EE", "#1F3C33"), "\uE73E"),
            "info": (BLUE, ("#E9F1FC", "#23354B"), "\uE946"),
            "alert": (AMBER, ("#FFF3E3", "#423221"), "\uE7BA"),
        }[tone]
        hero = ctk.CTkFrame(body, fg_color=PAPER)
        hero.pack(fill="x")
        ctk.CTkLabel(hero, text=glyph, text_color=color, font=("Segoe MDL2 Assets", 23),
                     fg_color=tint, width=48, height=48, corner_radius=14).pack(side="left")
        caption = ctk.CTkFrame(hero, fg_color=PAPER)
        caption.pack(side="left", padx=(14, 0))
        self.label(caption, title, 21, bold=True, wraplength=410).pack(anchor="w")
        self.label(caption, subtitle, 13, SECONDARY, wraplength=410).pack(anchor="w", pady=(3, 0))

        if self.log_page and not self.busy:
            self.log_tabs(body)
        table = ctk.CTkFrame(body, fg_color=PANEL, border_color=RULE,
                             border_width=1, corner_radius=12)
        table.pack(fill="x", pady=(9 if self.log_page else 18, 12))
        if self.comparing:
            self.comparison_table(table)
        elif self.log_page and not self.busy and not self.record:
            empty = t("日志不足时，无法判断连接是否正常。",
                      "Missing logs cannot establish connectivity.")
            self.label(table, empty, 13, SECONDARY, wraplength=440).pack(
                anchor="w", padx=16, pady=18)
        for i, (key, value, mono) in enumerate(self.rows()):
            if i:
                ctk.CTkFrame(table, fg_color=RULE, height=1).pack(fill="x", padx=16)
            row = ctk.CTkFrame(table, fg_color=PANEL, corner_radius=0)
            row.pack(fill="x", padx=16, pady=10)
            icon = ("\uE774" if key.startswith("Windows") else "\uE701" if key.startswith("TCP")
                    else "\uE8A5" if ".env" in key else "\uE71B")
            if self.log_page:
                icon = ("\uE701", "\uE72C", "\uE823", "\uE72B", "\uE8BD")[i]
            self.label(row, icon, 15, SECONDARY, face="Segoe MDL2 Assets").pack(side="left")
            self.label(row, key, 13).pack(side="left", padx=9)
            self.label(row, value, 14 if mono else 13, wraplength=244,
                       face="Consolas" if mono else "Microsoft YaHei UI").pack(side="right")

        tip = ctk.CTkFrame(body, fg_color=PAPER)
        tip.pack(fill="x")
        self.label(tip, "\uE72E", 13, SECONDARY, face="Segoe MDL2 Assets").pack(side="left")
        note = t("地址匹配只说明配置一致。可在连接记录中查看历史请求。",
                 "Matching settings alone do not verify connectivity. See activity.")
        reason = self.block or (repair.unavailable(self.snapshot) if self.snapshot else "file")
        if self.practice:
            note = t("退出练习后，临时文件和备份将自动清理。",
                     "Leaving practice clears temporary files and backups.")
        elif self.busy:
            note = t("检测不会修改配置。", "Scanning does not modify settings.")
        elif reason == "same" and not self.can_restore and self.snapshot.result == "match":
            note = t("配置已匹配，无需重复写入。仅能恢复本工具备份的修改。",
                     "Already matched. Only changes backed up by this tool can be undone.")
        elif reason not in ("", "same"):
            note = t(*REASONS[reason])
        elif not reason:
            note = t("仅在首次请求反复重连时考虑修复。写入前可核对变更。",
                     "Consider a fix for repeated startup retries. Review changes before saving.")
        if self.notice in ("applied", "restored") and not self.practice:
            note = t("写入结果不代表连接成功。请核对日志时间是否晚于本次操作。",
                     "Check for a new log entry after this change to confirm connectivity.")
        if self.log_page:
            note = t("仅展示有回复、重试或回退证据的首轮。未见记录不等于未发生。",
                     "First turns with reply, retry or fallback evidence only. Logs may be incomplete.")
            if self.activity_tab == 1:
                note = t("从全部轮次查找 5/5。重试原因可能与代理无关。",
                         "All turns are checked for 5/5. Retries can have other causes.")
            if self.report.limited:
                note = t("只扫描最近 25,000 条本机日志，结果可能不完整。",
                         "Only the latest 25,000 local log entries were scanned.")
            if self.comparing and self.report.comparison:
                skipped = self.report.comparison.overlap
                note = t("仅按文件修改时间分组，不代表因果。各行可重叠。",
                         "Grouped by file time only. Counts may overlap and do not prove causation.")
                if skipped:
                    note += t(f"已排除跨界或同秒的 {skipped} 轮。", f" Excluded {skipped} overlapping turn(s).")
                if self.report.limited:
                    note += t("仅扫描最后 25,000 条。", " Last 25,000 entries only.")
        self.label(tip, note,
                   12, SECONDARY, wraplength=448).pack(side="left", padx=7)
        if self.expanded and self.snapshot and not self.busy and not self.log_page:
            self.show_details(body)

        foot = ctk.CTkFrame(body, fg_color=PAPER)
        foot.pack(fill="x", pady=(18, 0))
        show = t("收起详情", "Hide details") if self.expanded else t("配置详情", "Details")
        if not self.busy:
            section = t("返回配置", "Back") if self.log_page else t("连接记录", "Activity")
            if not self.practice:
                self.button(foot, section, self.toggle_page).pack(side="left")
            if self.snapshot and not self.log_page:
                self.button(foot, show, self.toggle_details).pack(side="left", padx=10)
        button = t("检测中…", "Checking…") if self.busy else t("重新检测", "Recheck")
        actions = not self.busy and self.snapshot is not None and not self.log_page
        fix = actions and not reason
        restore = actions and self.can_restore
        if fix:
            self.button(foot, t("一键修复", "Apply fix"), self.edit, primary=True).pack(side="right")
        if restore:
            self.button(foot, t("恢复上次", "Undo"), lambda: self.edit(True),
                        primary=not fix).pack(side="right", padx=(6, 6 if fix else 0))
        self.button(foot, button, self.refresh, primary=not (fix or restore)).pack(
            side="right", padx=(0, 7 if fix or restore else 0))
        if self.snapshot and not self.busy and not (fix or restore):
            self.label(foot, self.checked_at, 12, SECONDARY,
                       face="Consolas").pack(side="right", padx=13)
        self.update_idletasks()
        scale = ctk.ScalingTracker.get_window_scaling(self)
        height = round(self.surface.winfo_reqheight() / scale) + 2
        self.geometry(f"536x{height}")

    def comparison_table(self, table):
        t, data = self.tr, self.report.comparison
        if not data:
            self.label(table, t("请确认日志和 .env 文件都可读取。", "Check access to the logs and .env file."),
                       13, SECONDARY, wraplength=440).pack(anchor="w", padx=16, pady=18)
            return
        a, b = data.before, data.after
        rows = [
            (t("按首轮消息统计", "First turns"), t("变更前", "Before"), t("变更后", "After")),
            (t("可判读首轮", "Eligible first turns"), a.turns, b.turns),
            (t("有重试记录", "With retries"), a.retried, b.retried),
            (t("达到 5/5", "Reached 5/5"), a.five, b.five),
            (t("回退至 HTTP", "HTTP fallback"), a.fallback, b.fallback),
            (t("WebSocket 回复完成", "Completed via WebSocket"), a.ws_replies, b.ws_replies),
        ]
        for i, (label, before, after) in enumerate(rows):
            if i:
                ctk.CTkFrame(table, fg_color=RULE, height=1).pack(fill="x", padx=16)
            row = ctk.CTkFrame(table, fg_color=PANEL, corner_radius=0)
            row.pack(fill="x", padx=16, pady=8)
            self.label(row, label, 13, SECONDARY if i == 0 else INK, bold=i == 3).pack(side="left")
            for value, group in ((after, b), (before, a)):
                text = str(value) if not i or group.turns else "—"
                color = SECONDARY if i == 0 else INK
                if i == 3 and group.turns:
                    color = AMBER if value else GREEN
                ctk.CTkLabel(row, text=text, width=89, height=20, text_color=color,
                             font=("Consolas", 15, "bold" if i == 3 else "normal") if i else
                             ("Microsoft YaHei UI", 13)).pack(side="right")

    def log_tabs(self, parent):
        labels = [self.tr("最近首轮记录", "Latest first turn"),
                  self.tr("最近一次 5/5", "Latest 5/5"), self.tr("变更前后", "Before / after")]
        selector = ctk.CTkSegmentedButton(
            parent, values=labels, height=32, corner_radius=8, fg_color=HOVER,
            selected_color=PAPER, selected_hover_color=PAPER,
            unselected_color=HOVER, unselected_hover_color=RULE,
            text_color=INK, font=("Microsoft YaHei UI", 13),
            command=lambda label: self.select_record(labels.index(label)),
        )
        selector.set(labels[self.activity_tab])
        selector.pack(fill="x", pady=(16, 0))

    def select_record(self, index):
        self.activity_tab = index
        self.render()

    def toggle_page(self):
        self.log_page = not self.log_page
        self.activity_tab = 0
        self.render()

    def show_details(self, parent):
        t, s = self.tr, self.snapshot
        area = ctk.CTkFrame(parent, corner_radius=10, fg_color=PANEL)
        area.pack(fill="x", pady=(10, 0))
        path = str(s.path) if s.path else self.value("path_error")
        if len(path) > 106:
            path = path[:36] + " … " + path[-63:]
        self.label(area, path, 13, face="Consolas", wraplength=450).pack(
            anchor="w", padx=15, pady=(10, 2))
        if s.process:
            name = s.process if len(s.process) < 38 else s.process[:35] + "…"
            detail = t(f"监听进程  {name}", f"Listening process  {name}")
        elif s.listener == "unknown":
            detail = t("无法读取本地监听表。", "Could not read the local listener table.")
        elif s.listener == "wildcard":
            detail = t("无法确定该端口是否接受 IPv4。", "IPv4 support on this port is unknown.")
        elif s.listener == "skip":
            detail = t("没有可单独核对的本机 HTTP 端口。", "No single local HTTP proxy port to check.")
        else:
            detail = t("仅查看本机 TCP 监听状态。", "Only local TCP listeners were checked.")
        if s.env_conflict:
            detail += t("\n启动环境中另有不同的代理设置。", "\nThe launch environment has different proxy settings.")
        self.label(area, detail, 12, SECONDARY, wraplength=450).pack(
            anchor="w", padx=15, pady=(0, 10))

    def collapse(self, event):
        if self.confirming:
            return
        if self.log_page:
            self.toggle_page()
        elif self.expanded:
            self.toggle_details()

    def toggle_details(self):
        self.expanded = not self.expanded
        self.render()

    def toggle_theme(self):
        ctk.set_appearance_mode("dark" if ctk.get_appearance_mode() == "Light" else "light")
        self.render()

    def toggle_language(self):
        self.en = not self.en
        self.render()


def bundle_check():
    """Smoke-test a frozen build. Only the disposable practice profile is used."""
    with TemporaryDirectory(prefix="codex-reconnect-check-") as temp:
        home = Path(temp).resolve()
        app = ReconnectWindow(practice_home=home)
        app.attributes("-alpha", 0)
        outcome = [1]

        def check():
            if app.busy:
                app.after(50, check)
                return
            try:
                path = home / ".env"
                if not app.winfo_viewable() or app.snapshot is None or app.snapshot.path != path:
                    return
                if not Path(__file__).with_name("reconnect.ico").is_file():
                    return
                plan = repair.preview(app.snapshot)
                repair.commit(plan, app.detector)
                if app.detector().result != "match":
                    return
                repair.commit(repair.preview(app.detector(), True), app.detector)
                if path.exists() or scan_logs(home).state != "missing":
                    return
                outcome[0] = 0
            finally:
                app.destroy()

        app.after(320, check)
        app.after(15000, app.destroy)
        app.mainloop()
        return outcome[0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--practice", action="store_true", help="Use a disposable practice directory")
    parser.add_argument("--self-test", action="store_true", help="Test startup and temporary repair, then exit")
    args = parser.parse_args()
    if args.self_test:
        raise SystemExit(bundle_check())
    if args.practice:
        with TemporaryDirectory(prefix="codex-reconnect-practice-") as temp:
            ReconnectWindow(practice_home=Path(temp).resolve()).mainloop()
    else:
        ReconnectWindow().mainloop()
