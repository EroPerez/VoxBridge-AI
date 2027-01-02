"""Every Spanish text Studio can show must have an English one."""
import ast
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest

PACKAGE = Path(__file__).resolve().parents[1] / "voxbridge"
UI = PACKAGE / "ui"
# Names, units and examples that read the same in both languages.
SAME = re.compile(r"^(VoxBridge.*|voxbridge|STUDIO|Model Studio|Hex|Esc|English|Español|OpenAI.*|Gemini|Gufo.*|"
                  r"Markdown \(\.md\)|Audio|Error|Local|Linux|Windows|Core Audio|Bluetooth|Whisper.*|Parakeet v3|"
                  r"NeuTTS.*|VOXBRIDGE_TTS_API_KEY|https://\S+|I have no blockers today\.|Piper|paired-device linked|"
                  r"utterance provisional|mode-card hex-model|secondary btn-ico|secondary path-browse|use strict|"
                  r"Translation|Voice|Preset|Home|Enter|Escape|Not found|Call microphone:|Call speaker:|20 min)$")


class PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.texts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        self.skip += tag in ("script", "style", "svg")
        self.texts += [v for k, v in attrs if v and k in ("title", "aria-label", "placeholder", "alt", "label")]

    def handle_endtag(self, tag):
        self.skip -= tag in ("script", "style", "svg")

    def handle_data(self, data):
        if not self.skip:
            self.texts.append(data)


def page_texts():
    parser = PageText()
    parser.feed((UI / "index.html").read_text(encoding="utf-8"))
    cleaned = (" ".join(t.split()) for t in parser.texts)
    return [t for t in cleaned if re.search("[A-Za-zÁÉÍÓÚáéíóúñ]{2}", t)]


def server_messages():
    """Spanish strings the Studio server and engine can send to the page."""
    messages = []
    for path in sorted(PACKAGE.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docstrings = {id(n.body[0].value) for n in ast.walk(tree)
                      if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body
                      and isinstance(n.body[0], ast.Expr)}
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings
                    and re.search("[áéíóúñ¿]", node.value) and re.match("[A-ZÁÉÍÓÚÑ]", node.value)
                    and node.value.endswith(".")):
                messages.append(node.value.replace("%d", "7").replace("%s", "7"))
    return messages


@unittest.skipUnless(shutil.which("node"), "node not installed")
class StudioLanguageTest(unittest.TestCase):
    def english(self, texts):
        script = ("const i=require(%s);let d='';process.stdin.on('data',c=>d+=c).on('end',()=>"
                  "console.log(JSON.stringify(JSON.parse(d).map(i.toEnglish))))" % json.dumps(str(UI / "i18n.js")))
        out = subprocess.run(["node", "-e", script], input=json.dumps(texts), capture_output=True,
                             text=True, check=True, encoding="utf-8")
        return json.loads(out.stdout)

    def assert_translated(self, texts):
        missing = [text for text, shown in zip(texts, self.english(texts)) if text == shown and not SAME.match(text)]
        self.assertEqual(missing, [])

    def test_every_page_text_has_english(self):
        self.assert_translated(page_texts())

    def test_server_messages_have_english(self):
        self.assert_translated(server_messages())

    def test_composed_messages(self):
        self.assertEqual(self.english([
            "Falta completar · Voz · manifiesto, Piper / Transcripción · Parakeet",
            "No se pudo guardar: Perfil de servidor no válido",
            "Los modelos se ejecutan en tu equipo. No hay grabación automática.",
            "3 eventos · 1 errores · 0 avisos",
            "  Detener  ",
        ]), [
            "Still needed · Voice · manifest, Piper / Transcription · Parakeet",
            "Saving failed: Invalid server profile",
            "The models run on your computer. There is no automatic recording.",
            "3 events · 1 errors · 0 warnings",
            "  Stop  ",
        ])


if __name__ == "__main__":
    unittest.main()
