import json
from pathlib import Path
import re
import struct
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "mobile/android/app/src/main/res"
ANDROID = "{http://schemas.android.com/apk/res/android}"


class MobileIconTests(unittest.TestCase):
    def test_android_manifest_declares_launcher_icons(self):
        app = ET.parse(ROOT / "mobile/android/app/src/main/AndroidManifest.xml").getroot().find("application")
        self.assertEqual(app.get(ANDROID + "icon"), "@mipmap/ic_launcher")
        self.assertEqual(app.get(ANDROID + "roundIcon"), "@mipmap/ic_launcher_round")

    def test_android_adaptive_icon_resources_exist(self):
        # minSdk is 26, so adaptive icons need no legacy PNG fallbacks.
        self.assertIn("minSdk 26", (ROOT / "mobile/android/app/build.gradle").read_text())
        for name in ("ic_launcher", "ic_launcher_round"):
            icon = ET.parse(RES / "mipmap-anydpi-v26" / (name + ".xml")).getroot()
            self.assertEqual(icon.tag, "adaptive-icon")
            for layer in ("background", "foreground", "monochrome"):
                self.assertIsNotNone(icon.find(layer), layer)
        self.assertTrue((RES / "drawable/ic_launcher_foreground.xml").is_file())
        colors = ET.parse(RES / "values/ic_launcher_background.xml").getroot()
        self.assertEqual([c.get("name") for c in colors], ["ic_launcher_background"])

    def test_android_foreground_stays_inside_the_safe_zone(self):
        vector = ET.parse(RES / "drawable/ic_launcher_foreground.xml").getroot()
        self.assertEqual(vector.get(ANDROID + "viewportWidth"), "108")
        data = vector.find("path").get(ANDROID + "pathData")
        # Absolute starts of each bar; the adaptive mask crops outside the central 66 of 108.
        starts = [tuple(map(float, m)) for m in re.findall(r"M(-?[\d.]+),(-?[\d.]+)", data)]
        self.assertEqual(len(starts), 4)
        for x, y in starts:
            self.assertTrue(21 <= x <= 87 and 21 <= y <= 87, (x, y))

    def test_ios_app_icon_is_a_1024_opaque_png(self):
        folder = ROOT / "mobile/ios/VoxBridge/Assets.xcassets/AppIcon.appiconset"
        contents = json.loads((folder / "Contents.json").read_text())
        image = contents["images"][0]
        self.assertEqual((image["idiom"], image["size"]), ("universal", "1024x1024"))
        png = (folder / image["filename"]).read_bytes()
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        width, height, depth, color = struct.unpack(">IIBB", png[16:26])
        self.assertEqual((width, height), (1024, 1024))
        self.assertIn(color, (0, 2), "App Store icons must not have an alpha channel")
        self.assertNotIn(b"tRNS", png)

    def test_ios_project_uses_the_app_icon(self):
        project = (ROOT / "mobile/ios/project.yml").read_text()
        self.assertIn("ASSETCATALOG_COMPILER_APPICON_NAME: AppIcon", project)
        self.assertTrue((ROOT / "mobile/ios/VoxBridge/Assets.xcassets/Contents.json").is_file())


if __name__ == "__main__":
    unittest.main()
