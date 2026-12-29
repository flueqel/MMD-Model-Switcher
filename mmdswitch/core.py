"""No GUI or file mutations. Build verifiable plans for single or batch swaps."""

from __future__ import annotations

import os
from pathlib import Path
from dataclasses import dataclass

from . import effects, models, pmm, remap
from .storage import Plan, changed, digest, fingerprint
from .language import tr

MMD_EXE = "MikuMikuDance.exe"


def discover(hints=()):
    """Look only in common locations or above the selected project. No drive scans."""
    locations = []
    for path in hints:
        if path:
            base = Path(path)
            for parent in (base, *base.parents):
                if (parent / MMD_EXE).is_file():
                    return parent / MMD_EXE
            if len(base.drive) == 2:
                locations.append(Path(base.anchor))
    for key in ("MMD_HOME", "PROGRAMFILES", "PROGRAMFILES(X86)", "SystemDrive"):
        if os.getenv(key):
            locations.append(Path(os.environ[key] + os.sep))
    for root in dict.fromkeys(locations):
        for folder in (root, root / "MikuMikuDance", root / "MikuMikuDance_v932x64"):
            if (folder / MMD_EXE).is_file():
                return folder / MMD_EXE
    for p in (Path.home(), Path.home() / "Desktop", Path.home() / "Documents"):
        for name in ("MikuMikuDance", "MikuMikuDance_v932x64"):
            if (p / name / MMD_EXE).is_file():
                return p / name / MMD_EXE
    return None


class Profile:
    """The default distribution has no project list or bundled models."""

    local = False
    home = None
    copy_dir = None

    def projects(self):
        return []

    def select_label(self):
        return tr("全选", "Select all", "すべて選択")

    def exclude(self, path):
        return False

    def title(self, path):
        return path.name

    def presets(self):
        return {}

    def identifier(self, target):
        return target.stem[:48] if target else "Select"

    def adapt(self, old, new, folder, source, index):
        return None, [], []


@dataclass(frozen=True)
class Job:
    source: Path
    target: Path | None
    index: int | None = None  # None means batch, with unique exact bone list required.
    expected: tuple | None = None
    folder: Path | None = None
    overwrite: bool = False
    mode: str = "auto"
    home: Path | None = None


def identity(slot):
    return slot.slot, slot.path_raw, slot.name_raw, slot.bones, slot.morphs


def previous(source, slot, home):
    p = Path(slot.path)
    if not effects._local(p):
        return None
    paths = [p] if p.is_absolute() else [source.parent / p]
    if home:
        if not p.is_absolute():
            paths.append(home / p)
        for i, item in enumerate(p.parts):
            if item.lower() == "userfile":
                paths.append(home.joinpath(*p.parts[i:]))
    return next((q.resolve() for q in paths if q.is_file()), None)


def matches(slot, model):
    return (
        slot.bones == tuple(map(models.track_name, model.bones))
        and slot.morphs == tuple(map(models.track_name, model.morphs))
        and slot.ik == tuple(model.ik)
        and slot.op == tuple(model.op)
        and (slot.display == model.display or (not model.morphs and slot.display == model.display - 1))
    )


def batch_index(project, new):
    bones = tuple(map(models.track_name, new.bones))
    found = [i for i, slot in enumerate(project.models) if bones and slot.bones == bones]
    if not found:
        raise ValueError(
            tr(
                "没有骨架完全匹配的角色，请单独换模。",
                "No exact skeleton match. Use single mode.",
                "一致するボーン構成がありません。個別に指定してください。",
            )
        )
    if len(found) > 1:
        raise ValueError(
            tr(
                f"有 {len(found)} 个角色匹配，请单独选择角色。",
                f"{len(found)} matching models. Select one in single mode.",
                f"{len(found)} 体が一致しました。個別に選んでください。",
            )
        )
    return found[0]


def output_paths(source, job, profile, reserved):
    folder = source.parent if job.overwrite else (job.folder or source.parent).resolve()
    prefix = source.stem.split("__Swap_")[0][:78] or "Project"
    base = (prefix + "__Swap_" + profile.identifier(job.target)).rstrip(" .")
    for i in range(1, 10001):
        stem = base if i == 1 else f"{base}_{i:02d}"
        dst = source if job.overwrite else folder / (stem + ".pmm")
        actor = folder / "Actors" / (stem + ".pmx")
        paths = [actor] if job.overwrite else [actor, dst, dst.with_suffix(".emm")]
        if all(not os.path.lexists(p) and p not in reserved for p in paths):
            if len(str(dst).encode("utf-16-le")) > 510:
                raise ValueError(
                    tr(
                        "工程路径太长，请换个较短的目录。",
                        "Project path too long. Use a shorter folder.",
                        "プロジェクトのパスが長すぎます。短い場所を選んでください。",
                    )
                )
            return dst, actor
    raise ValueError(
        tr("同名文件过多。", "Too many matching file names.", "同名のファイルが多すぎます。")
    )


def prepare(job: Job, profile=None, reserved=()):
    profile = profile or Profile()
    source = Path(job.source).absolute()
    if source.is_symlink() and job.overwrite:
        raise changed(source)
    source = source.resolve(strict=True)
    if source.suffix.lower() != ".pmm" or not source.is_file():
        raise ValueError(tr("请选择 PMM 工程。", "Choose a PMM project.", "PMM を選んでください。"))
    if job.mode not in ("auto", "names", "scene", "model"):
        raise ValueError("Invalid effect mode")
    if job.target is None and (job.overwrite or job.index is None):
        raise ValueError(
            tr(
                "手动重选只支持单份副本。",
                "Manual relinking requires a single copy.",
                "手動選択は単一プロジェクトのコピーでのみ使用できます。",
            )
        )
    target = job.target.resolve(strict=True) if job.target else None
    if target and (target.suffix.lower() not in (".pmx", ".pmd") or not target.is_file()):
        raise ValueError(
            tr("请选择 PMX 或 PMD。", "Select a PMX or PMD.", "PMX または PMD を選んでください。")
        )
    dst, derived = output_paths(source, job, profile, reserved)
    home = job.home or effects._root(source)
    project = pmm.read(source)
    original_emm = source.with_suffix(".emm")
    inputs = {source: digest(project.data), original_emm: fingerprint(original_emm)}
    notes, warnings, files = [], [], {}
    new = models.read_model(target, offsets=profile.local) if target else None
    batch = job.index is None
    index = batch_index(project, new) if batch else job.index
    if not 0 <= index < len(project.models):
        raise ValueError(
            tr("请选择工程内的角色。", "Select a model slot.", "対象のモデルを選択してください。")
        )
    slot = project.models[index]
    if job.expected is not None and job.expected != identity(slot):
        raise changed(source)
    notes.append(f"#{index+1}  {slot.name}   ·   {Path(slot.path).name}")
    actual = target or derived
    n_old = n_new = mapping = None
    preset = False
    if new is None:
        data = pmm.replace(project, index, actual)
        warnings.append(
            tr(
                "此副本将故意指向不存在的模型。打开后按 MMD 提示重新选择并保存。",
                "This copy deliberately has a missing model. Relink it in MMD and save.",
                "コピーには未設定のモデルがあります。MMD で選び直して保存してください。",
            )
        )
    else:
        inputs[target] = digest(new.data)
        if "." + new.format != target.suffix.lower() or not new.bones:
            raise ValueError(
                tr(
                    "模型后缀与内容不符或缺少骨骼。",
                    "Wrong model extension or no skeleton.",
                    "拡張子が一致しないか、ボーンがありません。",
                )
            )
        if new.missing:
            n, name = len(new.missing), new.missing[0]
            warnings.append(
                tr(
                    f"缺少 {n} 张贴图，如 {name}",
                    f"Missing textures ({n}), e.g. {name}",
                    f"テクスチャが {n} 件ありません。例 {name}",
                )
            )
        before = previous(source, slot, home)
        old = None
        if before:
            try:
                old = new if before == target else models.read_model(before, offsets=profile.local)
                inputs[before] = digest(old.data)
            except (ValueError, OSError):
                pass
        consistent = bool(old and matches(slot, old))
        if not consistent:
            if batch or job.overwrite:
                raise ValueError(
                    tr(
                        "无法核对原模型与工程轨道，请单独另存副本。",
                        "Cannot verify the original model against its tracks. Use a single copy.",
                        "元のモデルとトラックを確認できません。個別にコピーを作成してください。",
                    )
                )
            warnings.append(
                tr(
                    "原模型缺失或已变化，按 PMM 记录匹配。",
                    "Original model missing or changed. Using PMM tracks.",
                    "元のモデルが不明または変更済みのため PMM の記録を使います。",
                )
            )
        if before == target:
            if job.overwrite:
                raise ValueError(
                    tr(
                        "已经使用此模型，跳过覆盖。",
                        "Already using this model. Overwrite skipped.",
                        "このモデルは使用中です。上書きをスキップしました。",
                    )
                )
            notes.append(tr("模型未变。", "Model unchanged.", "モデルの変更なし。"))
        elif consistent:
            body, tips, risks = profile.adapt(old, new, derived.parent, source, index)
            notes.extend(tips)
            warnings.extend(risks)
            if body:
                actor = models.read_model(derived, data=body)
                if not matches(slot, actor) or actor.missing or actor.sections["end"] != len(body):
                    raise ValueError(
                        tr(
                            "专用模型的轨道或贴图验证失败。",
                            "Adapted model failed verification.",
                            "調整したモデルの検証に失敗しました。",
                        )
                    )
                actual = derived
                files[derived] = body
        if actual == derived or matches(slot, new):
            data = pmm.replace(
                project, index, actual, new.name or target.stem, new.name_en or f"Null_{slot.slot:02d}"
            )
            notes.append(
                tr(
                    "原动作和相机数据不变。",
                    "Motion and camera data unchanged.",
                    "モーションとカメラのデータは保持されます。",
                )
            )
        elif batch:
            raise ValueError(
                tr(
                    "轨道不同，请单独确认动作转移。",
                    "Tracks differ. Review in single mode.",
                    "トラックが異なります。個別に転送を確認してください。",
                )
            )
        else:
            data, issues = remap.rebind(project, index, actual, new)
            warnings.append(
                tr(
                    "仅转移名称唯一匹配的轨道，请复看动作和物理。",
                    "Only unique matching tracks transfer. Review motion and physics.",
                    "同名で一意のトラックのみ転送します。モーションと物理を確認してください。",
                )
            )
            warnings.extend(issues)
        if old and old.bones == new.bones and old.sizes and new.sizes:

            def skeleton(m):
                return m.data[m.sections["bones"] : m.sections["morphs"]]

            if skeleton(old) != skeleton(new):
                notes.append(
                    tr(
                        "骨骼参数不同，请复看姿势。",
                        "Bone settings differ. Review poses.",
                        "ボーンの設定が異なります。ポーズを確認してください。",
                    )
                )
        n_old, n_new = len(old.materials) if old else None, len(new.materials)
        named = bool(old and old.format == new.format == "pmx")
        if job.mode == "names" and not named:
            raise ValueError(
                tr(
                    "按材质名匹配需要新旧两个 PMX 文件。",
                    "Material-name matching requires both PMX files.",
                    "材質名での照合には新旧両方の PMX が必要です。",
                )
            )
        preset = job.mode == "model" or (
            job.mode == "auto"
            and (
                not old
                or old.materials != new.materials
                or not inputs[original_emm]
                or (profile.local and before != target)
            )
            and any(target.with_suffix(s).is_file() for s in (".emd", ".fx"))
        )
        if named and job.mode != "scene":
            mapping = effects.material_map(old.materials, new.materials)
            if inputs[original_emm] and old.materials != new.materials:
                n = len(mapping)
                notes.append(
                    tr(
                        f"材质名匹配 {n}/{n_old}。",
                        f"Materials matched by name: {n}/{n_old}.",
                        f"材質名の一致 {n}/{n_old}。",
                    )
                )
                if not mapping and not preset and job.mode == "auto":
                    mapping = None
                    warnings.append(
                        tr(
                            "材质名无唯一匹配，已沿用编号，请在 MME 复查。",
                            "No unique material matches. Check the retained indices in MME.",
                            "一致する材質名がないため元の番号を使用します。MME で確認してください。",
                        )
                    )
        if preset:
            for ext in (".emd", ".fx"):
                sidecar = target.with_suffix(ext)
                inputs[sidecar] = fingerprint(sidecar)
            notes.append(
                tr(
                    "优先使用新模型的主特效。",
                    "Prefer the new model's main effects.",
                    "新しいモデルのメインエフェクトを優先します。",
                )
            )
    emm, issues = effects.update_effects(
        source,
        dst,
        index,
        slot.path_raw,
        target or actual,
        actual_model=actual,
        use_new_effects=preset,
        draw_order=slot.draw_order,
        mapping=mapping,
        home=home,
        objects=[(m.draw_order or i + 1, m.path_raw) for i, m in enumerate(project.models)],
        old_material_count=n_old,
        new_material_count=n_new,
    )
    warnings.extend(issues)
    if emm is not None:
        files[dst.with_suffix(".emm")] = emm
    if source.parent != dst.parent and any(
        not Path(m.path).is_absolute() for i, m in enumerate(project.models) if i != index
    ):
        warnings.append(
            tr(
                "其他模型使用相对路径。建议保存在原目录并检查引用。",
                "Other models use relative paths. Save beside the original and check references.",
                "ほかのモデルは相対パスです。元のフォルダーで保存し、参照を確認してください。",
            )
        )
    other = [m for i, m in enumerate(project.models) if i != index and not previous(source, m, home)]
    if other:
        name = Path(other[0].path).name
        warnings.append(
            tr(
                f"其他模型缺失，如 {name}",
                f"Other unresolved models, e.g. {name}",
                f"ほかのモデルが見つかりません。例 {name}",
            )
        )
    files[dst] = data
    return Plan(source, dst, files, inputs, notes, warnings, job.overwrite)
