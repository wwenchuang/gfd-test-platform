import unittest

from PIL import Image, ImageDraw

from mobile_loading_android import (
    anchor_info,
    animation_result,
    bounded,
    flask_position,
    flask_references,
    score_anchor,
)


class LoadingEvidenceTest(unittest.TestCase):
    def test_blank_or_unrelated_pixels_cannot_be_the_first_ready_frame(self):
        content = Image.new("RGB", (160, 60), "white")
        draw = ImageDraw.Draw(content)
        draw.text((30, 19), "Content ready", fill="black")
        anchor = anchor_info(content, {"bounds": (0.17, 0.28, 0.6, 0.55)})
        self.assertLess(score_anchor(content, anchor), 48)
        self.assertGreater(
            score_anchor(Image.new("RGB", content.size, "white"), anchor), 48
        )
        unrelated = content.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        self.assertGreater(score_anchor(unrelated, anchor), 48)

    def test_partial_frame_history_does_not_establish_missing_animation(self):
        self.assertEqual(animation_result([], []), "unknown")
        self.assertEqual(animation_result([], [33, 210, 35]), "unknown")
        self.assertEqual(animation_result([3], [200]), "seen")
        self.assertEqual(animation_result([], [33, 36, 35]), "not_seen")

    def test_interval_accounts_for_both_click_and_first_frame_uncertainty(self):
        self.assertEqual(bounded((1000, 1100), 1580.8, 1642.1), [480, 643])
        self.assertEqual(bounded((1000, 1100), 900, 1050), [0, 50])

    def test_loading_template_matches_flask_but_not_plain_spinner_background(self):
        from pathlib import Path
        import mobile_loading_android

        flask = Image.open(
            Path(mobile_loading_android.__file__).with_name("mobile_loading_flask.png")
        )
        frame = Image.new("RGB", (304, 680), "#f7f8fb")
        self.assertIsNone(flask_position(frame, flask_references()))
        frame.paste(flask, (125, 255))
        self.assertIsNotNone(flask_position(frame, flask_references()))
