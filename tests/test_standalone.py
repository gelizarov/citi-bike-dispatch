import re
import unittest
from base64 import b64decode

from citibike.standalone import ARCHIVE, DASHBOARD, REPOSITORY, bundle


class StandaloneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = bundle()

    def test_published_dashboard_matches_sources(self):
        published = DASHBOARD.parent / "dist" / "citi-bike.html"
        self.assertEqual(published.read_text(encoding="utf-8"), self.page,
                         "Пересоберите дашборд командой python3 -m citibike.standalone")

    def test_scripts_are_inline_after_the_form_in_source_order(self):
        source = (DASHBOARD / "index.html").read_text(encoding="utf-8")
        paths = re.findall(r'<script[^>]+src="([^"?]+)', source)
        self.assertIn("november.js", paths)
        self.assertIn("assessment.js", paths)
        self.assertIn("history-data.js", paths)
        self.assertIn("history-view.js", paths)
        for dependency in ["demand-data.js", "demand.js", "dispatch-sample.js", "dispatch-feed.js", "dispatch-distance.js",
                           "dispatch-shift.js", "dispatch-input.js", "history-risk.js", "history-view.js"]:
            self.assertLess(paths.index(dependency), paths.index("dispatch-view.js"))
        scripts = re.findall(r"<script>\n(.*?)\n</script>", self.page, re.S)
        self.assertEqual(scripts, [(DASHBOARD / name).read_text(encoding="utf-8") for name in paths])
        self.assertGreater(self.page.index("<script>"), self.page.index("</main>"))
        self.assertNotRegex(self.page, r"<script[^>]+src=")

    def test_styles_logo_and_csv_do_not_need_a_server(self):
        self.assertNotIn('<link rel="stylesheet"', self.page)
        self.assertIn("<style>", self.page)
        self.assertNotRegex(self.page, r'''url\(["']?(?!data:)[\w./]''')
        logo = re.search(r'data:image/svg\+xml;base64,([^"]+)', self.page)
        template = re.search(r'data:text/csv;charset=utf-8;base64,([^"]+)" download="example.csv"', self.page)
        self.assertEqual(b64decode(logo[1]), (DASHBOARD / "cycle.svg").read_bytes())
        self.assertEqual(b64decode(template[1]), (DASHBOARD / "example.csv").read_bytes())

    def test_only_optional_materials_link_out_to_github(self):
        self.assertIn(f'href="{ARCHIVE}"', self.page)
        self.assertIn(f'href="{REPOSITORY}/blob/main/README.md"', self.page)
        self.assertIn(f'href="{REPOSITORY}/blob/main/reports/archive/tuning.md"', self.page)
        for href in re.findall(r'href="([^"]+)"', self.page):
            self.assertTrue(href.startswith(("#", "data:", REPOSITORY)), href)
            if href.startswith(f"{REPOSITORY}/blob/main/"):
                path = href.removeprefix(f"{REPOSITORY}/blob/main/").split("#")[0]
                self.assertTrue((DASHBOARD.parent / path).is_file(), path)


if __name__ == "__main__":
    unittest.main()
