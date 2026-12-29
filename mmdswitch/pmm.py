"""MMD 9.x PMM v2 reader and in-memory model reference editor.

All offsets refer to the input bytes. The model list is in file order; the
persistent slot ID in a PMM need not equal its position. No file is written
here, and no old PMX or PMD is needed to parse a project.
"""

from .language import tr
from dataclasses import dataclass, field
from pathlib import Path
import re
import struct


class Error(ValueError):
    """A project cannot be processed without risking loss of data."""


@dataclass(frozen=True)
class Model:
    slot: int
    path: str
    name: str
    english: str
    path_raw: bytes
    name_raw: bytes
    english_raw: bytes
    bones: tuple[bytes, ...] = field(repr=False)
    morphs: tuple[bytes, ...] = field(repr=False)
    ik: tuple[int, ...]
    op: tuple[int, ...]
    display: int
    draw_order: int
    bone_keys: int
    morph_keys: int
    visibility_keys: int
    start: int
    path_start: int
    bones_start: int
    morphs_start: int
    ik_start: int
    op_start: int
    bone_start: int
    morph_start: int
    visibility_start: int
    current_start: int
    draw_start: int
    stop: int


@dataclass(frozen=True)
class Project:
    data: bytes = field(repr=False)
    models: tuple[Model, ...]
    encoding: str
    frame: int
    camera_keys: int
    light_keys: int
    camera_start: int
    light_start: int
    accessory_starts: tuple[int, ...]
    playback_start: int
    view_start: int


def _codec(encoding):
    if encoding is None:
        return None
    aliases = {"cp932": "cp932", "gbk": "gbk", "cp936": "gbk"}
    try:
        return aliases[encoding.lower()]
    except (KeyError, AttributeError):
        raise Error(
            tr(
                "仅支持日文 CP932 和简体中文 GBK 编码。",
                "Use CP932 or GBK for PMM text.",
                "PMM の文字コードは CP932 と GBK に対応しています。",
            )
        ) from None


def _encode(value, label, encoding):
    value = str(value)
    if "\0" in value:
        raise Error(
            tr(
                f"{label}含有空字符。",
                f"{label} contains a null character.",
                f"{label}にヌル文字が含まれています。",
            )
        )
    for codec in ((_codec(encoding),) if encoding else ("cp932", "gbk")):
        try:
            raw = value.encode(codec)
            if raw.decode(codec) != value:
                continue
        except UnicodeError:
            continue
        if len(raw) <= 255:
            return raw
        raise Error(
            tr(
                f"{label}长达 {len(raw)} 字节，MMD 最多能保存 255 字节。请选择较短的路径或名称。",
                f"{label} uses {len(raw)} bytes. MMD allows up to 255. Try a shorter name or path.",
                f"{label}は {len(raw)} バイトです。255 バイト以内にしてください。",
            )
        )
    raise Error(
        tr(
            f"{label}含有 MMD 无法无损保存的字符。请选用日文或简体中文编码支持的名称。",
            f"MMD cannot store {label} losslessly. Use characters supported by CP932 or GBK.",
            f"{label}を MMD で正しく保存できません。CP932 または GBK で表せる文字を使用してください。",
        )
    )


def encode_path(path, encoding=None):
    """Return unpadded, round-trip safe path bytes, reserving a terminator."""
    if not path or not str(path).lower().endswith((".pmx", ".pmd")):
        raise Error(
            tr(
                "请选择 PMX 或 PMD 模型文件。",
                "Choose a PMX or PMD file.",
                "PMX または PMD を選んでください。",
            )
        )
    return _encode(path, tr("模型路径", "Model path", "モデルのパス"), encoding)


def encode_name(name, encoding=None):
    """Return PMM name bytes without their one-byte prefix."""
    return _encode(name, tr("模型名称", "Model name", "モデル名"), encoding)


# Native Chinese MMD projects can mix CP932 and GBK even in adjacent records.
# Prefer a path that actually exists. For moved models prefer text without
# private-use characters or garbled half-width kana. Windows CP932 admits
# duplicate byte encodings for some characters, so raw bytes are authoritative.
_SUSPICIOUS = re.compile(r"[\x00-\x1f\x7f-\x9f\ue000-\uf8ff\uff61-\uff9f]")


def _decode(raw, encoding=None, path=False):
    if raw.isascii():
        return raw.decode("ascii"), encoding or "cp932"
    options = []
    for codec in ((encoding,) if encoding else ("cp932", "gbk")):
        try:
            text = raw.decode(codec)
        except UnicodeError:
            continue
        score = len(_SUSPICIOUS.findall(text))
        options.append((score, text, codec))
    if not options:
        # Only for labels of legacy records. The raw fields are preserved.
        codec = encoding or "cp932"
        return raw.decode(codec, "replace"), codec
    options.sort(key=lambda item: item[0])
    if path and len(options) > 1 and re.match(rb"^[A-Za-z]:[\\/]", raw):
        for _, text, codec in options:
            try:
                if Path(text).is_file():
                    return text, codec
            except OSError:
                pass
    return options[0][1:]


_I32 = struct.Struct("<i")
_LINK = struct.Struct("<iii")


class _Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def skip(self, size):
        start = self.pos
        if size < 0 or start + size > len(self.data):
            raise Error(
                tr(
                    f"PMM 数据不完整，位置 {start}。请重新选择完整的工程文件。",
                    f"Truncated PMM at byte {start}.",
                    f"PMM が途中で切れています（位置 {start}）。",
                )
            )
        self.pos += size
        return start

    def take(self, size):
        start = self.skip(size)
        return self.data[start : self.pos]

    def byte(self):
        return self.data[self.skip(1)]

    def integer(self):
        return _I32.unpack_from(self.data, self.skip(4))[0]

    def count(self, maximum):
        n = self.integer()
        if not 0 <= n <= maximum:
            raise Error(
                tr(
                    f"PMM 数据条数异常，位置 {self.pos - 4}。",
                    f"Invalid PMM count at {self.pos - 4}.",
                    f"PMM の件数が不正です（位置 {self.pos - 4}）。",
                )
            )
        return n

    def text(self):
        return self.take(self.byte())

    def names(self):
        return tuple(self.text() for _ in range(self.count(100_000)))

    def indices(self, bones, low):
        values = tuple(self.integer() for _ in range(self.count(bones + 1)))
        if any(v < low or v >= bones for v in values):
            raise Error(
                tr(
                    "工程的 IK 或外部亲骨骼编号无效。",
                    "Invalid IK or outside-parent bone index.",
                    "IK または外部親ボーンの番号が不正です。",
                )
            )
        return values

    def tracks(self, channels, stride):
        """Check both directions of all chains without decoding pose payloads."""
        block = self.skip(stride * channels)
        extra = self.count(1_000_000)
        start = self.skip((stride + 4) * extra)
        offsets = {}
        for pos in range(start, self.pos, stride + 4):
            index = _I32.unpack_from(self.data, pos)[0]
            if index < channels or index in offsets:
                raise Error(
                    tr(
                        f"PMM 关键帧编号重复或无效，位置 {pos}。",
                        f"Invalid or duplicate key ID at {pos}.",
                        f"キー番号が重複または不正です（位置 {pos}）。",
                    )
                )
            offsets[index] = pos + 4
        for channel in range(channels):
            pos = block + channel * stride
            frame, _, nxt = _LINK.unpack_from(self.data, pos)
            if frame != 0:
                raise Error(
                    tr(
                        f"PMM 缺少第 0 帧，位置 {pos}。",
                        f"Missing frame 0 at {pos}.",
                        f"0 フレームがありません（位置 {pos}）。",
                    )
                )
            index = channel
            while nxt:
                pos = offsets.pop(nxt, None)
                if pos is None:
                    raise Error(
                        tr(
                            f"PMM 关键帧链接无效，轨道起点 {block}。",
                            f"Invalid key link in track block {block}.",
                            f"キーのリンクが不正です（開始位置 {block}）。",
                        )
                    )
                at, prev, after = _LINK.unpack_from(self.data, pos)
                if prev != index or at <= frame:
                    raise Error(
                        tr(
                            f"PMM 关键帧顺序异常，位置 {pos}。",
                            f"Invalid key order at {pos}.",
                            f"キーの順序が不正です（位置 {pos}）。",
                        )
                    )
                frame, index, nxt = at, nxt, after
        if offsets:
            raise Error(
                tr(
                    f"PMM 含有未连接的关键帧，轨道起点 {block}。",
                    f"Disconnected keys in track block {block}.",
                    f"未接続のキーがあります（開始位置 {block}）。",
                )
            )
        return channels + extra

    def model(self, encoding):
        start = self.pos
        slot = self.byte()
        jp, en = self.text(), self.text()
        path_start = self.pos
        raw, nul, _ = self.take(256).partition(b"\0")
        if not nul or not raw.lower().endswith((b".pmx", b".pmd")):
            raise Error(
                tr(
                    f"第 {slot + 1} 号模型没有有效的 PMX 或 PMD 路径。",
                    f"Model {slot + 1} has no valid PMX/PMD path.",
                    f"モデル {slot + 1} のパスが不正です。",
                )
            )
        path, codec = _decode(raw, encoding, path=True)
        display = self.byte()
        bones_start = self.pos
        bones = self.names()
        morphs_start = self.pos
        morphs = self.names()
        ik_start = self.pos
        ik = self.indices(len(bones), 0)
        op_start = self.pos
        op = self.indices(len(bones), -1)
        draw_order = self.byte()
        self.skip(21)
        if self.byte() != display:
            raise Error(
                tr(
                    f"第 {slot + 1} 号模型的显示分组记录不一致。",
                    f"Mismatched display groups in model {slot + 1}.",
                    f"モデル {slot + 1} の表示枠が一致しません。",
                )
            )
        self.skip(display + 8)
        bone_start = self.pos
        bone_keys = self.tracks(len(bones), 58)
        morph_start = self.pos
        morph_keys = self.tracks(len(morphs), 17)
        visibility_start = self.pos
        visibility_keys = self.tracks(1, 14 + len(ik) + 8 * len(op))
        current_start = self.skip(31 * len(bones) + 4 * len(morphs) + len(ik) + 16 * len(op))
        draw_start = self.skip(7)
        return (
            Model(
                slot,
                path,
                _decode(jp)[0],
                _decode(en)[0],
                raw,
                jp,
                en,
                bones,
                morphs,
                ik,
                op,
                display,
                draw_order,
                bone_keys,
                morph_keys,
                visibility_keys,
                start,
                path_start,
                bones_start,
                morphs_start,
                ik_start,
                op_start,
                bone_start,
                morph_start,
                visibility_start,
                current_start,
                draw_start,
                self.pos,
            ),
            codec,
        )


def read(source, encoding=None):
    """Read a PMM file or buffer, independent of the availability of its models."""
    encoding = _codec(encoding)
    data = (
        bytes(source)
        if isinstance(source, (bytes, bytearray, memoryview))
        else Path(source).read_bytes()
    )
    r = _Reader(data)
    if not r.take(30).startswith(b"Polygon Movie maker 0002\0"):
        raise Error(
            tr(
                "仅支持 MMD 的 PMM v2 工程。旧版工程请先在 MMD 中另存为新版。",
                "Only PMM v2 is supported. Save the project again in a recent version of MMD.",
                "PMM v2 のみ対応しています。新しい MMD で保存し直してください。",
            )
        )
    r.skip(24)
    n = r.byte()
    pairs = [r.model(encoding) for _ in range(n)]
    models = tuple(item[0] for item in pairs)
    if len({m.slot for m in models}) != n:
        raise Error(
            tr(
                "PMM 模型编号重复，无法准确定位要换的模型。",
                "Duplicate PMM model IDs.",
                "モデル番号が重複しています。",
            )
        )
    camera_start = r.pos
    camera = r.tracks(1, 78)
    r.skip(37)
    light_start = r.pos
    light = r.tracks(1, 37)
    r.skip(24 + 5)
    acc = r.byte()
    r.skip(100 * acc)
    accessories = []
    for _ in range(acc):
        accessories.append(r.skip(358))
        r.tracks(1, 51)
        r.skip(39)
    playback_start = r.pos
    frame = r.integer()
    r.skip(struct.calcsize("<4i4B2iB") - 4)
    r.skip(256 + 12 + 256 + 16 + 256 + struct.calcsize("<4BfiifBBfi3fB"))
    r.tracks(1, 34)
    r.skip(5)
    r.tracks(1, 18)
    view_start = r.skip(struct.calcsize("<3iBii16f3Bi"))
    extra = r.byte()
    if extra == 1:
        r.skip(5 * n)
    if extra not in (0, 1) or r.pos != len(data):
        raise Error(
            tr(
                "PMM 尾部记录不完整或格式不受支持。",
                "The PMM footer is incomplete or unsupported.",
                "PMM の末尾が不完全または未対応です。",
            )
        )
    codec = encoding or next((c for m, c in pairs if not m.path_raw.isascii()), "cp932")
    return Project(
        data,
        models,
        codec,
        frame,
        camera,
        light,
        camera_start,
        light_start,
        tuple(accessories),
        playback_start,
        view_start,
    )


def replace(project, index, path, name=None, english=None, *, encoding=None):
    """Return new PMM bytes. Only the selected model's identity fields change.

    The caller checks rig compatibility. Existing tracks keep their exact bytes,
    including current poses, hidden states, IK, outside parents and editor data.
    """
    if not 0 <= index < len(project.models):
        raise Error(
            tr(
                "请在当前工程中选择要替换的模型。",
                "Select a model in this project.",
                "差し替えるモデルを選択してください。",
            )
        )
    m = project.models[index]
    jp = m.name_raw if name is None else encode_name(name, encoding)
    en = m.english_raw if english is None else encode_name(english, encoding)
    new_path = encode_path(path, encoding)
    header = bytes([len(jp)]) + jp + bytes([len(en)]) + en + new_path.ljust(256, b"\0")
    start, stop = m.start + 1, m.path_start + 256
    data = project.data[:start] + header + project.data[stop:]
    fresh = read(data)
    new = fresh.models[index]
    if (
        (new.name_raw, new.english_raw, new.path_raw) != (jp, en, new_path)
        or data[: new.start + 1] != project.data[:start]
        or data[new.path_start + 256 :] != project.data[stop:]
    ):
        raise Error(
            tr(
                "模型替换回读失败，已停止保存。",
                "PMM verification failed. Saving stopped.",
                "PMM の検証に失敗したため保存を中止しました。",
            )
        )
    return data
