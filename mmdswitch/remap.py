"""Transfer PMM v2 tracks by their unique saved names, never by bone number.

Only the selected model block is rebuilt. Edited poses at the playhead are
separate from the keyframe list in PMM, so both sets of data are transferred.
"""

from .language import tr
from collections import Counter
import struct
from pathlib import Path

from . import models, pmm


def _pack(fmt, *values):
    return struct.pack("<" + fmt, *values)


def _int(data, pos):
    return struct.unpack_from("<i", data, pos)[0]


def _string(raw):
    return bytes([len(raw)]) + raw


def _names(names):
    return _pack("i", len(names)) + b"".join(map(_string, names))


def _indices(indices):
    return _pack("i", len(indices)) + b"".join(_pack("i", i) for i in indices)


def _all_positions(data, start, count, stride):
    """A PMM track table contains fixed F0 rows then extra records prefixed by ID."""
    end = start + count * stride
    yield from range(start, end, stride)
    yield from range(end + 8, end + 8 + _int(data, end) * (4 + stride), 4 + stride)


def _guard_links(project, index):
    """A slot can outlive model reordering. Avoid guessing ambiguous references."""
    data = project.data
    target = project.models[index]
    possible = {index, target.slot}
    for m in project.models:
        n = len(m.ik)
        width = 14 + n + len(m.op) * 8
        for pos in _all_positions(data, m.visibility_start, 1, width):
            for k in range(len(m.op)):
                parent = _int(data, pos + 13 + n + k * 8)
                if parent in possible or (m is target and parent != -1):
                    raise ValueError(
                        tr(
                            "外部亲骨骼关键帧关联了这个模型，无法安全改绑。",
                            "An outside-parent key references this model. Cannot rebind safely.",
                            "外部親のキーがこのモデルを参照しているため再割り当てできません。",
                        )
                    )
        for k in range(len(m.op)):
            parent = _int(data, m.draw_start - (len(m.op) - k) * 16 + 8)
            if parent in possible or (m is target and parent != -1):
                raise ValueError(
                    tr(
                        "当前外部亲骨骼关联了这个模型，无法安全改绑。",
                        "An active outside parent references this model.",
                        "現在の外部親がこのモデルを参照しています。",
                    )
                )
    for pos in _all_positions(data, project.camera_start, 1, 78):
        if _int(data, pos + 40) in possible:
            raise ValueError(
                tr(
                    "相机跟随了这个模型的骨骼，无法安全改绑。",
                    "The camera follows this model. Cannot rebind safely.",
                    "カメラがこのモデルを追従しているため再割り当てできません。",
                )
            )
    for start in project.accessory_starts:
        first = start + 358
        current = first + 55 + 55 * _int(data, first + 51)
        if _int(data, current + 1) in possible or any(
            _int(data, p + 13) in possible for p in _all_positions(data, first, 1, 51)
        ):
            raise ValueError(
                tr(
                    "饰品绑定了这个模型的骨骼，无法安全改绑。",
                    "An accessory is attached to this model. Cannot rebind safely.",
                    "アクセサリがこのモデルに追従しているため再割り当てできません。",
                )
            )
    if _int(data, project.view_start + 13) in possible:
        raise ValueError(
            tr(
                "工程视角跟随了这个模型的骨骼，无法安全改绑。",
                "The editor view follows this model. Cannot rebind safely.",
                "編集画面がこのモデルを追従しているため再割り当てできません。",
            )
        )


def _rows(data, start, count, stride):
    """Follow the links already validated by pmm.read, retaining payload offsets."""
    end = start + count * stride
    extra = _int(data, end)
    offsets = {_int(data, p): p + 4 for p in range(end + 4, end + 4 + extra * (stride + 4), stride + 4)}
    rows = []
    for pos in range(start, end, stride):
        row = [pos]
        while link := _int(data, pos + 8):
            pos = offsets[link]
            row.append(pos)
        rows.append(row)
    return rows


_REST = _pack("7f", 0, 0, 0, 0, 0, 0, 1)
_BONE = bytes([20, 20, 107, 107]) * 4 + _REST + bytes(2)
_MORPH = bytes(5)
_NONE = _pack("ii", -1, 0)


def _active(data, row, pose, bone):
    if len(row) > 1:
        return True
    key = row[0] + (28 if bone else 12)
    if not bone:
        return struct.unpack_from("<f", data, key)[0] != 0 or struct.unpack_from("<f", pose)[0] != 0

    def neutral(buffer, pos):
        xyz = struct.unpack_from("<7f", buffer, pos)
        return not any(xyz[:6]) and abs(xyz[6]) == 1

    return not neutral(data, key) or not neutral(pose, 0) or data[row[0] + 56] != 0


def _label(names):
    small = "、".join(pmm._decode(n)[0] or tr("空名", "unnamed", "名称なし") for n in names[:4])
    return small + (" …" if len(names) > 4 else "")


def _map(old, new, rows, current, data, bone, warnings):
    """Return source-to-destination and destination-to-source mappings."""
    label = tr("骨骼", "Bone", "ボーン") if bone else tr("表情", "Morph", "モーフ")
    before, after = Counter(old), Counter(new)
    valid = {
        key: i
        for i, key in enumerate(new)
        if key and b"?" not in key and before[key] == after[key] == 1
    }
    fwd = {i: valid[k] for i, k in enumerate(old) if k in valid}
    inverse = {j: i for i, j in fwd.items()}
    active = [i for i, row in enumerate(rows) if _active(data, row, current[i], bone)]
    unsafe = [old[i] for i in active if i not in fwd and old[i] in after]
    if unsafe:
        raise ValueError(
            tr(
                f"有动作的{label}名称重复、截断后重名或无法识别（{_label(unsafe)}），无法安全改绑。",
                f"{label} names are ambiguous or unreadable ({_label(unsafe)}). Cannot rebind safely.",
                f"{label}名が重複または判別不能です（{_label(unsafe)}）。再割り当てを中止しました。",
            )
        )
    if bone and (not fwd or (active and not any(i in fwd for i in active))):
        raise ValueError(
            tr(
                "没有能匹配原动作的同名骨骼，无法自动转移动作。",
                "No matching animated bones. Motion cannot be transferred.",
                "動きのある同名ボーンが見つかりません。",
            )
        )
    dropped = [i for i in active if i not in fwd]
    if dropped:
        keys = sum(len(rows[i]) for i in dropped)
        names = _label([old[i] for i in dropped])
        warnings.append(
            tr(
                f"新模型缺少 {len(dropped)} 条有动作的{label}轨道，将省略 {keys} 个键（含首帧）和对应姿态。涉及 {names}。",
                f"{label} tracks missing: {len(dropped)}. This will omit {keys} keys (including frame 0) and current poses. Examples: {names}.",
                f"未対応の{label}は {len(dropped)} 本です。初期フレームを含む {keys} キーと現在のポーズが失われます。例：{names}。",
            )
        )
    warnings.append(
        tr(
            f"{label}按名称匹配 {len(fwd)}/{len(old)} 条。新模型其余 {len(new)-len(fwd)} 条使用初始值。",
            f"{label} tracks matched: {len(fwd)}/{len(old)}. New tracks at default values: {len(new)-len(fwd)}.",
            f"{label}一致数 {len(fwd)}/{len(old)}。新規 {len(new)-len(fwd)} 本は初期値になります。",
        )
    )
    return fwd, inverse


def _write_tracks(data, rows, count, source, default, convert=None):
    first, extra = bytearray(), bytearray()
    next_id = count
    for channel in range(count):
        if channel not in source:
            first += _pack("iii", 0, 0, 0) + default
            continue
        row = rows[source[channel]]
        previous = 0
        for j, pos in enumerate(row):
            nxt = next_id + bool(j) if j + 1 < len(row) else 0
            dest = extra if j else first
            if j:
                dest += _pack("i", next_id)
            dest += _pack("iii", _int(data, pos), previous, nxt)
            if convert is None:
                dest += data[pos + 12 : pos + 12 + len(default)]
            else:
                dest += convert(pos + 12)
            previous = next_id if j else channel
            if j:
                next_id += 1
    return first + _pack("i", next_id - count) + extra


def _selection(data, m, model, bone_map, morph_map):
    start = m.op_start + 4 + 4 * len(m.op)
    draw, visible, bone, *ids = struct.unpack_from("<BB5i", data, start)
    # Each of the four MMD facial selectors must point into its own panel.
    panels = model.morph_panels
    mapped = []
    for panel, old in enumerate(ids, 1):
        selected = morph_map.get(old, -1)
        if selected < 0 or selected >= len(panels) or panels[selected] != panel:
            selected = panels.index(panel) if panel in panels else -1
        mapped.append(selected)
    ui = _pack("BB5iB", draw, visible, bone_map.get(bone, -1), *mapped, model.display)
    expanded = (
        data[start + 23 : m.bone_start - 8] if model.display == m.display else bytes(model.display)
    )
    return ui + expanded + _pack("i", 0) + data[m.bone_start - 4 : m.bone_start]


def _poses(data, start, count, size):
    return [data[pos : pos + size] for pos in range(start, start + count * size, size)]


def _reorder(items, inverse, count, default):
    return b"".join(items[inverse[i]] if i in inverse else default for i in range(count))


def _ik_map(old, model, bone_map, warnings):
    if len(set(old.ik)) != len(old.ik) or len(set(model.ik)) != len(model.ik):
        raise ValueError(
            tr(
                "IK 骨骼编号重复，不能安全自动匹配。",
                "Duplicate IK indices. Cannot rebind safely.",
                "IK 番号が重複しています。",
            )
        )
    before = {bone_map[b]: i for i, b in enumerate(old.ik) if b in bone_map}
    mapping = {j: before[b] for j, b in enumerate(model.ik) if b in before}
    if len(mapping) != len(old.ik) or len(mapping) != len(model.ik):
        warnings.append(
            tr(
                f"保留 {len(mapping)}/{len(old.ik)} 个 IK 开关轨道。新模型新增的 IK 默认开启。",
                f"IK switches kept: {len(mapping)}/{len(old.ik)}. New switches default to on.",
                f"IK の切替を {len(mapping)}/{len(old.ik)} 本保持します。追加分はオンになります。",
            )
        )
    return mapping


def rebind(project, index, new_path, model):
    """Return (PMM bytes, user-facing warnings) for an editable copy."""
    if not 0 <= index < len(project.models):
        raise ValueError(
            tr(
                "请选择要替换的模型。",
                "Choose the model to replace.",
                "差し替えるモデルを選んでください。",
            )
        )
    if not model.bones or not 0 <= model.display <= 255:
        raise ValueError(
            tr(
                "新模型的骨骼或显示分组不能写入 PMM。",
                "The new skeleton or display groups are not supported by PMM.",
                "このボーンまたは表示枠は PMM に保存できません。",
            )
        )
    path = pmm.encode_path(new_path)
    data, m = project.data, project.models[index]
    jp = pmm.encode_name(model.name or Path(new_path).stem)
    en = pmm.encode_name(model.name_en or f"Null_{m.slot:02d}")
    bones = tuple(map(models.track_name, model.bones))
    morphs = tuple(map(models.track_name, model.morphs))
    _guard_links(project, index)
    warnings = []
    b_rows = _rows(data, m.bone_start, len(m.bones), 58)
    m_rows = _rows(data, m.morph_start, len(m.morphs), 17)
    v_rows = _rows(data, m.visibility_start, 1, 14 + len(m.ik) + 8 * len(m.op))
    b_pose = _poses(data, m.current_start, len(m.bones), 31)
    m_start = m.current_start + len(m.bones) * 31
    m_pose = _poses(data, m_start, len(m.morphs), 4)
    i_start = m_start + len(m.morphs) * 4
    b_map, b_source = _map(m.bones, bones, b_rows, b_pose, data, True, warnings)
    m_map, m_source = _map(m.morphs, morphs, m_rows, m_pose, data, False, warnings)
    i_source = _ik_map(m, model, b_map, warnings)
    total = len(morphs) + sum(len(m_rows[i]) - 1 for i in m_map)
    if total > 20_000 and total > m.morph_keys:
        raise ValueError(
            tr(
                "换模后表情键会超过本机 MMD 的 20,000 条限制，无法安全保存。",
                "Rebinding would exceed 20,000 morph keys.",
                "モーフのキーが 20,000 個を超えるため保存できません。",
            )
        )

    def toggles(start):
        return bytes(data[start + i_source[j]] if j in i_source else 1 for j in range(len(model.ik)))

    def visibility(pos):
        end = pos + 1 + len(m.ik) + 8 * len(m.op)
        return bytes([data[pos]]) + toggles(pos + 1) + _NONE * len(model.op) + bytes([data[end]])

    block = bytearray([m.slot])
    block += _string(jp) + _string(en) + path.ljust(256, b"\0") + bytes([model.display])
    block += _names(bones) + _names(morphs) + _indices(model.ik) + _indices(model.op)
    block += _selection(data, m, model, b_map, m_map)
    block += _write_tracks(data, b_rows, len(bones), b_source, _BONE)
    block += _write_tracks(data, m_rows, len(morphs), m_source, _MORPH)
    block += _write_tracks(data, v_rows, 1, {0: 0}, b"", visibility)
    block += _reorder(b_pose, b_source, len(bones), _REST + bytes(3))
    block += _reorder(m_pose, m_source, len(morphs), bytes(4))
    block += toggles(i_start) + (bytes(8) + _NONE) * len(model.op)
    block += data[m.draw_start : m.stop]
    result = data[: m.start] + bytes(block) + data[m.stop :]
    fresh = pmm.read(result)
    new = fresh.models[index]
    expected_bones = len(bones) + sum(len(b_rows[i]) - 1 for i in b_map)
    if not (
        new.bones == bones
        and new.morphs == morphs
        and new.path_raw == path
        and new.ik == tuple(model.ik)
        and new.op == tuple(model.op)
        and new.morph_keys == total
        and new.bone_keys == expected_bones
        and new.visibility_keys == m.visibility_keys
        and result[: new.start] == data[: m.start]
        and result[new.stop :] == data[m.stop :]
    ):
        raise ValueError(
            tr(
                "换模后的骨架或关键帧回读不一致，已停止保存。",
                "Rebound skeleton or keys failed verification. Saving stopped.",
                "再割り当て後のボーンまたはキーの検証に失敗しました。",
            )
        )
    return result, warnings
