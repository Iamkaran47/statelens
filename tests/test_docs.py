"""Documented links, commands and paths must match the repository."""
import importlib.util
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGES = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]
INSTALLED = {"integrate-your-app.md", "test-your-tool-agent.md", "operations.md"}  # these pages install the package first
OWN_FILES = ("runs/", "cases/", "myshop", "mybot", "tests/test_my", "dist/", ".venv")  # created by the reader


def anchors(text):
    return {re.sub(r"[^a-z0-9 -]", "", h.lower()).replace(" ", "-") for h in re.findall(r"(?m)^#+ (.+)$", text)}


def commands(text):
    for block in re.findall(r"(?ms)^```(?:bash|sh)\n(.*?)^```", text):
        yield from (line for line in block.replace("\\\n", " ").splitlines() if line.strip())


class Docs(unittest.TestCase):
    def test_relative_links_and_anchors(self):
        for page in PAGES:
            for link in re.findall(r"\]\(([^)]+)\)", page.read_text(encoding="utf8")):
                if link.startswith("http"):
                    continue
                path, _, anchor = link.partition("#")
                target = (page.parent / path).resolve() if path else page
                self.assertTrue(target.exists(), f"{page.name}: {link}")
                if anchor and target.suffix == ".md":
                    self.assertIn(anchor, anchors(target.read_text(encoding="utf8")), f"{page.name}: {link}")

    def test_commands_match_the_checkout(self):
        seen = 0
        for page in PAGES:
            for line in commands(page.read_text(encoding="utf8")):
                seen += 1
                where = f"{page.name}: {line}"
                if page.name not in INSTALLED:  # from a clone there is no `statelens` or `python` command
                    self.assertNotRegex(line, r"^(statelens|python) ", where)
                self.assertNotRegex(line, r"unittest tests\.", where)  # only discovery finds the tests
                for module in re.findall(r"python3? -m ([\w.]+)", line):
                    if module not in ("pip", "venv"):  # some Python installs leave these out
                        self.assertIsNotNone(importlib.util.find_spec(module), where)
                for word in line.split("#")[0].split():
                    if re.fullmatch(r"[\w./*-]+\.(json|py|md)", word) and "/" in word and not word.startswith(OWN_FILES):
                        self.assertTrue(list(ROOT.glob(word)), where)
        self.assertGreater(seen, 30)

    def test_no_install_name_that_is_not_published(self):
        for path in [*PAGES, *ROOT.glob("integrations/**/*.py"), *ROOT.glob("statelens/*.py")]:
            self.assertNotIn("statelens-pilot[", path.read_text(encoding="utf8"), path.name)


if __name__ == "__main__":
    unittest.main()
