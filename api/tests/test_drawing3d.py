"""Drawing -> 3D engine, checked on synthetic factory layouts drawn with OpenCV."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
import trimesh

from services.drawing3d import Element, Plan, build_from_plan, convert
from services.drawing3d import processor as drawing_processor
from services.drawing3d.build3d import BuildParams, build_scene
from services.drawing3d.detect import DetectParams, classify_outline, detect, typical_stroke_px
from services.drawing3d.preprocess import estimate_skew_deg, prepare, rotate

# 2000 x 1400 px sheet showing a 200 m wide site -> 0.1 m per pixel.
SHEET_W, SHEET_H, SITE_W = 2000, 1400, 200.0
MPP = SITE_W / SHEET_W
PEN, WALL_PEN = 2, 8
BLACK = 0


def draw_site() -> np.ndarray:
    img = np.full((SHEET_H, SHEET_W, 3), 255, np.uint8)
    # Building 1: thick walls, 100 m x 60 m, with one column.
    cv2.rectangle(img, (100, 100), (1100, 700), (BLACK,) * 3, WALL_PEN)
    cv2.rectangle(img, (596, 596), (604, 604), (BLACK,) * 3, cv2.FILLED)
    # Inside it: a machine, a rack, a conveyor and a zone with two machines.
    cv2.rectangle(img, (200, 200), (300, 260), (BLACK,) * 3, PEN)      # 10 x 6 m machine
    cv2.rectangle(img, (350, 200), (550, 225), (BLACK,) * 3, PEN)      # 20 x 2.5 m rack
    cv2.rectangle(img, (200, 320), (500, 330), (BLACK,) * 3, PEN)      # 30 x 1 m conveyor
    cv2.rectangle(img, (700, 200), (900, 350), (BLACK,) * 3, PEN)      # 20 x 15 m zone
    cv2.rectangle(img, (720, 220), (760, 260), (BLACK,) * 3, PEN)
    cv2.rectangle(img, (800, 220), (840, 260), (BLACK,) * 3, PEN)
    # Building 2: thin outline, 60 m x 50 m.
    cv2.rectangle(img, (1300, 100), (1900, 600), (BLACK,) * 3, PEN)
    # Cables: one straight, one L-shaped.
    cv2.line(img, (100, 900), (1900, 900), (BLACK,) * 3, PEN)
    cv2.line(img, (100, 1000), (800, 1000), (BLACK,) * 3, PEN)
    cv2.line(img, (800, 1000), (800, 1300), (BLACK,) * 3, PEN)
    # Underground path: dashed line, 2 m dashes with 1 m gaps.
    for x in range(1000, 1900, 30):
        cv2.line(img, (x, 1200), (x + 20, 1200), (BLACK,) * 3, PEN)
    return img


def write_png(img: np.ndarray, path: Path) -> None:
    ok, data = cv2.imencode(".png", img)
    assert ok
    data.tofile(str(path))


class DetectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        cls.image = cls.root / "site.png"
        write_png(draw_site(), cls.image)
        cls.prepared = prepare(cls.image)
        cls.plan = detect(cls.prepared.ink, MPP)
        cls.counts = cls.plan.counts()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_clean_sheet_is_not_warped_or_rotated(self) -> None:
        self.assertFalse(self.prepared.perspective_fixed)
        self.assertEqual(self.prepared.rotated_deg, 0.0)
        self.assertEqual(self.prepared.ink.shape, (SHEET_H, SHEET_W))

    def test_pen_width_is_measured(self) -> None:
        self.assertAlmostEqual(typical_stroke_px(self.prepared.ink), PEN, delta=1.0)

    def test_thick_walls_and_column(self) -> None:
        self.assertGreaterEqual(self.counts["wall"], 1, self.counts)
        self.assertEqual(self.counts["column"], 1, self.counts)
        wall = next(e for e in self.plan.elements if e.kind == "wall")
        xs = [x for x, _ in wall.points]
        self.assertAlmostEqual(max(xs) - min(xs), 100.0, delta=1.5)
        self.assertGreaterEqual(len(wall.holes), 1)

    def test_objects_are_sorted_by_shape(self) -> None:
        self.assertEqual(self.counts["building"], 1, self.counts)
        self.assertEqual(self.counts["zone"], 1, self.counts)
        self.assertEqual(self.counts["rack"], 1, self.counts)
        self.assertEqual(self.counts["conveyor"], 1, self.counts)
        self.assertEqual(self.counts["machine"], 3, self.counts)

    def test_cables_and_underground(self) -> None:
        self.assertEqual(self.counts["underground"], 1, self.counts)
        self.assertGreaterEqual(self.counts["cable"], 2, self.counts)
        self.assertLessEqual(self.counts["cable"], 4, self.counts)
        path = next(e for e in self.plan.elements if e.kind == "underground")
        xs = [x for x, _ in path.points]
        self.assertAlmostEqual(max(xs) - min(xs), 89.0, delta=3.0)
        longest = max(
            (e for e in self.plan.elements if e.kind == "cable"),
            key=lambda e: abs(e.points[-1][0] - e.points[0][0]),
        )
        self.assertAlmostEqual(abs(longest.points[-1][0] - longest.points[0][0]), 180.0, delta=3.0)

    def test_plan_round_trips_through_json(self) -> None:
        data = json.loads(json.dumps(self.plan.to_dict()))
        again = Plan.from_dict(data)
        self.assertEqual(again.counts(), self.counts)

    def test_bad_kind_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            Element.from_dict({"kind": "spaceship", "points": [[0, 0]]})

    def test_classify_outline_rules(self) -> None:
        p = DetectParams()
        self.assertEqual(classify_outline(30, 1, 30, p), "conveyor")
        self.assertEqual(classify_outline(20, 2.5, 50, p), "rack")
        self.assertEqual(classify_outline(10, 6, 60, p), "machine")
        self.assertEqual(classify_outline(60, 50, 3000, p), "building")

    def test_empty_sheet_warns(self) -> None:
        plan = detect(np.zeros((200, 300), np.uint8), MPP)
        self.assertEqual(plan.elements, [])
        self.assertTrue(plan.warnings)


class PreprocessTests(unittest.TestCase):
    def test_skew_is_found_and_removed(self) -> None:
        ink = np.zeros((800, 1000), np.uint8)
        for y in range(100, 700, 100):
            cv2.line(ink, (100, y), (900, y), 255, 2)
        tilted = rotate(ink, 4.0)
        self.assertAlmostEqual(abs(estimate_skew_deg(tilted)), 4.0, delta=0.6)
        self.assertAlmostEqual(estimate_skew_deg(ink), 0.0, delta=0.2)

    def test_photo_with_shadow_still_reads(self) -> None:
        img = draw_site().astype(np.float32)
        gradient = np.linspace(1.0, 0.55, SHEET_W, dtype=np.float32)[None, :, None]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "shadow.jpg"
            ok, data = cv2.imencode(".jpg", (img * gradient).clip(0, 255).astype(np.uint8))
            self.assertTrue(ok)
            data.tofile(str(path))
            prepared = prepare(path)
        counts = detect(prepared.ink, SITE_W / prepared.sheet_width_px).counts()
        self.assertEqual(counts["building"], 1, counts)
        self.assertEqual(counts["underground"], 1, counts)


class BuildTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _plan(self) -> Plan:
        return Plan(width_m=40.0, depth_m=20.0, metres_per_pixel=0.1, elements=[
            Element("machine", [(5, 5), (10, 5), (10, 8), (5, 8)]),
            Element("building", [(1, 1), (39, 1), (39, 19), (1, 19)]),
            Element("zone", [(20, 5), (30, 5), (30, 15), (20, 15)]),
            Element("cable", [(2, 18), (38, 18)]),
            Element("underground", [(2, 10), (20, 10), (20, 2)]),
        ])

    def test_one_height_and_y_up(self) -> None:
        scene = build_scene(self._plan(), BuildParams(height_m=7.5))
        (minx, miny, minz), (maxx, maxy, maxz) = scene.bounds
        self.assertAlmostEqual(maxy, 7.5, places=3)
        self.assertAlmostEqual(miny, -1.0, places=3)  # underground trench
        self.assertAlmostEqual(maxx - minx, 40.0, places=3)
        self.assertAlmostEqual(maxz - minz, 20.0, places=3)
        self.assertAlmostEqual((maxx + minx) / 2, 0.0, places=3)

    def test_plan_y_maps_to_gltf_z_without_mirroring(self) -> None:
        # The machine sits near the top-left of the sheet (small x, small y).
        scene = build_scene(self._plan())
        machine = scene.geometry["machine_0"]
        (mx0, _, mz0), (mx1, _, mz1) = machine.bounds
        self.assertAlmostEqual(mx0, 5 - 20.0, places=3)
        self.assertAlmostEqual(mz0, 5 - 10.0, places=3)
        self.assertAlmostEqual(mz1, 8 - 10.0, places=3)
        self.assertGreater(machine.volume, 0)  # faces point outward

    def test_building_is_an_open_shell(self) -> None:
        scene = build_scene(self._plan(), BuildParams(building_wall_m=0.3))
        shell = scene.geometry["building_0"]
        perimeter = 2 * (38 + 18)
        self.assertLess(shell.volume, perimeter * 0.3 * 6.0 * 1.05)

    def test_glb_and_plan_written(self) -> None:
        out = self.root / "out" / "site.glb"
        result = build_from_plan(self._plan(), out)
        self.assertTrue(out.is_file())
        loaded = trimesh.load(str(out), force="scene")
        names = set(loaded.geometry)
        self.assertTrue({"machine_0", "building_0", "zone_0", "cable_0", "underground_0", "ground"} <= names)
        plan = json.loads(Path(result["plan_path"]).read_text(encoding="utf-8"))
        self.assertEqual(plan["counts"]["machine"], 1)

    def test_bad_height_rejected(self) -> None:
        with self.assertRaises(ValueError):
            BuildParams.from_params({"height_m": 0})


class PipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.image = self.root / "site.png"
        write_png(draw_site(), self.image)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_convert_end_to_end(self) -> None:
        steps = []
        result = convert(self.image, self.root / "site.glb",
                         {"drawing_width_m": SITE_W, "height_m": 8},
                         progress=lambda p, label: steps.append(p))
        self.assertEqual(steps[-1], 100)
        self.assertEqual(result["counts"]["building"], 1)
        self.assertAlmostEqual(result["width_m"], SITE_W, places=3)
        scene = trimesh.load(result["glb_path"], force="scene")
        self.assertAlmostEqual(scene.bounds[1][1], 8.0, places=2)

    def test_zero_width_rejected(self) -> None:
        with self.assertRaises(ValueError):
            convert(self.image, self.root / "x.glb", {"drawing_width_m": 0})

    def test_processor_protocol(self) -> None:
        request = json.dumps({
            "input": {"filePath": str(self.image)},
            "params": {"drawing_width_m": SITE_W},
            "workspaceDir": str(self.root),
        }) + "\n"
        out = io.StringIO()
        with patch("sys.stdin", io.StringIO(request)), redirect_stdout(out):
            drawing_processor.run_processor()
        messages = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        done = [m for m in messages if m["type"] == "done"]
        self.assertEqual(len(done), 1, messages)
        path = Path(done[0]["result"]["filePath"])
        self.assertTrue(path.is_file())
        self.assertEqual(path.parent, self.root / "Drawings")

    def test_processor_rejects_non_images(self) -> None:
        text = self.root / "notes.txt"
        text.write_text("hi", encoding="utf-8")
        request = json.dumps({"input": {"filePath": str(text)}}) + "\n"
        out = io.StringIO()
        with patch("sys.stdin", io.StringIO(request)), redirect_stdout(out):
            drawing_processor.run_processor()
        self.assertEqual(json.loads(out.getvalue().splitlines()[-1])["type"], "error")


if __name__ == "__main__":
    unittest.main()
