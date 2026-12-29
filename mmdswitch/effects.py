"""Build an MMEffect sidecar for a PMM copy without touching the input files.

An EMM can contain *both* CP932 and GBK filenames. Operate on individual
values, never round-trip the whole document through a guessed text codec.
"""

from __future__ import annotations

from .language import tr

import codecs
import ntpath
import os
import re
from collections import Counter
from pathlib import Path

_OBJECT = re.compile(rb"pmd\d+", re.I)
_ASSIGNMENT = re.compile(rb"(pmd\d+|obj)(?:\[(\d+)\])?(\.show)?", re.I)
_KEY = re.compile(rb"([ \t]*([^= \t]+)[ \t]*=[ \t]*)(.*?)([ \t]*(?:\r\n?|\n)?)")
_PATHS = (b".fx", b".fxsub", b".pmx", b".pmd", b".x")
_BOM = codecs.BOM_UTF8


def _parse(data):
    """Yield section, normalized key, value and original line, including EOL."""
    section = b""
    if b"\0" in data:
        raise ValueError(
            tr(
                "特效文件不是普通 MME 文本，无法安全读取。",
                "Unsupported MME text encoding.",
                "未対応の MME テキスト形式です。",
            )
        )
    for raw in data.removeprefix(_BOM).splitlines(keepends=True):
        line = raw.strip()
        if line.startswith(b"[") and line.endswith(b"]"):
            section = line[1:-1].strip().lower()
        match = _KEY.fullmatch(raw) if not line.startswith((b";", b"#")) else None
        if match:
            yield section, match[2].lower(), match[3], raw
        else:
            yield section, b"", b"", raw


def _texts(value, encoding):
    if isinstance(value, bytes):
        for enc in dict.fromkeys((encoding, "cp932", "gbk", "utf-8")):
            if not enc or enc == "auto":
                continue
            try:
                yield value.decode(enc)
            except UnicodeDecodeError:
                pass
    elif value:
        yield os.fspath(value)


def _encode(path, encoding):
    value = os.fspath(path)
    if any(c in value for c in "\r\n\0"):
        raise ValueError(
            tr(
                "模型或特效路径含有无效字符。",
                "Invalid characters in model or effect path.",
                "モデルまたはエフェクトのパスに無効な文字があります。",
            )
        )
    for enc in (("cp932", "gbk") if not encoding or encoding == "auto" else (encoding,)):
        try:
            out = value.encode(enc)
            if out.decode(enc) == value:
                return out
        except UnicodeError:
            pass
    raise ValueError(
        tr(
            f"MME 无法无损保存路径「{path}」。请换用简短的英文目录。",
            f"MME cannot store {path} losslessly. Try a short ASCII path.",
            f"MME に {path} を保存できません。短い半角英数字のパスをお試しください。",
        )
    )


def _matches(value, old_model, encoding):
    """PMM paths can predate a drive or MMD folder change."""
    for a in _texts(value.strip(b'"'), encoding):
        a = ntpath.normcase(ntpath.normpath(a))
        for b in _texts(old_model, encoding):
            b = ntpath.normcase(ntpath.normpath(b))
            if a == b or (not ntpath.isabs(a) and b.endswith("\\" + a)):
                return True
            if not ntpath.isabs(b) and a.endswith("\\" + b):
                return True
            if "\\userfile\\" in a and "\\userfile\\" in b:
                if a.split("\\userfile\\", 1)[1] == b.split("\\userfile\\", 1)[1]:
                    return True
    return False


def _select(rows, model_index, draw_order, old_model, encoding):
    # Accessory IDs can be interleaved with Pmd IDs. PMM stores model records
    # in load order, whereas MME lists them in render order.
    objects = [(k, v) for s, k, v, _ in rows if s == b"object" and _OBJECT.fullmatch(k)]
    if not objects:
        raise ValueError(
            tr(
                "同名 EMM 没有模型清单，无法判断要替换的对象。",
                "No model list in the EMM file.",
                "EMM にモデル一覧がありません。",
            )
        )
    if len({k for k, _ in objects}) != len(objects):
        raise ValueError(
            tr(
                "同名 EMM 含有重复的模型编号，无法安全替换。",
                "Duplicate model IDs in EMM.",
                "EMM に重複したモデル番号があります。",
            )
        )
    matches = [k for k, v in objects if old_model and _matches(v, old_model, encoding)]
    if len(matches) == 1:
        return matches[0]
    position = draw_order - 1 if draw_order else model_index
    if 0 <= position < len(objects):
        key = objects[position][0]
        if not old_model or (key in matches and draw_order):
            return key
    if matches:
        raise ValueError(
            tr(
                "同一模型在 EMM 中出现多次，无法确定对应的绘制顺序。",
                "Cannot identify the correct instance in EMM draw order.",
                "同じモデルが複数あり、描画順から対象を特定できません。",
            )
        )
    raise ValueError(
        tr(
            "工程与同名 EMM 的模型列表不一致，为避免更换错误的角色已停止。",
            "PMM and EMM reference different models. Saving stopped.",
            "PMM と EMM のモデル一覧が異なるため保存を中止しました。",
        )
    )


def _root(source, home=None):
    """MME writes paths relative to the MMD program, not the Save folder."""
    for d in source.parents:
        if d.name.lower() == "userfile":
            return d.parent
        if (d / "MikuMikuDance.exe").is_file():
            return d
    return Path(home) if home else source.parent


def _local(path):
    # Reading a text sidecar should never cause a network lookup.
    return not str(path).startswith(("\\\\", "//"))


def _locate(value, bases, encoding):
    for name in _texts(value.strip(b'"'), encoding):
        if not _local(name):
            continue
        for base in bases:
            test = base / name
            if _local(test) and test.is_file():
                return test, base
    return None, None


def _relative_shader(value, model_key, model_dir, encoding):
    # Only repair dependencies below the *old model directory*, not unrelated
    # shaders with coincidentally equal filenames.
    for name in _texts(value.strip(b'"'), encoding):
        for old in _texts(model_key.strip(b'"'), encoding):
            try:
                rel = Path(name).relative_to(Path(old).parent)
            except ValueError:
                continue
            if ".." not in rel.parts and (model_dir / rel).is_file():
                return model_dir / rel
    return None


def _defaults(model, encoding, new_count, warnings):
    """Map the model's own basic EMD assignments onto one EMM object."""
    emd = model.with_suffix(".emd")
    fx = model.with_suffix(".fx")
    if not emd.is_file():
        if fx.is_file():
            return {b"": _encode(fx, encoding)}
        warnings.append(
            tr(
                "新模型没有同名 EMD 或 FX，沿用工程原有的特效设置。",
                "No matching EMD or FX. Keeping scene effects.",
                "同名の EMD または FX がないため元の設定を使います。",
            )
        )
        return {}
    defaults = {}
    missing = []
    data = emd.read_bytes()
    for section, key, value, _ in _parse(data):
        if section != b"effect":
            continue
        match = _ASSIGNMENT.fullmatch(key)
        if not match or match[1] != b"obj":
            continue
        if match[2] and new_count is not None and int(match[2]) >= new_count:
            raise ValueError(
                tr(
                    "新模型的 EMD 含越界材质编号，请检查配套文件。",
                    "Preset EMD references a material outside the model.",
                    "EMD に範囲外の材質番号があります。",
                )
            )
        if not match[3] and value.lower() not in (b"none", b"default", b""):
            path, _ = _locate(value, [model.parent], "utf-8" if data.startswith(_BOM) else encoding)
            if path is None:
                missing.append(value)
                continue
            value = _encode(path, encoding)
        defaults[key[3:]] = value
    if not defaults or missing:
        warnings.append(
            tr(
                "新模型的 EMD 为空或缺少引用的特效文件，已沿用工程原设置。",
                "The EMD is empty or its effects are missing. Keeping scene settings.",
                "EMD が空かエフェクトが見つからないため元の設定を使います。",
            )
        )
        return {}
    return defaults


def material_map(before, after):
    """Never guess between repeated material names. A PMD has no material names."""
    if before == after:
        return {i: i for i in range(len(before))}
    left, right = [[name.strip().casefold() for name in values] for values in (before, after)]
    a, b = Counter(left), Counter(right)
    destination = {name: i for i, name in enumerate(right) if name and b[name] == 1}
    return {i: destination[name] for i, name in enumerate(left) if name in destination and a[name] == 1}


def update_effects(
    source_pmm,
    target_pmm,
    model_index,
    old_model,
    new_model,
    *,
    mapping=None,
    home=None,
    objects=(),
    use_new_effects=False,
    encoding="auto",
    old_material_count=None,
    new_material_count=None,
    draw_order=None,
    actual_model=None,
):
    """Return (new EMM bytes or None, warnings). Do not write any files.

    model_index is the zero-based PMM record index, draw_order the optional
    one-based display order. old_model can be a Path, a raw PMM path (bytes)
    or None. Pass the selected model in new_model; actual_model optionally
    names a derived PMX whose shaders still live beside the selected model.
    """
    if model_index < 0:
        raise ValueError(tr("无效的模型序号。", "Invalid model index.", "モデル番号が不正です。"))
    source = Path(source_pmm).absolute().with_suffix(".emm")
    target = Path(target_pmm).absolute().with_suffix(".emm")
    model = Path(new_model).absolute()
    actual = Path(actual_model).absolute() if actual_model else model
    warnings = []
    data = source.read_bytes() if source.is_file() else None
    if data is None and not use_new_effects:
        return None, warnings
    bom = _BOM if data and data.startswith(_BOM) else b""
    enc = "utf-8" if bom else encoding
    preset = _defaults(model, enc, new_material_count, warnings) if use_new_effects else {}
    if data is None:
        if not preset:
            return None, warnings
        obj = b"Pmd%d" % (draw_order or model_index + 1)
        base = [b"[Info]", b"Version = 3", b"", b"[Object]"]
        refs = dict(objects)
        refs[draw_order or model_index + 1] = _encode(actual, enc)
        base.extend(b"Pmd%d = " % i + value for i, value in sorted(refs.items()))
        base.extend([b"", b"[Effect]", b"Default = none"])
        base.extend(obj + suffix + b" = " + v for suffix, v in preset.items())
        return b"\r\n".join(base + [b"", b""]), warnings

    rows = list(_parse(data))
    key = _select(rows, model_index, draw_order, old_model, enc)
    original = next(v for s, k, v, _ in rows if s == b"object" and k == key)
    replacement = _encode(actual, enc)
    prefix = b"Pmd" + key[3:]
    eol = b"\r\n" if b"\r\n" in data else b"\n"
    root = _root(source, home)
    out = []
    insert_at = None
    after_header = None
    missing = set()
    repaired = set()
    invalid = set()
    for section, k, v, line in rows:
        mine = _ASSIGNMENT.fullmatch(k) if section.startswith(b"effect") else None
        mine = mine if mine and mine[1] == key else None
        if section == b"effect" and preset:
            if mine and not mine[3]:
                if insert_at is None:
                    insert_at = len(out)
                continue
            if not k and line.strip().lower() == b"[effect]":
                after_header = len(out) + 1
        if mine and mine[2]:
            idx = int(mine[2])
            dest = mapping.get(idx) if mapping is not None else idx
            if dest is None or (new_material_count is not None and dest >= new_material_count):
                invalid.add(idx)
                continue
            if dest != idx:
                line = re.sub(rb"\[\d+\]", b"[%d]" % dest, line, count=1)
                k = re.sub(rb"\[\d+\]", b"[%d]" % dest, k, count=1)
        if section == b"effect" and preset and mine:
            if insert_at is None:
                insert_at = len(out)
            preset[k[len(key) :]] = v
            continue
        new_value = v
        if section == b"object" and k == key:
            new_value = replacement
        elif (section == b"object" or section.startswith(b"effect")) and v.lower().strip(b'"').endswith(
            _PATHS
        ):
            path, base = _locate(v, [root, source.parent], enc)
            if path is not None:
                if base == source.parent and source.parent != target.parent:
                    new_value = _encode(path, enc)
            elif mine:
                alternate = _relative_shader(v, original, model.parent, enc)
                if alternate:
                    new_value = _encode(alternate, enc)
                    repaired.add(alternate)
                else:
                    missing.add(v)
        if new_value != v:
            parts = _KEY.fullmatch(line)
            if v.startswith(b'"') and v.endswith(b'"'):
                new_value = b'"' + new_value + b'"'
            line = parts[1] + new_value + parts[4]
        out.append(line)
    if preset:
        if insert_at is None:
            if after_header is None:
                out.append(eol + b"[Effect]" + eol + b"Default = none" + eol)
                insert_at = len(out)
            else:
                insert_at = after_header
        if insert_at and not out[insert_at - 1].endswith((b"\r", b"\n")):
            out[insert_at - 1] += eol
        entries = [prefix + suf + b" = " + val + eol for suf, val in preset.items()]
        out[insert_at:insert_at] = entries
    if repaired:
        warnings.append(
            tr(
                f"有 {len(repaired)} 个原特效已移走，已使用新模型目录里的同名文件。",
                f"Relinked effects in the new model folder: {len(repaired)}.",
                f"新しいモデルのフォルダから {len(repaired)} 件のエフェクトを再リンクしました。",
            )
        )
    if missing:
        warnings.append(
            tr(
                f"原模型的 {len(missing)} 个特效路径无法确认，已保留原引用。",
                f"Unresolved effects kept: {len(missing)}.",
                f"未確認のエフェクト参照 {len(missing)} 件を保持しました。",
            )
        )
    if invalid:
        warnings.append(
            tr(
                f"已跳过新模型不存在的 {len(invalid)} 个材质编号的特效或显隐设置。",
                f"Skipped assignments for {len(invalid)} missing materials.",
                f"対応する材質がないため {len(invalid)} 件の割り当てを除外しました。",
            )
        )
    if (
        old_material_count is not None
        and new_material_count is not None
        and old_material_count != new_material_count
        and not preset
        and mapping is None
    ):
        warnings.append(
            tr(
                "新旧模型的材质数量不同，已按原编号保留有效设置，请在 MME 复查。",
                "Material counts differ. Review the retained indices in MME.",
                "材質の数が異なります。MME で番号を確認してください。",
            )
        )
    return bom + b"".join(out), warnings
