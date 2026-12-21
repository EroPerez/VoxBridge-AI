"""Documentation checks included in the existing Audio core unittest discovery."""
import re
import unittest
from urllib.parse import unquote, urlsplit

from scripts.update_architecture import REFERENCE, ROOT, render


class DocumentationTests(unittest.TestCase):
    def test_runtime_reference_is_current(self):
        self.assertEqual(REFERENCE.read_text(encoding="utf-8"), render(),
                         "Regenerate with python3 scripts/update_architecture.py")

    def test_local_links_and_diagram_sources(self):
        documents = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]
        for doc in documents:
            body = doc.read_text(encoding="utf-8")
            for link in re.findall(r'\]\(([^\s)]+)\)', body):
                url = urlsplit(link)
                if url.scheme or url.netloc or not url.path:
                    continue
                target = doc.parent / unquote(url.path)
                with self.subTest(document=doc.name, link=link):
                    self.assertTrue(target.exists(), f"Missing local target {target}")
            for path in re.findall(r'(?im)^click \w+ "https://github.com/eroperez/voxbridge-ai/blob/main/([^"]+)"', body):
                with self.subTest(document=doc.name, source=path):
                    self.assertTrue((ROOT / path).is_file(), f"Missing diagram source {path}")
