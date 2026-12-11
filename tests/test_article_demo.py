"""The article exports must preserve RGBW channels and exclude journey identity."""
import unittest

from tools.article.generate_lightbar_demo import monitor_rgb, public_telemetry
from foxdash_lite.telemetry import TelemetrySnapshot


class ArticleExportTests(unittest.TestCase):
    def test_white_channel_is_visible_without_changing_rgbw(self):
        self.assertEqual(monitor_rgb((0, 0, 0, 255)), (255, 255, 255))
        self.assertEqual(monitor_rgb((0, 0, 0, 0)), (0, 0, 0))

    def test_only_explicit_public_fields_leave_engine(self):
        snapshot = TelemetrySnapshot(timestamp='PRIVATE', sample=54321, rpm=1500)
        public = public_telemetry(snapshot)
        self.assertEqual(public['rpm'], 1500)
        self.assertNotIn('timestamp', public)
        self.assertNotIn('sample', public)
        self.assertNotIn('PRIVATE', str(public))
