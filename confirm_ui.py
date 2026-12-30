"""Local, themed confirmation dialog. This module never writes configuration."""
from pathlib import Path
import sys
import tkinter as tk

import customtkinter as ctk


def set_icon(window):
    icon = Path(__file__).with_name("reconnect.ico")
    if sys.platform == "win32" and icon.is_file():
        try:
            window.iconbitmap(str(icon))
        except (OSError, tk.TclError):
            pass  # The UI remains usable if only the source files were copied.


class ConfirmWindow(ctk.CTkToplevel):
    """Close, Escape and a plain Enter always leave the file untouched."""

    def __init__(self, parent, plan, colors):
        paper, ink, muted, line, panel, blue, amber = colors
        super().__init__(parent, fg_color=paper)
        self.attributes("-alpha", 0)
        self.transient(parent)
        self.resizable(False, False)
        set_icon(self)
        self.confirmed = False
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.bind("<Escape>", lambda event: self.destroy())
        t = parent.tr
        title = t("确认恢复", "Confirm undo") if plan.undo else t("确认修复", "Confirm repair")
        self.title(t("练习模式", "Practice") if parent.practice else "Codex Reconnect Fix")
        body = ctk.CTkFrame(self, fg_color=paper, corner_radius=0)
        body.pack(fill="both", expand=True, padx=22, pady=19)
        top = ctk.CTkFrame(body, fg_color=paper)
        top.pack(fill="x")
        parent.label(top, title, 20, bold=True).pack(side="left")
        badge = t(" 临时文件 ", " Temporary file ") if parent.practice else t(" 本机配置 ", " Local settings ")
        parent.label(top, badge, 12, blue if parent.practice else amber,
                     fg_color=panel, corner_radius=5).pack(side="right")

        if parent.practice:
            path = t("练习目录", "Practice folder") + r"\.env"
        else:
            path = str(plan.path)
        # A read-only field keeps long paths selectable without breaking the layout.
        field = ctk.CTkEntry(body, height=28, fg_color=paper, border_width=0,
                            corner_radius=0, text_color=muted, font=("Consolas", 13))
        field.insert(0, path)
        field.configure(state="readonly")
        field.pack(fill="x", pady=(4, 12))
        field.xview_moveto(1)
        table = ctk.CTkFrame(body, fg_color=panel, corner_radius=11,
                             border_width=1, border_color=line)
        table.pack(fill="x")
        for index, (key, current, target) in enumerate(plan.changes):
            if index:
                ctk.CTkFrame(table, height=1, fg_color=line).pack(fill="x", padx=14)
            parent.label(table, key, 13, ink, bold=True, face="Consolas").pack(
                anchor="w", padx=15, pady=(9, 0))
            for caption, value, color in (
                (t("当前", "From"), current, muted),
                (t("恢复为", "To") if plan.undo else t("改为", "To"), target, ink)
            ):
                row = ctk.CTkFrame(table, fg_color=panel, corner_radius=0)
                row.pack(fill="x", padx=15, pady=(1, 0 if color == muted else 9))
                parent.label(row, caption, 12, muted, width=62).pack(side="left")
                display = value if value else (t("未设置", "Not set") if value is None else t("空值", "Empty"))
                parent.label(row, display, 13, color, face="Consolas" if value else "Microsoft YaHei UI",
                             wraplength=318).pack(side="left")
        if plan.undo:
            if plan.after is None:
                note = t("将删除工具创建且未被改动的 .env，恢复到文件不存在的状态。",
                         "The unchanged .env created by this tool will be removed.")
            else:
                note = t("仅撤销上次改动的代理值，保留其他设置。",
                         "Undo the last proxy edit only. Keep all other settings.")
        else:
            note = t("只备份改动的代理值，保存在同目录的 reconnect-backups 文件夹。",
                     "Only changed proxy values are saved in the adjacent reconnect-backups folder.")
        if parent.practice:
            note += t("\n练习不会改动本机的 Codex 配置。",
                      "\nPractice does not change your Codex settings.")
        elif not plan.undo:
            note += t("\n请确认这是可信的 HTTP 代理。关闭它可能导致 Codex 无法联网。",
                      "\nConfirm you trust this HTTP proxy. Stopping it may disconnect Codex.")
            if parent.snapshot.env_conflict:
                note += t("\n启动环境中的代理变量仍可能影响连接。",
                          "\nInherited proxy settings may still affect connectivity.")
        parent.label(body, note, 12, muted, wraplength=410).pack(fill="x", pady=(12, 15))
        actions = ctk.CTkFrame(body, fg_color=paper)
        actions.pack(fill="x")
        self.apply_button = parent.button(actions, title, self.accept, primary=True)
        self.apply_button.pack(side="right")
        self.cancel_button = parent.button(actions, t("取消", "Cancel"), self.destroy)
        self.cancel_button.pack(side="right", padx=16)
        self.bind("<Return>", self.on_enter)
        self.bind("<Tab>", self.on_tab)
        self.bind("<Shift-Tab>", self.on_tab)
        self.cancel_button.configure(border_width=1, border_color=blue, width=84)
        self.focus_apply = False
        self.focus_color = blue
        self.update_idletasks()
        scale = ctk.ScalingTracker.get_window_scaling(self)
        height = round(self.winfo_reqheight() / scale) + 3
        width = 468
        left = parent.winfo_rootx() + (parent.winfo_width() - round(width * scale)) // 2
        top_y = parent.winfo_rooty() + (parent.winfo_height() - round(height * scale)) // 2
        # Native Tk window coordinates are physical pixels.
        self.geometry(f"{width}x{height}")
        self.update_idletasks()
        self.tk.call("wm", "geometry", self._w, f"+{left}+{max(32, top_y)}")

    def on_tab(self, event):
        self.focus_apply = not self.focus_apply
        self.cancel_button.configure(border_width=0 if self.focus_apply else 1)
        self.apply_button.configure(border_color=self.focus_color,
                                    border_width=2 if self.focus_apply else 0)
        return "break"

    def on_enter(self, event):
        if self.focus_apply:
            self.accept()
        else:
            self.destroy()
        return "break"

    def accept(self):
        self.confirmed = True
        self.destroy()

    def ask(self):
        self.deiconify()
        self.grab_set()
        self.lift()
        self.attributes("-alpha", 1)
        self.focus_set()
        self.wait_window()
        return self.confirmed
