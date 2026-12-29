"""Synthetic structural fixtures only. No proprietary project, model or texture data."""

from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from mmdswitch import core, effects, language, pmm, storage, workflow


def i(n=0):
    return struct.pack("<i", n)


def long_name(text):
    raw = text.encode("utf8")
    return i(len(raw)) + raw


def model(materials=("Coat", "Hair"), bones=("Root",)):
    # Minimal PMX structure for parser tests, not a renderable character.
    buf = b"PMX " + struct.pack("<f", 2.0) + bytes([8, 1, 0, 1, 1, 1, 1, 1, 1])
    buf += long_name("Test") + i() * 6 + i(len(materials))
    for name in materials:
        buf += long_name(name) + i() + bytes(65) + b"\xff\xff\x00\x01\x00" + i() * 2
    buf += i(len(bones))
    for name in bones:
        buf += long_name(name) + i() + bytes(17 + 2 + 12)
    return buf + i() * 4


def project(path, count=1):
    buf = bytearray(b"Polygon Movie maker 0002".ljust(30, b"\0") + bytes(24) + bytes([count]))
    for index in range(count):
        buf += bytes([index]) + b"\x04Test\x00" + pmm.encode_path(path).ljust(256, b"\0")
        buf += b"\x01" + i(1) + b"\x04Root" + i() * 2 + i(1) + i(-1)
        buf += struct.pack("<BB5iB", index + 1, 1, 0, -1, -1, -1, -1, 1) + bytes(9)
        buf += bytes(58) + i() + i() + bytes(13) + i(-1) + i(-1) + bytes(1) + i()
        buf += bytes(31 + 8) + i(-1) + i(-1) + bytes(7)
    buf += bytes(40) + i(-1) + bytes(34) + i() + bytes(37)
    buf += bytes(37) + i() + bytes(24 + 5 + 1)
    buf += bytes(
        struct.calcsize("<4i4B2iB") + 256 + 12 + 256 + 16 + 256 + struct.calcsize("<4BfiifBBfi3fB")
    )
    buf += bytes(34) + i() + bytes(5) + bytes(18) + i()
    buf += bytes(13) + i(-1) + bytes(struct.calcsize("<3iBii16f3Bi") - 17) + b"\x00"
    return bytes(buf)


class SwitchTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / "Scene.pmm"
        self.emm = self.source.with_suffix(".emm")
        self.old = self.root / "First.pmx"
        self.target = self.root / "Second.pmx"
        self.old.write_bytes(model())
        self.target.write_bytes(model(("Hair", "Coat")))
        self.source.write_bytes(project(self.old))
        self.emm.write_bytes(
            b"[Object]\r\nPmd1 = "
            + pmm.encode_path(self.old)
            + b"\r\n[Effect]\r\nPmd1[0] = none\r\nPmd1[1].show = false\r\n"
            b"[Effect@Shadow]\r\nPmd1[0] = default\r\n"
        )
        self.original = self.source.read_bytes(), self.emm.read_bytes()

    def job(self, **kw):
        return core.Job(self.source, self.target, **kw)

    def assert_originals(self):
        self.assertEqual(self.original, (self.source.read_bytes(), self.emm.read_bytes()))
        self.assertEqual(self.old.read_bytes(), model())

    def test_copy_collision_and_materials(self):
        plan = core.prepare(self.job())
        self.assertIsNone(plan.save())
        after = plan.project.with_suffix(".emm").read_bytes()
        self.assertIn(b"Pmd1[1] = none", after)
        self.assertIn(b"Pmd1[0].show = false", after)
        self.assertIn(b"Pmd1[1] = default", after)
        self.assertEqual(Path(pmm.read(plan.project).models[0].path), self.target)
        self.assertTrue(core.prepare(self.job()).project.stem.endswith("_02"))
        self.assert_originals()

    def test_no_duplicate_guess(self):
        self.assertEqual(effects.material_map(["One", "One", "Two"], ["Two", "One", "One"]), {2: 0})
        self.assertEqual(effects.material_map(["a", "b"], ["B", "A"]), {0: 1, 1: 0})

    def test_overwrite_backup(self):
        backup = core.prepare(self.job(overwrite=True)).save()
        self.assertEqual(
            self.original, tuple((backup / p.name).read_bytes() for p in (self.source, self.emm))
        )
        self.assertEqual(Path(pmm.read(self.source).models[0].path), self.target)
        self.assertIn(pmm.encode_path(self.target), self.emm.read_bytes())

    def test_no_sidecar(self):
        self.emm.unlink()
        backup = core.prepare(self.job(overwrite=True)).save()
        self.assertFalse(self.emm.exists())
        self.assertFalse((backup / self.emm.name).exists())

    def test_presets(self):
        self.target.with_suffix(".fx").write_bytes(b"")
        plan = core.prepare(self.job(mode="model"))
        text = plan.files[plan.project.with_suffix(".emm")]
        self.assertIn(b"Second.fx", text)
        self.assertIn(b"Pmd1[0].show = false", text)
        self.assertIn(b"Pmd1[1] = default", text)

    def test_write_failure_rolls_back_pair(self):
        orig = storage.install

        def fail(tmp, dst, replace):
            if dst == self.source:
                raise PermissionError("locked")
            orig(tmp, dst, replace)

        with patch.object(storage, "install", fail):
            with self.assertRaises(RuntimeError):
                core.prepare(self.job(overwrite=True)).save()
        self.assert_originals()
        self.assertFalse(list(self.root.glob("*.tmp")))

    def test_created_sidecar_removed_on_failure(self):
        self.emm.unlink()
        self.target.with_suffix(".fx").write_bytes(b"")
        orig = storage.install

        def fail(tmp, dst, replace):
            if dst == self.source:
                raise OSError("disk full")
            orig(tmp, dst, replace)

        with patch.object(storage, "install", fail):
            with self.assertRaises(RuntimeError):
                core.prepare(self.job(overwrite=True)).save()
        self.assertFalse(self.emm.exists())
        self.assertEqual(self.source.read_bytes(), self.original[0])

    def test_edited_while_reviewing(self):
        def approve(*_):
            self.emm.write_bytes(self.original[1] + b"\r\n")
            return True

        out = workflow.run(
            [self.job(overwrite=True)], core.Profile(), threading.Event(), lambda *_: None, approve
        )
        self.assertFalse(out.outputs)
        self.assertEqual(self.emm.read_bytes(), self.original[1] + b"\r\n")
        self.assertFalse((self.root / "MMD_Backups").exists())

    def test_no_replace_collision(self):
        plan = core.prepare(self.job())
        plan.project.write_bytes(b"concurrent write")
        with self.assertRaises(ValueError):
            plan.save()
        self.assertEqual(plan.project.read_bytes(), b"concurrent write")
        self.assert_originals()

    def test_manual_only_creates_copy(self):
        plan = core.prepare(core.Job(self.source, None, 0))
        self.assertFalse(Path(pmm.read(plan.files[plan.project]).models[0].path).exists())
        with self.assertRaises(ValueError):
            core.prepare(core.Job(self.source, None, 0, overwrite=True))
        self.assert_originals()

    def test_ambiguous_batch(self):
        self.source.write_bytes(project(self.old, 2))
        with self.assertRaises(ValueError):
            core.prepare(self.job())
        self.assertEqual(pmm.read(self.source).models[0].path_raw, pmm.encode_path(self.old))

    def test_different_skeleton(self):
        self.target.write_bytes(model(bones=("Other", "Root")))
        with self.assertRaises(ValueError):
            core.prepare(self.job())
        plan = core.prepare(self.job(index=0))
        self.assertTrue(plan.warnings)
        self.assertEqual(pmm.read(plan.files[plan.project]).models[0].bones, (b"Other", b"Root"))

    def test_bad_data(self):
        with self.assertRaises(ValueError):
            pmm.read(self.source.read_bytes()[:-1])
        self.target.write_bytes(b"not a model")
        with self.assertRaises(ValueError):
            core.prepare(self.job(overwrite=True))
        self.assert_originals()

    def test_three_languages_and_cancel(self):
        self.addCleanup(language.use, language.code)
        titles = []

        def confirm(title, *_):
            titles.append(title)
            return False

        for code in language.CODES:
            language.use(code)
            out = workflow.run(
                [self.job(overwrite=True)], core.Profile(), threading.Event(), lambda *_: None, confirm
            )
            self.assertTrue(out.cancelled)
            self.assertFalse(out.outputs)
        self.assertEqual(len(set(titles)), 3)
        self.assertFalse((self.root / "MMD_Backups").exists())
        self.assert_originals()


if __name__ == "__main__":
    unittest.main()
