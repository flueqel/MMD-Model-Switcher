"""Small, keyboard-friendly desktop dialogs shared by the portable and local builds."""

import tkinter as tk
from pathlib import Path
from tkinter import ttk, filedialog, messagebox
from . import language as lang
from .language import tr

INK, DARK, GRAY = "#142c40", "#10283e", "#496275"
TEAL, PALE, SUBTLE = "#00776c", "#e1f5ef", "#f1f5f9"
RED, WHITE, LINE = "#ad391e", "#ffffff", "#cfdae2"


def font(size=10, bold=False):
    family = dict(en="Segoe UI", ja="Yu Gothic UI", zh="Microsoft YaHei UI")[lang.code]
    return (family, size, "bold" if bold else "normal")


def short(value, n=80):
    value = str(value)
    return value if len(value) <= n else value[: n // 3] + " … " + value[-(n * 2 // 3 - 4) :]


def label(box, text="", size=10, color=INK, bold=False, **kw):
    return tk.Label(
        box, text=text, anchor="w", bg=box["bg"], fg=color, bd=0, font=font(size, bold), **kw
    )


def button(box, text, command, main=False, warn=False, **kw):
    color = RED if warn else TEAL
    return tk.Button(
        box,
        text=text,
        command=command,
        cursor="hand2",
        bd=0,
        relief="flat",
        font=font(10, main),
        padx=12,
        pady=7,
        highlightthickness=1,
        activebackground=color if main else "#dce7ef",
        takefocus=True,
        activeforeground=WHITE if main else INK,
        highlightcolor=TEAL,
        bg=color if main else "#e7eef4",
        fg=WHITE if main else INK,
        disabledforeground="#bad2d2" if main else "#8698a8",
        **kw,
    )


def choice(box, text, value, var, command, danger=False):
    selected = value == var.get()
    c = RED if danger else TEAL
    return tk.Radiobutton(
        box,
        indicatoron=False,
        value=value,
        variable=var,
        command=command,
        text=text,
        bg=SUBTLE,
        fg=(WHITE if selected else INK),
        selectcolor=c,
        anchor="center",
        activebackground=(c if selected else "#dae5eb"),
        activeforeground=(WHITE if selected else INK),
        padx=13,
        pady=5,
        font=font(10, True),
        cursor="hand2",
        bd=0,
        highlightthickness=0,
        relief="flat",
        offrelief="flat",
    )


def bar(box, bg=None, x=0, y=0):
    return tk.Frame(box, bg=bg or box["bg"], padx=x, pady=y)


def dialog(parent, title):
    d = tk.Toplevel(parent)
    d.withdraw()
    d.transient(parent)
    d.title(title)
    d.configure(bg=WHITE)
    d.bind("<Escape>", lambda e: d.destroy())
    return d


def show(parent, d):
    d.update_idletasks()
    screen_w, screen_h = d.winfo_screenwidth(), d.winfo_screenheight()
    w = min(screen_w - 32, max(parent.winfo_width() - 30, d.winfo_reqwidth()))
    h = min(screen_h - 110, d.winfo_reqheight())
    x = max(0, min(parent.winfo_rootx() + (parent.winfo_width() - w) // 2, screen_w - w - 16))
    y = max(0, min(parent.winfo_rooty() + (parent.winfo_height() - h) // 2, screen_h - h - 92))
    d.geometry(f"{w}x{h}+{x}+{y}")
    d.minsize(min(w, 600), min(h, 340))
    d.deiconify()
    d.wait_visibility()
    d.grab_set()
    d.focus_set()
    parent.wait_window(d)


def report(parent, title, content, action=None, danger=False):
    """Cancellation is the default. Closing this window never approves a write."""
    d = dialog(parent, title)
    heading = bar(d, RED if danger else DARK, 20, 13)
    heading.pack(fill="x")
    label(heading, title, 13, WHITE, True).pack(fill="x")
    foot = bar(d, SUBTLE, 16, 12)
    foot.pack(side="bottom", fill="x")
    approved = False

    def accept():
        nonlocal approved
        approved = True
        d.destroy()

    if action:
        button(foot, action, accept, True, danger).pack(side="right")
    close = tr("取消", "Cancel", "キャンセル") if action else tr("关闭", "Close", "閉じる")
    button(foot, close, d.destroy).pack(side="right", padx=10)
    body = bar(d, WHITE, 18, 13)
    body.pack(fill="both", expand=True)
    text = tk.Text(
        body,
        font=font(),
        width=68,
        height=17,
        wrap="char",
        relief="flat",
        bg=WHITE,
        fg=INK,
        spacing1=2,
        spacing3=3,
        selectbackground=TEAL,
    )
    scroll = ttk.Scrollbar(body, orient="vertical", command=text.yview)
    text.configure(yscrollcommand=scroll.set)
    scroll.pack(fill="y", side="right")
    text.pack(fill="both", expand=True)
    text.tag_configure("warn", foreground=RED)
    text.tag_configure("title", foreground=TEAL, font=font(10, True))
    for line in content.splitlines():
        tag = "warn" if line.startswith("!") else "title" if line.startswith("◆") else ""
        text.insert("end", line + "\n", tag)
    text.configure(state="disabled")
    show(parent, d)
    return approved


class Picker:
    """A single click toggles one project. Adding a folder preserves existing exclusions."""

    def __init__(self, parent, profile, paths, previous, initial):
        self.profile = profile
        self.initial = initial
        self.paths = list(dict.fromkeys(paths))
        self.checked = set(previous or ()) & set(self.paths)
        self.result = None
        d = self.root = dialog(parent, tr("批量工程", "Batch projects", "一括処理"))
        heading = bar(d, DARK, 18, 12)
        heading.pack(fill="x")
        label(
            heading,
            tr("勾选要换模的工程", "Select projects", "対象プロジェクトを選択"),
            13,
            WHITE,
            True,
        ).pack(side="left")
        self.count = label(heading, "", 10, "#b8eee5", True)
        self.count.pack(side="right")
        tools = bar(d, WHITE, 15, 11)
        tools.pack(fill="x")
        all_text = profile.select_label()
        button(tools, all_text, self.all).pack(side="left")
        button(tools, tr("清空选择", "Clear", "選択解除"), self.none).pack(side="left", padx=7)
        button(tools, tr("添加工程…", "Add files…", "ファイル追加…"), self.add_files).pack(side="right")
        button(tools, tr("添加文件夹…", "Add folder…", "フォルダー追加…"), self.add_folder).pack(
            side="right", padx=7
        )
        foot = bar(d, SUBTLE, 16, 12)
        foot.pack(side="bottom", fill="x")
        self.ok = button(foot, "", self.accept, True)
        self.ok.pack(side="right")
        button(foot, tr("取消", "Cancel", "キャンセル"), d.destroy).pack(side="right", padx=8)
        label(
            foot,
            tr(
                "单击切换，空格键也可以。",
                "Click a row or press Space to toggle.",
                "行をクリック、またはスペースで切替。",
            ),
            9,
            GRAY,
        ).pack(side="left")
        frame = bar(d, WHITE, 16)
        frame.pack(fill="both", expand=True, pady=(0, 12))
        self.tree = tree = ttk.Treeview(
            frame,
            columns=("check", "name", "location"),
            show="headings",
            height=13,
            selectmode="browse",
        )
        for key, title, width in zip(
            ("check", "name", "location"),
            ("✓", tr("工程", "Project", "プロジェクト"), tr("所在目录", "Folder", "フォルダー")),
            (48, 300, 355),
        ):
            tree.heading(key, text=title, anchor="w" if key != "check" else "center")
            tree.column(
                key, width=width, stretch=key != "check", anchor="w" if key != "check" else "center"
            )
        tree.tag_configure("yes", background="#edfaf6", foreground=INK)
        tree.tag_configure("no", background=WHITE, foreground=GRAY)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(fill="y", side="right")
        self.info = label(frame, "", 9, GRAY)
        self.info.pack(side="bottom", fill="x", pady=(9, 0))
        tree.pack(fill="both", expand=True)
        tree.bind("<ButtonRelease-1>", lambda e: self.toggle(tree.identify_row(e.y)))
        tree.bind("<space>", lambda e: self.toggle(tree.focus()))
        tree.bind("<<TreeviewSelect>>", self.path_hint)
        self.refresh()
        show(parent, d)

    def path_hint(self, *_):
        item = self.tree.focus()
        if item:
            self.info.configure(text=short(self.paths[int(item)], 76))

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        for i, p in enumerate(self.paths):
            self.tree.insert("", "end", iid=str(i))
            self.paint(i)
        self.info.configure(
            text=tr(
                "可多选 PMM。添加文件夹时只读取当前层。",
                "Select several PMMs, or add a folder without subfolders.",
                "複数の PMM を追加できます。サブフォルダーは対象外です。",
            )
        )
        self.update()

    def paint(self, i):
        p = self.paths[i]
        on = p in self.checked
        self.tree.item(
            str(i),
            values=("☑" if on else "☐", self.profile.title(p), short(p.parent, 42)),
            tags=("yes" if on else "no",),
        )

    def update(self):
        n = len(self.checked)
        self.count.configure(text=tr("已选", "Selected", "選択済み") + f"   {n} / {len(self.paths)}")
        self.ok.configure(
            text=tr(f"使用这 {n} 份", f"Use selection ({n})", f"{n} 件を使用"),
            state="normal" if n else "disabled",
        )

    def toggle(self, item):
        if item:
            i = int(item)
            self.checked.symmetric_difference_update([self.paths[i]])
            self.paint(i)
            self.update()

    def all(self):
        self.checked = {p for p in self.paths if not self.profile.exclude(p)}
        self.refresh()

    def none(self):
        self.checked.clear()
        self.refresh()

    def add_files(self):
        files = filedialog.askopenfilenames(
            parent=self.root,
            title=tr("添加工程", "Add projects", "プロジェクトを追加"),
            initialdir=self.initial,
            filetypes=[("PMM", "*.pmm")],
        )
        if files:
            self.add([Path(f) for f in files], True)

    def add_folder(self):
        folder = filedialog.askdirectory(
            parent=self.root,
            title=tr("添加文件夹", "Add folder", "フォルダーを追加"),
            initialdir=self.initial,
        )
        if folder:
            self.add(sorted(f for f in Path(folder).glob("*.pmm") if f.is_file()), False)

    def add(self, files, explicit):
        if not files:
            messagebox.showinfo(
                "PMM",
                tr("没有找到 PMM。", "No PMM files found.", "PMM が見つかりません。"),
                parent=self.root,
            )
            return
        for p in files:
            if p not in self.paths:
                self.paths.append(p)
            elif not explicit:
                continue
            if not self.profile.exclude(p):
                self.checked.add(p)
        self.initial = files[0].parent
        self.refresh()
        self.tree.see(str(self.paths.index(files[-1])))

    def accept(self):
        self.result = (self.paths, [p for p in self.paths if p in self.checked])
        self.root.destroy()
