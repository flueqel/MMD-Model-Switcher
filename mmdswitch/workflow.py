"""Two-pass review. No model or project is published until the user confirms."""

from dataclasses import dataclass

from .core import prepare
from .language import tr
from .storage import changed


def describe(error):
    path = getattr(error, "filename", "") or ""
    if isinstance(error, PermissionError):
        return (
            tr(
                "没有权限或文件正被占用。请先关闭工程。",
                "Access denied or file in use. Close the project first.",
                "アクセスできません。プロジェクトを閉じてください。",
            )
            + " "
            + str(path)
        )
    if isinstance(error, FileNotFoundError):
        return tr("文件不存在。", "File not found.", "ファイルがありません。") + " " + str(path)
    if isinstance(error, FileExistsError):
        return (
            tr(
                "文件已存在或另一任务正在写入。",
                "A file already exists or another job is running.",
                "同名ファイルが存在するか、ほかの処理が実行中です。",
            )
            + " "
            + str(path)
        )
    if isinstance(error, OSError) and (error.errno == 28 or getattr(error, "winerror", None) == 112):
        return tr("磁盘空间不足。", "Not enough disk space.", "ディスクの空き容量が不足しています。")
    return str(error) or type(error).__name__


@dataclass
class Outcome:
    outputs: list
    backups: list
    log: str
    total: int
    cancelled: bool


def run(jobs, profile, stop, progress, approve):
    overwrite = jobs[0].overwrite
    if any(j.overwrite != overwrite for j in jobs):
        raise ValueError("Mixed output modes")
    sections, pending, saved, backups = [], [], [], []
    reserved = set()
    total = len(jobs)
    for i, job in enumerate(jobs):
        if stop.is_set():
            break
        progress(False, i, total, job.source.name)
        try:
            plan = prepare(job, profile, reserved)
            reserved.update(plan.files)
            pending.append((job, plan.signature, set(reserved) - set(plan.files)))
            lines = ["◆ " + str(plan.source), *plan.notes, "→ " + str(plan.project)]
            lines.extend("! " + msg for msg in plan.warnings)
            sections.append("\n".join(lines))
            del plan
        except Exception as e:
            sections.append(
                "! " + tr("跳过", "Skipped", "スキップ") + "   " + str(job.source) + "\n" + describe(e)
            )
    n = len(pending)
    if n and not stop.is_set():
        title = tr(
            f"可处理 {n} 份，共 {total} 份",
            f"Ready for {n} of {total} projects",
            f"{total} 件中 {n} 件を処理できます",
        )
        if overwrite:
            caution = tr(
                "! 将覆盖以下工程及对应 EMM。请先在 MMD 保存并关闭这些工程。\n备份会保存在原工程目录下的 MMD_Backups 文件夹中。",
                "! This replaces the listed projects and matching EMM files. Save and close them in MMD first.\nBackups go in MMD_Backups beside each original.",
                "! 対象の PMM と対応する EMM を上書きします。MMD で保存して閉じてください。\n元のファイルと同じ場所の MMD_Backups にバックアップを保存します。",
            )
            action = tr(
                f"备份并覆盖 {n} 份", f"Back up & overwrite ({n})", f"{n} 件をバックアップして上書き"
            )
        else:
            caution = tr(
                "只生成新文件，原工程和模型保留在原位。",
                "Creates new files. Original projects and models stay in place.",
                "別のファイルとして保存します。元のプロジェクトとモデルはそのままです。",
            )
            action = tr(f"生成 {n} 份副本", f"Create copies ({n})", f"{n} 件をコピー")
        if any(profile.exclude(j.source) for j, _, _ in pending):
            caution += "\n! " + tr(
                "本次手动包含了默认排除的工程。",
                "Includes projects excluded by default.",
                "通常除外するプロジェクトが選択されています。",
            )
        details = "\n\n".join([caution, "→ " + str(jobs[0].target or "MMD"), *sections])
        if not approve(title, details, action, overwrite):
            stop.set()
    for i, (job, signature, prior) in enumerate(pending):
        if stop.is_set():
            break
        progress(True, i, n, job.source.name)
        try:
            plan = prepare(job, profile, prior)
            if plan.signature != signature:
                raise changed(job.source)
            backup = plan.save()
            saved.append(plan.project)
            sections.append("◆ " + tr("已保存", "Saved", "保存済み") + "   " + str(plan.project))
            if backup:
                backups.append(backup)
                sections.append(tr("备份", "Backup", "バックアップ") + "   " + str(backup))
            del plan
        except Exception as e:
            sections.append(
                "! "
                + tr("未保存", "Not saved", "未保存")
                + "   "
                + str(job.source)
                + "\n"
                + describe(e)
            )
    return Outcome(saved, backups, "\n\n".join(sections), total, stop.is_set())
