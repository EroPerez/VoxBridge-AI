"""Static accessibility contracts for the Studio interface.

Runtime rendering is covered by the browser smoke script; these checks guard
the markup itself: every control needs an accessible name, buttons need
names, label references and ids must stay valid, and dynamic content needs
live regions.
"""
import re
import unittest
from html.parser import HTMLParser
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "voxbridge/ui/index.html"


class PageCollector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ids = []
        self.label_for = []
        self.controls = []  # (kind, id, aria_label, title, wrapped_in_label)
        self.buttons = []   # (id, aria_label, text)
        self.lang = None
        self.title = ""
        self.live_regions = 0
        self._label_depth = 0
        self._button = None
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "html":
            self.lang = attrs.get("lang")
        if attrs.get("id"):
            self.ids.append(attrs["id"])
        if tag == "label":
            self._label_depth += 1
            if attrs.get("for"):
                self.label_for.append(attrs["for"])
        if tag == "title":
            self._in_title = True
        if attrs.get("aria-live"):
            self.live_regions += 1
        if tag in ("input", "select", "textarea", "meter"):
            if not (tag == "input" and attrs.get("type") == "hidden"):
                self.controls.append((tag, attrs.get("id"), attrs.get("aria-label"),
                                      attrs.get("title"), self._label_depth > 0,
                                      "hidden" in attrs))
        if tag == "button":
            self._button = [attrs.get("id"), attrs.get("aria-label"), ""]

    def handle_endtag(self, tag):
        if tag == "label" and self._label_depth:
            self._label_depth -= 1
        if tag == "title":
            self._in_title = False
        if tag == "button" and self._button is not None:
            self.buttons.append(tuple(self._button))
            self._button = None

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self._button is not None:
            self._button[2] += data


class StudioAccessibilityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.parser = PageCollector()
        cls.parser.feed(UI.read_text(encoding="utf-8"))
        cls.parser.close()

    def test_every_control_has_an_accessable_name(self):
        # Hidden controls (legacy selects kept in sync by script) are outside
        # the accessibility tree and need no name.
        unnamed = [control for control in self.parser.controls
                   if not control[5] and not control[2] and not control[3] and not control[4]
                   and not (control[1] and control[1] in self.parser.label_for)]
        self.assertEqual(unnamed, [], "Controls without an accessible name")

    def test_label_references_resolve_and_ids_are_unique(self):
        broken = [reference for reference in self.parser.label_for
                  if reference not in self.parser.ids]
        self.assertEqual(broken, [])
        duplicates = sorted({i for i in self.parser.ids if self.parser.ids.count(i) > 1})
        self.assertEqual(duplicates, [])

    def test_buttons_have_accessible_names(self):
        unnamed = [button for button in self.parser.buttons
                   if not (button[2] or "").strip() and not button[1]]
        self.assertEqual(unnamed, [])

    def test_language_and_title_declared(self):
        self.assertTrue(self.parser.lang)
        self.assertTrue(self.parser.title.strip())

    def test_live_region_for_dynamic_content(self):
        self.assertGreaterEqual(self.parser.live_regions, 1)

    def test_stop_buttons_advertise_the_emergency_shortcut(self):
        html = UI.read_text(encoding="utf-8")
        for button_id in ("global-stop", "stop"):
            match = re.search(r'<button id="%s"[^>]*>' % button_id, html)
            self.assertIsNotNone(match, button_id)
            self.assertIn("Esc", match.group(0))
            self.assertIn('aria-keyshortcuts="Escape"', match.group(0))

    def test_settings_links_the_user_guide(self):
        html = UI.read_text(encoding="utf-8")
        settings = html.split('<section id="settings"', 1)[1].split("</section>", 1)[0]
        self.assertIn("docs/user-guide.md", settings)

    def test_ui_rejects_stale_server_payloads(self):
        # A Studio process older than the on-disk UI must surface actionable
        # guidance instead of a TypeError from missing /api/info fields.
        js = (UI.parent / "app.js").read_text(encoding="utf-8")
        self.assertIn("function requireInfoFields", js)
        # Every /api/info fetch must be validated (count may grow with new flows).
        self.assertEqual(js.count('await api("info")'),
                         js.count('requireInfoFields(await api("info"))'))
        self.assertGreaterEqual(js.count('requireInfoFields(await api("info"))'), 2)
        self.assertIn("e.stale", js)


if __name__ == "__main__":
    unittest.main()