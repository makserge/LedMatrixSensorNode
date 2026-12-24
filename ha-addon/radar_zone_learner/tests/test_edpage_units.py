"""The page's pure modules (geometry, YAML, actions, document, picture), run by node when there is one."""
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from radar_zone_learner.core import maptypes as T
from tests import editor_fixtures as F
from tests.editor_browser import pictures, rich

HERE = Path(__file__).resolve().parent
ASSETS = HERE.parent / "radar_zone_learner" / "shell" / "editor_assets"
NODE = shutil.which("node")


@unittest.skipIf(NODE is None, "node is not installed")
class UnitsTest(unittest.TestCase):
    def test_modules(self):
        with tempfile.TemporaryDirectory() as tmp:
            for p in ASSETS.glob("*.js"):
                shutil.copy(p, tmp)
            Path(tmp, "package.json").write_text('{"type": "module"}')
            w, h, rgb = pictures.screenshot()
            Path(tmp, "shot.rgb").write_bytes(rgb)
            bw, bh, brgb = pictures.busy_screenshot()
            Path(tmp, "busy.rgb").write_bytes(brgb)
            facts = {"rich": rich.catalog(), "busy": {"w": bw, "h": bh, "file": str(Path(tmp, "busy.rgb")), "rooms": [b for _, b, _ in pictures.CHROME_ROOMS]},
                     "vectors": F.POSE_VECTORS, "map": F.example_map(), "suggest": F.example_suggest(), "catalog": F.example_catalog(),
                     "limits": {k: getattr(T, k) for k in dir(T) if k.isupper() and isinstance(getattr(T, k), int)},
                     "screenshot": {"w": w, "h": h, "file": str(Path(tmp, "shot.rgb")), "rooms": [{"box": b, "colour": c} for _, b, c in pictures.ROOMS]}}
            Path(tmp, "facts.json").write_text(json.dumps(facts))
            r = subprocess.run([NODE, str(HERE / "editor_browser" / "units.mjs"), tmp, str(Path(tmp, "facts.json"))], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout[-6000:] + r.stderr[-3000:])
        names = re.findall(r"^T\.(\w+) = ", (HERE / "editor_browser" / "units.mjs").read_text(encoding="utf-8"), re.M)
        self.assertEqual(re.findall(r"^ok (\w+)$", r.stdout, re.M), names)


class SourceTest(unittest.TestCase):
    """What the page must never do, seen from its text."""

    def test_no_html_from_text_and_no_inline_code(self):
        for p in ASSETS.glob("*.js"):
            text = p.read_text(encoding="utf-8")
            for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", 'setAttribute("style"', "cssText"):
                self.assertNotIn(word, text, p.name)

    def test_all_imports_exist(self):
        for p in ASSETS.glob("*.js"):
            for names, f in re.findall(r"import \{([^}]*)\} from \"\./([a-z0-9_]+\.js)\"", p.read_text(encoding="utf-8")):
                export = re.search(r"^export \{([^}]*)\}", (ASSETS / f).read_text(encoding="utf-8"), re.M).group(1)
                have = {n.strip() for n in export.split(",")}
                self.assertLessEqual({n.strip() for n in names.split(",")}, have, (p.name, f))

    def test_labels_are_english(self):
        for p in ASSETS.iterdir():
            self.assertIsNone(re.search("[\u0400-\u04ff]", p.read_text(encoding="utf-8")), p.name)


if __name__ == "__main__":
    unittest.main()
