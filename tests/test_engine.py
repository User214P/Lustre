"""Regression tests for Lustre's platform-independent image engine."""

from __future__ import annotations

import tempfile
import unittest
from unittest import mock
from pathlib import Path

from PIL import Image

import engine


class EngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def make_image(self, name: str = "sample.png") -> Path:
        path = self.root / name
        image = Image.new("RGBA", (24, 16), (30, 120, 210, 255))
        image.putpixel((0, 0), (255, 0, 0, 0))
        image.save(path)
        image.close()
        return path

    def test_load_image_is_detached_from_source_file(self) -> None:
        path = self.make_image()
        image = engine.load_image(path)
        path.unlink()  # succeeds on Windows only when the source handle is closed
        self.assertEqual(image.size, (24, 16))
        image.close()

    def test_flatten_composites_transparency_on_white(self) -> None:
        image = Image.new("RGBA", (2, 1), (0, 0, 0, 0))
        image.putpixel((1, 0), (10, 20, 30, 255))
        result = engine.flatten(image)
        self.assertEqual(result.mode, "RGB")
        self.assertEqual(result.getpixel((0, 0)), (255, 255, 255))
        self.assertEqual(result.getpixel((1, 0)), (10, 20, 30))
        image.close()
        result.close()

    def test_windows_reserved_filename_is_sanitized(self) -> None:
        self.assertEqual(engine._safe_stem("CON"), "_CON")
        self.assertEqual(engine._safe_stem("report. "), "report")
        self.assertEqual(engine._safe_stem(""), "image")

    def test_unique_path_adds_collision_suffix(self) -> None:
        first = engine.unique_path(self.root, "sample", ".png")
        first.touch()
        second = engine.unique_path(self.root, "sample", ".png")
        self.assertEqual(second.name, "sample (2).png")

    def test_convert_supported_formats(self) -> None:
        source = self.make_image()
        output = self.root / "out"
        for fmt in ("png", "jpg", "webp", "bmp", "tiff", "ico"):
            with self.subTest(fmt=fmt):
                result = engine.convert(source, fmt, output, lambda *_: None)
                with Image.open(result) as converted:
                    self.assertGreater(converted.width, 0)
                    self.assertGreater(converted.height, 0)

    def test_process_rejects_unknown_action_before_writing(self) -> None:
        source = self.make_image()
        with self.assertRaisesRegex(ValueError, "Unknown action"):
            engine.process([source], "not-an-action", self.root / "out",
                           lambda *_: None)

    def test_process_rejects_missing_input(self) -> None:
        with self.assertRaises(FileNotFoundError):
            engine.process([self.root / "missing.png"], "png",
                           self.root / "out", lambda *_: None)

    def test_general_model_is_preferred_over_human_model(self) -> None:
        general = self.root / "isnet-general-use.onnx"
        human = self.root / "u2net_human_seg.onnx"
        general.touch()
        human.touch()
        with mock.patch.object(engine, "ISNET", general):
            with mock.patch.object(engine, "HUMAN", human):
                with mock.patch.object(engine, "U2NET", self.root / "missing.onnx"):
                    self.assertEqual(engine.ai_model(), general)

    def test_ai_failure_is_not_silently_replaced_by_grabcut(self) -> None:
        source = self.make_image()
        with mock.patch.object(engine, "ai_available", return_value=True):
            with mock.patch.object(engine, "ai_cutout", side_effect=RuntimeError("model failed")):
                with mock.patch.object(engine, "grabcut_cutout") as grabcut:
                    with self.assertRaisesRegex(RuntimeError, "model failed"):
                        engine.cutout(source, self.root / "out", lambda *_: None)
                    grabcut.assert_not_called()

    def test_missing_ai_model_explains_setup_instead_of_using_grabcut(self) -> None:
        source = self.make_image()
        with mock.patch.object(engine, "ai_available", return_value=False):
            with mock.patch.dict("os.environ", {"LUSTRE_ALLOW_GRABCUT": ""}):
                with mock.patch.object(engine, "grabcut_cutout") as grabcut:
                    with self.assertRaisesRegex(RuntimeError, "setup-model.ps1"):
                        engine.cutout(source, self.root / "out", lambda *_: None)
                    grabcut.assert_not_called()


if __name__ == "__main__":
    unittest.main()
