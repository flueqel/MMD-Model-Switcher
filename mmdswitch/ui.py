"""Portable desktop interface. Parsing and disk operations run off the Tk thread."""

from __future__ import annotations

import json
import os
import sys
import threading
import subprocess
import tkinter as tk
from pathlib import Path
from queue import Queue, Empty
from tkinter import ttk, messagebox, filedialog

from . import VERSION, core, language as lang, pmm, workflow
from .language import tr
from .widgets import (
    INK,
    DARK,
    GRAY,
    TEAL,
    PALE,
    SUBTLE,
    RED,
    WHITE,
    LINE,
    Picker,
    font,
    label,
    button,
    choice,
    bar,
    short,
    report,
)


def settings_path():
    exe = Path(sys.executable if getattr(sys, "frozen", False) else sys.argv[0])
    return exe.resolve().with_suffix(".settings.json")


def read_prefs():
    try:
        obj = json.loads(settings_path().read_text("utf-8"))
        if isinstance(obj, dict):
            return {k: v for k, v in obj.items() if k in ("language", "mmd") and isinstance(v, str)}
    except (OSError, ValueError):
        pass
    return {}


def paths_in(folder, ext):
    try:
        return sorted(
            (p for p in folder.glob("*." + ext) if p.is_file()),
            key=lambda p: p.stat().st_mtime_ns,
            reverse=True,
        )
    except OSError:
        return []


def unique_labels(items):
    rows = {}
    for title, path in items:
        name = title
        n = 1
        while name in rows and path != rows[name]:
            n += 1
            name = f"{title}  ({n})"
        rows[name] = path
    return rows


class App:
    def __init__(self, root, profile, args, prefs):
        self.root, self.profile, self.prefs = root, profile, prefs
        self.queue = Queue()
        self.cancel = threading.Event()
        self.busy = False
        self.serial = 0
        self.project = None
        self.index = 0
        self.out = None
        self.details = ""
        self.warn = False
        self.phase = "idle"
        self.manual = False
        self.batch = False
        self.fx = 0
        self.write = tk.StringVar(value="copy")
        self.extra_models = []
        self.extra_projects = []
        self.target = None
        self.source = None
        self.folder = profile.copy_dir
        self.selection = None
        self.listed = []
        self.explicit_mmd = False
        sources = []
        for arg in args:
            p = Path(arg).absolute()
            if p.suffix.lower() == ".pmm":
                sources.append(p)
            elif p.suffix.lower() in (".pmx", ".pmd"):
                self.target = p
                self.extra_models.append(p)
            elif p.is_dir():
                self.folder = p
        saved = Path(prefs["mmd"]) if prefs.get("mmd") else None
        if saved and saved.name.lower() == core.MMD_EXE.lower() and saved.is_file():
            self.mmd = saved
            self.explicit_mmd = True
        else:
            self.mmd = core.discover(
                [profile.home, *[p.parent for p in sources], settings_path().parent]
            )
        if len(sources) > 1:
            self.batch = True
            self.listed = list(dict.fromkeys(sources))
            self.selection = [p for p in self.listed if not profile.exclude(p)]
        elif sources:
            self.source = sources[0]
            self.extra_projects = sources
        self.title = "MMD Model Switcher" + ("  ·  Local" if profile.local else "")
        root.title(self.title)
        root.configure(bg=WHITE)
        root.report_callback_exception = self.error
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.draw()
        root.after(75, self.poll)
        if self.source:
            self.load()
        elif self.batch:
            root.after(200, self.pick_batch)

    def error(self, typ, exc, tb):
        messagebox.showerror(self.title, workflow.describe(exc), parent=self.root)

    def store(self):
        try:
            settings_path().write_text(
                json.dumps(self.prefs, ensure_ascii=False, indent=2), encoding="utf8"
            )
        except OSError:
            self.hint.configure(
                text=tr(
                    "目录不可写，设置仅对本次生效。",
                    "Read-only folder. Settings apply to this session.",
                    "保存先が読み取り専用のため設定は今回のみ有効です。",
                )
            )

    def language(self, code):
        if self.busy or lang.code == code:
            return
        lang.use(code)
        self.prefs["language"] = code
        self.draw()
        self.store()

    def initial(self, model=False):
        p = self.target if model else self.source
        if p and p.parent.is_dir():
            return p.parent
        if self.mmd:
            folder = self.mmd.parent / "UserFile" / ("Model" if model else "Save")
            if folder.is_dir():
                return folder
        return Path.home()

    def recent(self):
        official = self.profile.projects()
        recent = []
        if self.mmd:
            base = self.mmd.parent / "UserFile/Save"
            recent = paths_in(base, "pmm")
            if self.profile.local:
                recent = paths_in(base / "Swap", "pmm")[:8] + recent
        return list(dict.fromkeys(self.extra_projects + recent[:5] + official + recent))

    def draw(self):
        root = self.root
        for w in root.winfo_children():
            w.destroy()
        root.option_add("*TCombobox*Listbox.font", font())
        root.option_add("*TCombobox*Listbox.selectBackground", TEAL)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(
            "Treeview",
            font=font(),
            rowheight=round(root.winfo_fpixels("1i") * 0.32),
            bordercolor=LINE,
            background=WHITE,
            fieldbackground=WHITE,
        )
        style.configure("Treeview.Heading", font=font(9, True), padding=6, background=SUBTLE)
        style.map("Treeview", background=[("selected", "#cbeae5")], foreground=[("selected", INK)])
        style.configure(
            "TCombobox",
            padding=6,
            arrowsize=15,
            arrowcolor=INK,
            foreground=INK,
            background=SUBTLE,
            bordercolor=LINE,
            lightcolor=LINE,
            darkcolor=LINE,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("disabled", SUBTLE), ("readonly", WHITE)],
            selectbackground=[("readonly", WHITE)],
            selectforeground=[("readonly", INK)],
            bordercolor=[("focus", TEAL)],
        )
        style.configure(
            "Horizontal.TProgressbar",
            background=TEAL,
            borderwidth=0,
            lightcolor=TEAL,
            darkcolor=TEAL,
            troughcolor=LINE,
            thickness=5,
        )
        self.controls = []
        self.combos = []

        def btn(parent, text, cmd):
            w = button(parent, text, cmd)
            self.controls.append(w)
            return w

        header = bar(root, DARK, 21, 12)
        header.pack(fill="x")
        mark = tk.Canvas(header, width=36, height=36, bg=DARK, bd=0, highlightthickness=0)
        mark.pack(side="left", padx=(0, 11))
        mark.create_line(2, 12, 33, 12, fill="#5de1c0", width=4, arrow="last", arrowshape=(10, 11, 5))
        mark.create_line(34, 24, 2, 24, fill=WHITE, width=4, arrow="last", arrowshape=(10, 11, 5))
        label(header, "MMD Model Switcher", 15, WHITE, True).pack(side="left")
        label(header, ("LOCAL  ·  " if self.profile.local else "") + VERSION, 9, "#91d8cd", True).pack(
            side="left", padx=12
        )
        for code, name in reversed(list(zip(lang.CODES, lang.NAMES))):
            w = btn(header, name, lambda code=code: self.language(code))
            w.configure(
                bg=TEAL if code == lang.code else DARK,
                fg=WHITE,
                activebackground="#315069",
                activeforeground=WHITE,
                padx=9,
                pady=4,
                font=font(9, code == lang.code),
            )
            w.pack(side="right", padx=1)
        body = bar(root, WHITE, 22, 6)
        body.pack(fill="x")
        body.columnconfigure(0, weight=1)

        def section(row, num, text):
            head = bar(body)
            head.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(7, 4))
            label(head, num, 10, TEAL, True).pack(side="left", padx=(0, 10))
            label(head, text, 11, INK, True).pack(side="left")
            return head

        def field(row, event, span=1):
            w = ttk.Combobox(body, state="readonly", font=font(), height=12, width=43)
            w.grid(row=row, column=0, columnspan=span, sticky="ew")
            w.bind("<<ComboboxSelected>>", event)
            self.combos.append(w)
            return w

        def hint(row):
            w = label(body, " ", 9, GRAY)
            w.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(2, 0))
            return w

        first = section(0, "01", tr("选择工程", "Project", "プロジェクト"))
        self.batch_btn = btn(first, "", self.toggle_batch)
        self.batch_btn.configure(pady=3, fg=TEAL, bg=PALE, font=font(9, True))
        self.batch_btn.pack(side="right")
        self.src = field(1, self.choose_source)
        self.open_src = btn(body, "", self.browse_source)
        self.open_src.grid(row=1, column=1, padx=(10, 0), sticky="ew")
        self.src_hint = hint(2)
        section(3, "02", tr("要替换的角色", "Model to replace", "差し替えるモデル"))
        self.slot = field(4, self.choose_slot, 2)
        self.slot_hint = hint(5)
        section(6, "03", tr("新模型", "New model", "新しいモデル"))
        self.dest = field(7, self.choose_model)
        btn(body, tr("浏览模型…", "Browse model…", "モデルを参照…"), self.browse_model).grid(
            row=7, column=1, padx=(10, 0), sticky="ew"
        )
        self.dest_hint = hint(8)
        options = bar(body)
        options.grid(row=9, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        label(options, tr("特效", "Effects", "エフェクト"), 10, GRAY).pack(side="left", padx=(0, 10))
        self.effects = ttk.Combobox(
            options,
            state="readonly",
            width=21,
            font=font(),
            values=[
                tr("自动适配", "Automatic", "自動"),
                tr("按材质名匹配", "Match material names", "材質名で照合"),
                tr("保留原材质编号", "Keep material indices", "元の材質番号を維持"),
                tr("新模型的 EMD / FX", "New model EMD / FX", "新モデルの EMD / FX"),
            ],
        )
        self.effects.current(self.fx)
        self.effects.bind("<<ComboboxSelected>>", self.choose_effect)
        self.effects.pack(side="left")
        self.combos.append(self.effects)
        self.pick_mmd = btn(options, "", self.browse_mmd)
        self.pick_mmd.pack(side="right")
        self.mmd_label = label(options, "", 9, GRAY)
        self.mmd_label.pack(side="right", padx=8)
        dest = section(10, "04", tr("保存方式", "Save mode", "保存方法"))
        self.over = choice(
            dest,
            tr("覆盖原工程", "Overwrite original", "元のファイルを上書き"),
            "overwrite",
            self.write,
            self.change_output,
            True,
        )
        self.copy = choice(
            dest, tr("生成副本", "Create copy", "コピーを作成"), "copy", self.write, self.change_output
        )
        self.over.pack(side="right")
        self.copy.pack(side="right", padx=(0, 4))
        self.controls.extend([self.over, self.copy])
        self.location = label(body, "", 9, GRAY)
        self.location.grid(row=11, column=0, sticky="ew", pady=5)
        self.folder_btn = btn(
            body, tr("更改目录…", "Output folder…", "保存先を変更…"), self.browse_folder
        )
        self.folder_btn.grid(row=11, column=1, padx=(10, 0), sticky="ew")
        ttk.Separator(root, orient="horizontal").pack(fill="x", pady=(4, 0))
        footer = bar(root, SUBTLE, 22, 11)
        footer.pack(fill="both", expand=True)
        self.status = label(footer, "", 11, TEAL, True)
        self.status.pack(fill="x")
        self.hint = label(footer, "", 9, GRAY)
        self.hint.pack(fill="x", pady=(2, 7))
        self.progress = ttk.Progressbar(footer, mode="determinate", maximum=100)
        self.progress.pack(fill="x")
        actions = bar(footer)
        actions.pack(fill="x", pady=(10, 0))
        self.start = button(actions, "", self.run, True)
        self.start.pack(side="right")
        self.launch = btn(actions, tr("用 MMD 打开", "Open in MMD", "MMD で開く"), self.open_result)
        self.launch.pack(side="right", padx=(0, 7))
        self.log = btn(actions, tr("详情", "Details", "詳細"), self.view_log)
        self.log.pack(side="left")
        self.open_dir = btn(actions, tr("打开目录", "Show folder", "保存先を開く"), self.show_folder)
        self.open_dir.pack(side="left", padx=7)
        self.backup_btn = btn(actions, tr("备份", "Backups", "バックアップ"), self.open_backup)
        self.backup_btn.pack(side="left")
        self.populate()
        self.refresh()
        root.update_idletasks()
        width = max(root.winfo_reqwidth(), int(root.winfo_fpixels("1i") * 7.65))
        height = root.winfo_reqheight()
        root.minsize(width, height)
        root.geometry(f"{width}x{height}")

    def populate(self):
        self.films = unique_labels((self.profile.title(p), p) for p in self.recent())
        self.src.configure(values=list(self.films))
        self.src.set(
            next(
                (n for n, p in self.films.items() if p == self.source),
                tr("选择或浏览 PMM 工程", "Select or browse for a PMM", "PMM を選択または参照"),
            )
        )
        if self.batch:
            self.src.set(
                tr("已选工程", "Selected projects", "選択済み") + f"   {len(self.selection or [])}"
            )
        values = list(self.profile.presets().items())
        existing = {p for _, p in values}
        values.extend((p.name, p) for p in self.extra_models if p not in existing)
        if not self.batch:
            values.append(
                (
                    tr(
                        "让 MMD 打开时手动重选（仅副本）",
                        "Relink in MMD (copy only)",
                        "MMD で選び直す（コピーのみ）",
                    ),
                    None,
                )
            )
        self.actors = unique_labels(values)
        self.dest.configure(values=list(self.actors))
        self.dest.set(
            next(
                (n for n, p in self.actors.items() if p == self.target and (p or self.manual)),
                tr("浏览 PMX 或 PMD 模型", "Browse for a PMX or PMD", "PMX または PMD を参照"),
            )
        )
        if self.batch:
            self.slot.set(
                tr(
                    "自动匹配每份工程中唯一符合的角色",
                    "Auto-select the only matching skeleton in each project",
                    "ボーン構成が一致するモデルを自動選択",
                )
            )
        elif self.project:
            items = [
                f"{i+1:02d}    {m.name}   ·   {Path(m.path).name}"
                for i, m in enumerate(self.project.models)
            ]
            self.slot.configure(values=items)
            self.slot.current(self.index)
        else:
            self.slot.set(
                tr(
                    "选择工程后显示角色与道具",
                    "Models and props appear after loading a project",
                    "プロジェクトを選ぶとモデルと小物が表示されます",
                )
            )

    def refresh(self):
        if self.manual:
            self.write.set("copy")
        replace = self.write.get() == "overwrite"
        self.copy.configure(
            fg=INK if replace else WHITE,
            activeforeground=INK if replace else WHITE,
            activebackground=SUBTLE if replace else TEAL,
        )
        self.over.configure(
            fg=WHITE if replace else RED,
            activeforeground=WHITE if replace else RED,
            activebackground=RED if replace else SUBTLE,
        )
        self.batch_btn.configure(
            text=(
                tr("返回单个工程", "Single project", "個別に戻る")
                if self.batch
                else tr("批量换模…", "Batch mode…", "一括処理…")
            )
        )
        self.open_src.configure(
            text=(
                tr("修改清单…", "Edit selection…", "選択を変更…")
                if self.batch
                else tr("浏览工程…", "Browse PMM…", "PMM を参照…")
            )
        )
        self.src_hint.configure(
            text=(
                tr(
                    "仅处理勾选项，可添加文件或文件夹。",
                    "Only checked files are processed. Add files or folders.",
                    "選択したファイルだけを処理します。",
                )
                if self.batch
                else (
                    short(self.source, 75)
                    if self.source
                    else tr(
                        "读取磁盘上的版本。请先在 MMD 中保存修改。",
                        "Save any edits in MMD first. Only files on disk are read.",
                        "先に MMD で作業中の変更を保存してください。",
                    )
                )
            )
        )
        if self.batch:
            note = tr(
                "遇到多人匹配、不匹配或需要转移动作的工程会跳过。",
                "Skips ambiguous matches and projects requiring track transfer.",
                "候補が複数ある場合やトラックの転送が必要な場合はスキップします。",
            )
        elif self.project:
            m = self.project.models[self.index]
            note = (
                f"F{self.project.frame}   ·   {len(m.bones)} "
                + tr("骨骼", "bones", "ボーン")
                + f"   ·   {len(m.morphs)} "
                + tr("表情", "morphs", "モーフ")
                + "    "
                + short(m.path, 47)
            )
        else:
            note = " "
        self.slot_hint.configure(text=note)
        self.dest_hint.configure(
            text=(
                short(self.target, 76)
                if self.target
                else (
                    tr(
                        "生成副本后在 MMD 中重新指定模型。",
                        "Relink the missing model when you open the copy in MMD.",
                        "コピーを開いたら MMD でモデルを選び直してください。",
                    )
                    if self.manual
                    else tr(
                        "无需移动原模型或更改文件名。",
                        "No need to move or rename your original model.",
                        "元のモデルの移動や名前の変更は不要です。",
                    )
                )
            )
        )
        self.pick_mmd.configure(text=tr("选择 MMD…", "Locate MMD…", "MMD を指定…"))
        self.mmd_label.configure(
            text=(
                tr("已检测到 MMD", "MMD found", "MMD 検出済み")
                if self.mmd
                else tr("可选", "Optional", "任意")
            ),
            fg=TEAL if self.mmd else GRAY,
        )
        if replace:
            text = tr(
                "先备份到原目录下的 MMD_Backups，再覆盖 PMM 和配套 EMM。",
                "PMM and EMM will be backed up in MMD_Backups first.",
                "先に MMD_Backups に PMM と EMM をバックアップします。",
            )
        else:
            text = (
                short(self.folder, 52)
                if self.folder
                else tr(
                    "保存在各原工程旁，重名自动编号。",
                    "Next to each original, with automatic numbering.",
                    "元のファイルと同じ場所に保存し、重複時は連番を付けます。",
                )
            )
        self.location.configure(text=text, fg=RED if replace else GRAY)
        if self.phase == "idle":
            ready = self.ready()
            self.status.configure(
                text=(
                    tr("可以检查了", "Ready to review", "確認できます")
                    if ready
                    else tr(
                        "请选择工程和新模型",
                        "Select a project and a new model",
                        "プロジェクトと新しいモデルを選択",
                    )
                ),
                fg=TEAL,
            )
            self.hint.configure(
                text=(
                    tr(
                        "确认清单后才会写入。",
                        "No changes are made until you confirm.",
                        "確認するまで書き込みません。",
                    )
                    if ready
                    else tr(
                        "也可将工程和模型一起拖到程序图标上。",
                        "You can also drop a PMM and model onto the app icon.",
                        "PMM とモデルをアプリのアイコンにドロップすることもできます。",
                    )
                )
            )
        elif self.phase == "loading":
            self.say(tr("正在读取…", "Reading project…", "読み込み中…"), self.source.name)
        elif self.phase == "done":
            self.summary()
        elif self.phase == "error":
            self.say(tr("无法完成", "Unable to continue", "処理できません"), self.details, True)
        self.locks()

    def ready(self):
        return bool((self.selection if self.batch else self.project) and (self.target or self.manual))

    def locks(self):
        ow = self.write.get() == "overwrite"
        for w in self.controls:
            w.configure(state="disabled" if self.busy else "normal")
        for w, lock in (
            (self.src, self.batch),
            (self.slot, self.batch or not self.project),
            (self.dest, not self.actors),
            (self.effects, self.manual),
        ):
            w.configure(state="disabled" if self.busy or lock else "readonly")
        for w, lock in (
            (self.folder_btn, ow),
            (self.over, self.manual),
            (self.log, not self.details),
            (self.launch, not self.out or len(self.out.outputs) != 1 or not self.mmd),
            (self.backup_btn, not self.out or not self.out.backups),
            (self.open_dir, not self.out or not self.out.outputs),
        ):
            if lock:
                w.configure(state="disabled")
        if self.busy:
            self.start.configure(text=tr("停止", "Stop", "停止"), state="normal", bg=RED)
        else:
            self.start.configure(
                text=(
                    tr("检查并覆盖…", "Review overwrite…", "上書き確認…")
                    if ow
                    else tr("检查并生成…", "Review copies…", "コピー確認…")
                ),
                state="normal" if self.ready() else "disabled",
                bg=RED if ow else TEAL,
            )

    def say(self, a, b, warning=False):
        self.status.configure(text=short(a, 60), fg=RED if warning else TEAL)
        self.hint.configure(text=short(str(b).splitlines()[0] if b else "", 75))

    def reset(self):
        self.out = None
        self.details = ""
        self.phase = "idle"
        self.progress["value"] = 0
        self.refresh()

    def change_output(self):
        self.reset()

    def browse_mmd(self):
        f = filedialog.askopenfilename(
            parent=self.root,
            title=tr("选择 MMD 程序", "Locate MMD", "MMD を指定"),
            initialdir=self.mmd.parent if self.mmd else self.initial(),
            filetypes=[("MikuMikuDance", core.MMD_EXE)],
        )
        if f:
            if Path(f).name.lower() != core.MMD_EXE.lower():
                raise ValueError(core.MMD_EXE)
            self.mmd = Path(f)
            self.explicit_mmd = True
            self.prefs["mmd"] = str(self.mmd)
            self.populate()
            self.refresh()
            self.store()

    def browse_source(self):
        if self.batch:
            return self.pick_batch()
        f = filedialog.askopenfilename(
            parent=self.root,
            initialdir=self.initial(),
            title=tr("选择工程", "Select project", "プロジェクトを選択"),
            filetypes=[("PMM", "*.pmm")],
        )
        if f:
            self.source = Path(f)
            if self.source not in self.extra_projects:
                self.extra_projects.insert(0, self.source)
            self.load()

    def choose_source(self, *_):
        self.source = self.films[self.src.get()]
        self.load()

    def load(self):
        self.serial += 1
        serial, source = self.serial, self.source
        self.project = None
        if source and not self.explicit_mmd:
            self.mmd = (
                core.discover([source.parent, self.profile.home, settings_path().parent]) or self.mmd
            )
        self.populate()
        self.reset()
        if not source:
            return
        self.phase = "loading"
        self.refresh()

        def read():
            try:
                project = pmm.read(source)
                if not project.models:
                    raise ValueError(
                        tr("工程中没有模型。", "No models in this project.", "モデルがありません。")
                    )
                self.queue.put(("load", serial, project, ""))
            except Exception as e:
                self.queue.put(("load", serial, None, workflow.describe(e)))

        threading.Thread(target=read, daemon=True).start()

    def choose_slot(self, *_):
        self.index = self.slot.current()
        self.reset()

    def browse_model(self):
        f = filedialog.askopenfilename(
            parent=self.root,
            initialdir=self.initial(True),
            title=tr("选择新模型", "Choose a model", "モデルを選択"),
            filetypes=[("PMX / PMD", "*.pmx *.pmd"), ("PMX", "*.pmx"), ("PMD", "*.pmd")],
        )
        if f:
            self.target = Path(f)
            self.manual = False
            if self.target not in self.extra_models:
                self.extra_models.insert(0, self.target)
            self.populate()
            self.reset()

    def choose_model(self, *_):
        self.target = self.actors[self.dest.get()]
        self.manual = self.target is None
        self.reset()

    def choose_effect(self, *_):
        self.fx = self.effects.current()
        self.reset()

    def browse_folder(self):
        name = filedialog.askdirectory(
            parent=self.root,
            title=tr("副本目录", "Output folder", "コピーの保存先"),
            initialdir=self.folder if self.folder and self.folder.exists() else self.initial(),
        )
        if name:
            self.folder = Path(name)
            self.reset()

    def toggle_batch(self):
        if self.batch:
            self.batch = False
            self.load()
        else:
            self.pick_batch()

    def pick_batch(self):
        initial = self.initial()
        paths = self.listed or self.profile.projects()
        if not self.profile.local and not self.listed:
            paths = self.recent()
        selected = self.selection
        if selected is None:
            selected = (
                [p for p in paths if not self.profile.exclude(p)]
                if self.profile.local
                else [self.source] if self.source else []
            )
        if self.source and self.source not in paths:
            paths = [self.source] + paths
        result = Picker(self.root, self.profile, paths, selected, initial).result
        if result:
            self.serial += 1
            self.batch = True
            self.manual = False
            self.listed, self.selection = result
            self.populate()
            self.reset()

    def run(self):
        if self.busy:
            self.cancel.set()
            self.start.configure(state="disabled")
            self.say(
                tr("正在停止…", "Stopping…", "停止中…"),
                tr(
                    "等待当前文件完成。",
                    "Finishing the current file.",
                    "処理中のファイルを完了します。",
                ),
            )
            return
        if not self.ready():
            return
        sources = self.selection if self.batch else [self.source]
        index = None if self.batch else self.index
        expected = None if self.batch else core.identity(self.project.models[index])
        jobs = [
            core.Job(
                f,
                self.target,
                index,
                expected,
                self.folder,
                self.write.get() == "overwrite",
                ("auto", "names", "scene", "model")[self.fx],
                self.mmd.parent if self.mmd else None,
            )
            for f in sources
        ]
        self.cancel.clear()
        self.reset()
        self.busy = True
        self.locks()

        def progress(saving, i, total, name):
            self.queue.put(("progress", saving, i, total, name))

        def approve(*args):
            event = threading.Event()
            self.queue.put(("confirm", args, event))
            event.wait()
            return not self.cancel.is_set()

        def work():
            try:
                outcome = workflow.run(jobs, self.profile, self.cancel, progress, approve)
                self.queue.put(("finish", outcome))
            except Exception as e:
                self.queue.put(("error", workflow.describe(e)))

        threading.Thread(target=work, daemon=False).start()

    def poll(self):
        try:
            while True:
                op, *args = self.queue.get_nowait()
                if op == "load":
                    serial, project, err = args
                    if serial != self.serial or self.batch:
                        continue
                    if err:
                        self.phase = "error"
                        self.details = err
                    else:
                        self.project = project
                        self.index = next(
                            (
                                i
                                for i, m in enumerate(project.models)
                                if "センター".encode("cp932") in m.bones
                            ),
                            0,
                        )
                        self.phase = "idle"
                        self.populate()
                    self.refresh()
                elif op == "progress":
                    save, i, n, name = args
                    self.progress["value"] = (50 if save else 0) + 50 * i / n
                    self.say(
                        (
                            tr("正在保存", "Saving", "保存中")
                            if save
                            else tr("正在检查", "Checking", "確認中")
                        )
                        + f"   {i+1} / {n}",
                        name,
                    )
                elif op == "confirm":
                    params, event = args
                    yes = False
                    try:
                        if not self.cancel.is_set():
                            yes = report(self.root, *params)
                    finally:
                        if not yes:
                            self.cancel.set()
                        event.set()
                elif op == "finish":
                    self.busy = False
                    self.out = args[0]
                    self.details = self.out.log
                    self.phase = "done"
                    if self.out.outputs and self.write.get() == "overwrite":
                        self.write.set("copy")
                        if not self.batch:
                            self.project = pmm.read(self.out.outputs[0])
                            self.populate()
                    self.refresh()
                    if not self.out.cancelled and len(self.out.outputs) < self.out.total:
                        self.view_log()
                elif op == "error":
                    self.busy = False
                    self.phase = "error"
                    self.details = args[0]
                    self.refresh()
                    self.view_log()
        except Empty:
            pass
        finally:
            self.root.after(90, self.poll)

    def summary(self):
        n = len(self.out.outputs)
        self.progress["value"] = 100 * n / self.out.total
        if self.out.cancelled:
            self.say(
                tr(
                    f"已取消，完成 {n} 份",
                    f"Cancelled. Saved {n}.",
                    f"キャンセルしました。保存済み {n} 件",
                ),
                tr(
                    "未处理的文件保持原样。",
                    "Remaining files untouched.",
                    "未処理のファイルに変更はありません。",
                ),
            )
        else:
            a = (
                tr("已覆盖并备份", "Overwritten with backup", "バックアップして上書き済み")
                if self.out.backups
                else tr("已生成副本", "Copies created", "コピー作成済み")
            )
            problem = n != self.out.total
            b = (
                tr(
                    "部分工程未保存，请查看详情。",
                    "Some files skipped. See Details.",
                    "未保存の項目があります。詳細を確認してください。",
                )
                if problem
                else (
                    str(self.out.outputs[0])
                    if n == 1
                    else tr(
                        "点击详情查看全部路径。",
                        "See Details for all paths.",
                        "詳細で各パスを確認できます。",
                    )
                )
            )
            self.say(a + f"   {n} / {self.out.total}", b, problem)

    def view_log(self):
        report(self.root, tr("处理详情", "Details", "処理の詳細"), self.details)

    def open_result(self):
        path = self.out.outputs[0]
        if not path.is_file():
            raise FileNotFoundError(2, "PMM", str(path))
        if not self.explicit_mmd and self.mmd.parent != self.profile.home:
            msg = tr(
                "请确认这是你信任的 MMD 程序，再打开工程。",
                "Check that this is your trusted MMD executable before opening the project.",
                "信頼できる MMD の実行ファイルであることを確認してください。",
            )
            if not messagebox.askokcancel(
                self.title, f"{msg}\n\n{self.mmd}\n\n{path}", parent=self.root
            ):
                return
        subprocess.Popen([str(self.mmd), str(path)], cwd=self.mmd.parent)

    def show_folder(self):
        paths = {p.parent for p in self.out.outputs}
        if len(paths) == 1:
            os.startfile(str(next(iter(paths))))
        else:
            self.view_log()

    def open_backup(self):
        folders = {p.parent for p in self.out.backups}
        if len(self.out.backups) == 1:
            os.startfile(str(self.out.backups[0]))
        elif len(folders) == 1:
            os.startfile(str(next(iter(folders))))
        else:
            self.view_log()

    def close(self):
        if self.busy:
            self.cancel.set()
            self.say(
                tr("正在停止…", "Stopping…", "停止中…"),
                tr(
                    "当前文件完成后请再关闭。",
                    "Close again after this file finishes.",
                    "処理が終わってから閉じてください。",
                ),
            )
        else:
            self.root.destroy()


def main(profile=None):
    prefs = read_prefs()
    lang.use(prefs.get("language"))
    root = tk.Tk()
    icon = Path(__file__).resolve().parents[1] / "assets" / "mark.ico"
    if icon.is_file() and os.name == "nt":
        root.iconbitmap(default=str(icon))
    try:
        App(root, profile or core.Profile(), [s for s in sys.argv[1:] if s], prefs)
    except Exception as e:
        root.withdraw()
        messagebox.showerror("MMD Model Switcher", workflow.describe(e), parent=root)
        root.destroy()
        return
    root.mainloop()
