"""Read-only PMX / PMD inspection for the model switcher. No application imports.

Sections point at the count field for each PMX table. With offsets=True each
record spans [start, end), excluding that count. Faces are one flat index block.
'ik', 'op' and 'display' describe the model slots in an MMD 9.x PMM.
"""

from __future__ import annotations

from .language import tr

from dataclasses import dataclass, field
from pathlib import Path
import math
import re
import struct


def track_name(s: str) -> bytes:
    """Encode one PMM bone or morph label using this MMD build's conventions.

    A label that cannot be represented in Shift-JIS falls back to GBK in full.
    The length limit applies to encoded bytes, even when a character straddles it.
    """
    try:
        return s.encode("cp932")[:19]
    except UnicodeEncodeError:
        return s.encode("gbk", "replace")[:19]


@dataclass
class Model:
    path: Path
    data: bytes = field(repr=False)
    format: str
    version: float
    encoding: str
    name: str = ""
    name_en: str = ""
    bones: list[str] = field(default_factory=list)
    flags: list[int] = field(default_factory=list)
    ik: list[int] = field(default_factory=list)
    op: list[int] = field(default_factory=lambda: [-1])
    morphs: list[str] = field(default_factory=list)
    morph_panels: list[int] = field(default_factory=list)
    morph_kinds: list[int] = field(default_factory=list)
    morph_offsets: list[int] = field(default_factory=list)
    display: int = 0
    materials: list[str] = field(default_factory=list)
    material_faces: list[int] = field(default_factory=list)
    textures: list[str] = field(default_factory=list)
    used_textures: set[int] = field(default_factory=set)
    missing: list[str] = field(default_factory=list)
    sizes: tuple[int, ...] = ()
    sections: dict[str, int] = field(default_factory=dict)
    records: dict[str, list[tuple[int, int]]] = field(default_factory=dict, repr=False)


class _Reader:
    def __init__(self, model: Model, offsets: bool):
        self.m = model
        self.data = model.data
        self.i = 0
        self.offsets = offsets

    def skip(self, n: int):
        if n < 0 or self.i + n > len(self.data):
            raise ValueError(
                tr(
                    f"模型数据不完整或长度异常（偏移 {self.i}）",
                    f"Truncated model at byte {self.i}.",
                    f"モデルのデータが不完全です（位置 {self.i}）。",
                )
            )
        self.i += n

    def number(self, width: int = 4, signed: bool = False) -> int:
        i = self.i
        self.skip(width)
        if width == 1 and not signed:
            return self.data[i]
        return int.from_bytes(self.data[i : self.i], "little", signed=signed)

    def string(self, length: int | None = None) -> str:
        if length is None:
            length = self.number()
        self.skip(length)
        block = self.data[self.i - length : self.i]
        if self.m.format == "pmd":
            block = block.partition(b"\x00")[0]
        return block.decode(self.m.encoding, "replace").partition("\x00")[0]

    def names(self) -> str:
        name = self.string()
        self.skip(self.number())  # English name
        return name

    def table(self, key: str):
        self.m.sections[key] = self.i
        count = self.number()
        records = []
        if self.offsets:
            self.m.records[key] = records
        for j in range(count):
            start = self.i
            yield j
            if self.offsets:
                records.append((start, self.i))

    def pmx(self):
        m = self.m
        self.i = 8
        size = self.number(1)
        self.skip(size)
        if size < 8 or self.data[9] not in (0, 1) or self.data[10] > 4:
            raise ValueError(tr("PMX 文件头异常", "Invalid PMX header.", "PMX ヘッダーが不正です。"))
        m.encoding = "utf-8" if self.data[9] else "utf-16-le"
        m.sizes = tuple(self.data[11:17])
        if not all(s in (1, 2, 4) for s in m.sizes):
            raise ValueError(
                tr("PMX 索引宽度异常", "Invalid PMX index width.", "PMX のインデックス幅が不正です。")
            )
        v, t, a, b, h, r = m.sizes
        m.name, m.name_en = self.string(), self.string()
        for _ in range(2):
            self.skip(self.number())  # comments

        # Position, normal, UV and optional extra UVs, then skin and edge scale.
        vertex = 32 + 16 * self.data[10]
        weights = (b, 2 * b + 4, 4 * b + 16, 2 * b + 40, 4 * b + 16)
        for _ in self.table("vertices"):
            self.skip(vertex)
            kind = self.number(1)
            if kind >= len(weights):
                raise ValueError(
                    tr(
                        "PMX 含有无法识别的蒙皮方式",
                        "Unknown skinning type.",
                        "未対応のウェイト方式です。",
                    )
                )
            self.skip(weights[kind] + 4)
        m.sections["faces"] = self.i
        indices = self.number()
        self.skip(indices * v)
        if self.offsets:
            m.records["faces"] = [(self.i - indices * v, self.i)]
        for _ in self.table("textures"):
            m.textures.append(self.string())

        def use(index: int):
            if index == -1:
                return
            if not 0 <= index < len(m.textures):
                raise ValueError(
                    tr(
                        "PMX 材质引用了不存在的贴图序号",
                        "PMX material references an invalid texture index.",
                        "材質に無効なテクスチャ番号があります。",
                    )
                )
            m.used_textures.add(index)

        for _ in self.table("materials"):
            m.materials.append(self.names())
            self.skip(65)
            use(self.number(t, signed=True))
            sphere = self.number(t, signed=True)
            if self.number(1):
                use(sphere)
            if self.number(1):  # MMD built-in toon
                self.skip(1)
            else:
                use(self.number(t, signed=True))
            self.skip(self.number())  # memo
            m.material_faces.append(self.number() // 3)
        if 3 * sum(m.material_faces) != indices:
            raise ValueError(
                tr(
                    "PMX 材质的面数与模型索引数不符",
                    "PMX face counts disagree.",
                    "PMX の面数が一致しません。",
                )
            )

        for j in self.table("bones"):
            m.bones.append(self.names())
            self.skip(16 + b)
            flags = self.number(2)
            m.flags.append(flags)
            self.skip(b if flags & 1 else 12)
            if flags & 0x0300:
                self.skip(b + 4)
            if flags & 0x0400:
                self.skip(12)
            if flags & 0x0800:
                self.skip(24)
            if flags & 0x2000:  # PMX external key, distinct from PMM slots
                self.skip(4)
            if flags & 0x0020 or flags & 0x001C == 0x001C:
                m.op.append(j)
            if flags & 0x0020:
                m.ik.append(j)
                self.skip(b + 8)
                for _ in range(self.number()):
                    self.skip(b)
                    if self.number(1):
                        self.skip(24)

        morph_sizes = (h + 4, v + 12, b + 28, *([v + 16] * 5), a + 113, h + 4, r + 25)
        for _ in self.table("morphs"):
            m.morphs.append(self.names())
            m.morph_panels.append(self.number(1))
            kind, count = self.number(1), self.number()
            if kind >= len(morph_sizes):
                raise ValueError(
                    tr(
                        "PMX 含有无法识别的形变类型",
                        "Unknown PMX morph type.",
                        "未対応のモーフ形式です。",
                    )
                )
            m.morph_kinds.append(kind)
            m.morph_offsets.append(self.i)
            self.skip(morph_sizes[kind] * count)

        m.display = 1
        for _ in self.table("frames"):
            m.display += 1
            self.names()
            self.skip(1)
            for _ in range(self.number()):
                self.skip(h if self.number(1) else b)
        m.sections["physics"] = self.i
        for _ in self.table("rigids"):
            self.names()
            self.skip(b + 61)
        for _ in self.table("joints"):
            self.names()
            self.skip(1 + 2 * r + 96)
        if m.version == 2.1 and self.i < len(self.data):
            for _ in self.table("soft_bodies"):
                self.names()
                self.skip(125 + a)
                self.skip(self.number() * (r + v + 1))
                self.skip(self.number() * v)
        m.sections["end"] = self.i

    def pmd(self):
        m = self.m
        self.i = 7
        m.name = self.string(20)
        self.skip(256)
        self.skip(self.number() * 38)
        indices = self.number()
        self.skip(indices * 2)
        toons = set()
        for j in range(self.number()):
            m.materials.append(f"#{j + 1}")
            self.skip(44)
            toons.add(self.number(1))
            self.skip(1)
            m.material_faces.append(self.number() // 3)
            for name in self.string(20).split("*"):
                if name:
                    m.textures.append(name)
        if 3 * sum(m.material_faces) != indices:
            raise ValueError(
                tr(
                    "PMD 材质的面数与模型索引数不符",
                    "PMD face counts disagree.",
                    "PMD の面数が一致しません。",
                )
            )

        for j in range(self.number(2)):
            m.bones.append(self.string(20))
            self.skip(4)
            kind = self.number(1)
            m.flags.append(kind)
            if kind in (1, 2):
                m.op.append(j)
            self.skip(14)
        for _ in range(self.number(2)):
            m.ik.append(self.number(2))
            self.skip(2)
            self.skip(6 + 2 * self.number(1))
        morph_count = self.number(2)
        for _ in range(morph_count):
            name, count, kind = self.string(20), self.number(), self.number(1)
            if kind:  # The base vertex table isn't a PMM morph.
                m.morphs.append(name)
                m.morph_panels.append(kind)
                m.morph_kinds.append(1)
                m.morph_offsets.append(self.i)
            self.skip(count * 16)
        self.skip(self.number(1) * 2)
        frames = self.number(1)
        m.display = frames + 3  # root, expressions, and MMD's extra row
        self.skip(frames * 50)
        self.skip(self.number() * 3)

        # Early PMD writers stop before the English, toon and physics extensions.
        if self.i < len(self.data) and self.number(1):
            m.name_en = self.string(20)
            self.skip(256 + 20 * (len(m.bones) + max(0, morph_count - 1)) + 50 * frames)
        if self.i < len(self.data):
            for j in range(10):
                name = self.string(100)
                if j in toons and name and not re.fullmatch(r"toon(?:0\d|10)\.bmp", name, re.I):
                    m.textures.append(name)
        if self.i < len(self.data):
            self.skip(self.number() * 83)
            self.skip(self.number() * 124)
        m.used_textures.update(range(len(m.textures)))


def _present(directory: Path, name: str) -> bool:
    # Avoid resolving network resources referenced by a file selected for inspection.
    if name.replace("/", "\\").startswith("\\\\"):
        return False
    try:
        return (directory / name).is_file()
    except (OSError, ValueError):
        return False


def read_model(path: str | Path, *, offsets: bool = False, data: bytes | None = None) -> Model:
    """Inspect a model. For in-memory data, path is its intended texture base."""
    path = Path(path)
    if data is None:
        data = path.read_bytes()
    if len(data) < 8:
        raise ValueError(
            tr("模型文件太短，无法读取", "Model file is too short.", "モデルファイルが短すぎます。")
        )
    if data.startswith(b"PMX "):
        fmt, start, supported = "pmx", 4, (2.0, 2.1)
    elif data[:3].lower() == b"pmd":
        fmt, start, supported = "pmd", 3, (1.0,)
    else:
        raise ValueError(
            tr(
                "文件内容不是 PMX 或 PMD 模型",
                "File is not a PMX or PMD model.",
                "PMX または PMD ファイルではありません。",
            )
        )
    version = struct.unpack_from("<f", data, start)[0]
    if not math.isfinite(version) or not any(abs(version - n) < 1e-5 for n in supported):
        raise ValueError(
            tr(
                f"暂不支持此 {fmt.upper()} 版本",
                f"Unsupported {fmt.upper()} version.",
                f"この {fmt.upper()} バージョンは未対応です。",
            )
        )
    model = Model(path, data, fmt, round(version, 1), "cp932")
    reader = _Reader(model, offsets)
    if fmt == "pmx":
        reader.pmx()
    else:
        reader.pmd()
    used = dict.fromkeys(model.textures[i] for i in sorted(model.used_textures))
    model.missing = [n for n in used if n and not _present(path.parent, n)]
    return model
