"""Regression checks for planned, generated, and actually displayed gameplay art."""
from io import BytesIO
from pathlib import Path
import sys
import unittest

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workflow"))
from common import Failure
from gameplay_art import inspect_cutout, inspect_sheet, sprite_expectations, subject_layouts


class GameplayArtTests(unittest.TestCase):
    def setUp(self):
        self.brief = {"items": [
            {"id": "actor-player", "priority": "P0",
             "gameplay": {"role": "player", "evidence": "source/player.gd",
                          "poses": {"idle": "standing", "attack": "lunging"}}},
            {"id": "actor-rival", "priority": "P0",
             "gameplay": {"role": "opponent", "evidence": "source/opponent.gd",
                          "poses": {"idle": "ready", "hit": "recoiling"}}},
        ]}
        self.cases = [
            {"id": "load"},
            {"id": "input", "sprites": {"actor-player": "idle", "actor-rival": "idle"}},
            {"id": "attack", "sprites": {"actor-player": "attack", "actor-rival": "hit"}},
        ]

    def test_menu_portraits_and_one_pose_of_an_animated_opponent_do_not_suffice(self):
        self.assertEqual(set(subject_layouts(self.brief, self.cases)), {"actor-player", "actor-rival"})
        self.cases[-1]["sprites"].pop("actor-rival")
        with self.assertRaisesRegex(Failure, "opponent"):
            subject_layouts(self.brief, self.cases)
        with self.assertRaisesRegex(Failure, "gameplay_art_not_applicable"):
            subject_layouts({"items": [{"id": "portrait", "priority": "P0"}]}, [{"id": "load"}])

    def test_static_and_abstract_gameplay_can_use_appropriate_art(self):
        item = self.brief["items"][0]
        item["gameplay"]["poses"] = {"placed": "token on the board"}
        self.assertEqual(set(subject_layouts({"items": [item]}, [
            {"id": "input", "sprites": {"actor-player": "placed"}},
        ])), {"actor-player"})
        self.assertEqual(subject_layouts({"items": [], "gameplay_art_not_applicable": "Text-only gameplay"}, []), {})

    def test_accepts_two_transparent_cells_and_rejects_clipped_second_pose(self):
        image = Image.new("RGBA", (128, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rectangle((12, 6, 48, 58), fill="white")
        draw.rectangle((76, 10, 115, 55), fill="red")

        def png():
            output = BytesIO()
            image.save(output, format="PNG")
            return output.getvalue()

        poses = {"idle": "standing", "attack": "lunging"}
        self.assertEqual(inspect_sheet(png(), poses), {"idle": [0, 0, 64, 64], "attack": [64, 0, 64, 64]})
        draw.rectangle((115, 18, 127, 40), fill="red")
        with self.assertRaisesRegex(Failure, "attack"):
            inspect_sheet(png(), poses)

    def test_transparent_corners_do_not_hide_a_solid_backdrop_behind_the_actor(self):
        for background in ((235, 222, 198, 255), (0, 0, 0, 0)):
            image = Image.new("RGBA", (128, 128))
            draw = ImageDraw.Draw(image)
            draw.rectangle((8, 8, 119, 119), fill=background)
            draw.ellipse((37, 23, 90, 105), fill=(27, 16, 24, 255))
            output = BytesIO()
            image.save(output, format="PNG")
            if background[3]:
                with self.assertRaisesRegex(Failure, "矩形底板"):
                    inspect_cutout(output.getvalue())
            else:
                inspect_cutout(output.getvalue())

    def test_playtest_resolves_generated_texture_and_frame_for_each_pose(self):
        layouts = subject_layouts(self.brief, self.cases)
        assets = [
            {"brief_id": name, "generator": "seedream", "path": f"game/assets/seedream/{name}.png",
             "width": 128, "height": 64, "frames": {key: [i * 64, 0, 64, 64]
                                                    for i, key in enumerate(spec["poses"])}}
            for name, spec in layouts.items()
        ]
        self.assertEqual(sprite_expectations(layouts, self.cases, assets)["attack"][1], {
            "id": "actor-rival", "pose": "hit", "texture": "res://assets/seedream/actor-rival.png",
            "region": [64, 0, 64, 64],
        })
        assets[1]["frames"]["hit"] = assets[1]["frames"]["idle"]
        with self.assertRaisesRegex(Failure, "actor-rival"):
            sprite_expectations(layouts, self.cases, assets)
