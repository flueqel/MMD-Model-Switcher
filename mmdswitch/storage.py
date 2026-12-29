"""Stage, verify and publish a PMM last. Each project has its own recovery boundary."""

from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .language import tr
from . import pmm, models


def digest(data):
    return hashlib.sha256(data).digest()


def fingerprint(path):
    try:
        with path.open("rb") as f:
            return hashlib.file_digest(f, "sha256").digest()
    except FileNotFoundError:
        if path.is_symlink():
            raise
        return None


def changed(path):
    return ValueError(
        tr(
            f"检查后文件发生了变化，请重新选择。{path}",
            f"File changed since inspection. Select it again. {path}",
            f"確認後にファイルが変更されました。再選択してください。{path}",
        )
    )


def verify(path, expected):
    if fingerprint(path) != expected:
        raise changed(path)


def check_target(path):
    if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
        raise ValueError(
            tr(
                f"无法覆盖链接或特殊文件。{path}",
                f"Cannot overwrite a link or special file. {path}",
                f"リンクや特殊ファイルは上書きできません。{path}",
            )
        )


def write(f, data):
    f.write(data)
    f.flush()
    os.fsync(f.fileno())


def stage(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".mmd-switch-", suffix=".tmp", dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            write(f, data)
        verify(tmp, digest(data))
        return tmp
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def install(tmp, dest, replace):
    if replace:
        os.replace(tmp, dest)
    elif os.name == "nt":
        os.rename(tmp, dest)  # On Windows rename refuses to replace existing files.
    else:
        os.link(tmp, dest)


@contextlib.contextmanager
def transaction(source, overwrite):
    if not overwrite:
        yield
        return
    lock = source.with_suffix(".pmm.switch-lock")
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_TEMPORARY", 0)
    fd = os.open(lock, flags)
    try:
        yield
    finally:
        os.close(fd)
        if not hasattr(os, "O_TEMPORARY"):
            lock.unlink(missing_ok=True)


@dataclass
class Plan:
    source: Path
    project: Path
    files: dict[Path, bytes]
    inputs: dict[Path, bytes | None]
    notes: list[str]
    warnings: list[str]
    overwrite: bool

    @property
    def signature(self):
        """Preview tokens store only digests, even for large batches."""
        return (
            self.source,
            self.project,
            self.overwrite,
            self.inputs.copy(),
            {p: digest(d) for p, d in self.files.items()},
            tuple(self.warnings),
        )

    def _backup(self):
        folder = self.source.parent / "MMD_Backups"
        if folder.resolve() != folder:
            raise changed(folder)
        folder.mkdir(exist_ok=True)
        name = datetime.now().strftime("%Y%m%d-%H%M%S-%f-")
        dest = Path(tempfile.mkdtemp(dir=folder, prefix=name))
        pair = (self.source, self.source.with_suffix(".emm"))
        for path in pair:
            if self.inputs[path] is None:
                continue
            with path.open("rb") as src, (dest / path.name).open("xb") as out:
                shutil.copyfileobj(src, out)
                out.flush()
                os.fsync(out.fileno())
            verify(dest / path.name, self.inputs[path])
        restore = tr(
            "请先关闭该工程。把此目录里的工程文件复制回原目录。",
            "Close the project. Copy the project files here back to the original folder.",
            "プロジェクトを閉じ、このフォルダーのプロジェクトファイルを元の場所に戻してください。",
        )
        if self.inputs[pair[1]] is None:
            restore += "\n" + tr(
                "原工程没有 EMM。还原时若有同名 EMM，请先将它另存到别处。",
                "The original had no EMM. Move any new matching EMM aside before restoring.",
                "元の EMM はありません。復元前に新しい同名の EMM を別の場所に移してください。",
            )
        with (dest / "RESTORE.txt").open("x", encoding="utf-8-sig") as f:
            f.write(restore + "\n\n" + str(self.source.parent) + "\n")
        return dest

    def save(self):
        pair = (self.source, self.source.with_suffix(".emm"))
        if self.overwrite != (self.project == self.source) or self.project not in self.files:
            raise ValueError("Invalid output plan")
        if any(p in self.inputs and not (self.overwrite and p in pair) for p in self.files):
            raise changed(self.project)
        with transaction(self.source, self.overwrite):
            staged, installed = {}, []
            backup = None
            try:
                for p, expected in self.inputs.items():
                    verify(p, expected)
                if self.overwrite:
                    for p in pair:
                        check_target(p)
                else:
                    for p in (self.project, self.project.with_suffix(".emm")):
                        if os.path.lexists(p):
                            raise changed(p)
                for p, data in self.files.items():
                    staged[p] = stage(p, data)
                pmm.read(staged[self.project])
                if self.overwrite:
                    backup = self._backup()
                # The source, absent sidecars and the replacement model are all protected.
                for p, expected in self.inputs.items():
                    verify(p, expected)
                for p in sorted(staged, key=lambda x: x == self.project):
                    replace = self.overwrite and p in pair and self.inputs[p] is not None
                    if replace:
                        check_target(p)
                        verify(p, self.inputs[p])
                    if p == self.project:
                        emm = self.project.with_suffix(".emm")
                        verify(emm, digest(self.files[emm]) if emm in self.files else None)
                    install(staged[p], p, replace)
                    installed.append(p)
                    verify(p, digest(self.files[p]))
                    if p.suffix.lower() == ".pmx" and models.read_model(p).missing:
                        raise changed(p)
                pmm.read(self.project)
                return backup
            except BaseException as original:
                failed = []
                for p in reversed(installed):
                    try:
                        # Never roll back over a file modified by another program.
                        verify(p, digest(self.files[p]))
                        if backup and self.inputs.get(p) is not None:
                            undo = stage(p, (backup / p.name).read_bytes())
                            try:
                                verify(undo, self.inputs[p])
                                os.replace(undo, p)
                                verify(p, self.inputs[p])
                            finally:
                                undo.unlink(missing_ok=True)
                        else:
                            p.unlink()
                    except (OSError, ValueError):
                        failed.append(str(p))
                if failed:
                    hint = tr(
                        "自动还原未完成，请核对以下文件和备份。",
                        "Rollback incomplete. Check these files and the backup.",
                        "自動復元が完了していません。次のファイルとバックアップを確認してください。",
                    )
                    raise RuntimeError("\n".join([hint, *failed, str(backup or "")])) from original
                if backup:
                    msg = tr(
                        "已保留原件，备份位于",
                        "Originals preserved. Backup in",
                        "元のファイルを保持しました。バックアップ先",
                    )
                    raise RuntimeError(f"{original}\n{msg} {backup}") from original
                raise
            finally:
                for tmp in staged.values():
                    with contextlib.suppress(OSError):
                        tmp.unlink(missing_ok=True)
