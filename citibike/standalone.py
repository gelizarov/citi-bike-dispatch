"""Bundle the station assessment and CSV tool into a single offline HTML file."""

import argparse
import re
from base64 import b64encode
from pathlib import Path

from .analytics import ROOT, write_text


REPOSITORY = "https://github.com/gelizarov/citi-bike-dispatch"
ARCHIVE = f"{REPOSITORY}/archive/refs/heads/main.zip"
DASHBOARD = ROOT / "dashboard"


def data_url(path: Path, mime: str) -> str:
    return f"data:{mime};base64,{b64encode(path.read_bytes()).decode('ascii')}"


def bundle(directory: Path = DASHBOARD) -> str:
    page = (directory / "index.html").read_text(encoding="utf-8")
    scripts = []

    def stylesheet(match):
        css = (directory / match[1]).read_text(encoding="utf-8")
        css = re.sub(
            r"""url\(["']?(cycle\.svg)(?:\?[^"')]+)?["']?\)""",
            lambda m: f'url("{data_url(directory / m[1], "image/svg+xml")}")',
            css,
        )
        return f"<style>\n{css}</style>"

    def script(match):
        source = (directory / match[1]).read_text(encoding="utf-8")
        if "</script" in source.lower():
            raise ValueError(f"В {match[1]} найден закрывающий тег script.")
        scripts.append(f"<script>\n{source}\n</script>")
        return ""

    # Resolve relative links before embedding JS so replacements never touch its strings.
    page = re.sub(r'href="\.\./(README\.md|reports/[^"]+)"', rf'href="{REPOSITORY}/blob/main/\1"', page)
    page = re.sub(
        r'<a href="archive\.html(?:\?[^"]*)?">[^<]+</a>',
        f'<a href="{ARCHIVE}">Карта в ZIP</a>', page,
    )
    template = data_url(directory / "example.csv", "text/csv;charset=utf-8")
    page = re.sub(r'href="example\.csv(?:\?[^"]*)?" download', f'href="{template}" download="example.csv"', page)
    page = re.sub(r'(<p id="unavailable"[^>]*>)[^<]+', r'\1Включите JavaScript для расчёта.', page)
    page = re.sub(r'<link rel="stylesheet" href="([\w.-]+\.css)(?:\?[^"]*)?">', stylesheet, page)
    page = re.sub(r'^[ \t]*<script defer src="([\w.-]+\.js)(?:\?[^"]*)?"></script>\n?', script, page, flags=re.M)
    if not scripts or '<script ' in page or '<link ' in page or '</body>' not in page:
        raise ValueError("Проверьте подключение скриптов и стилей в dashboard/index.html.")

    # Inline scripts ignore defer. Run them in their original order after the DOM exists.
    return page.replace("</body>", "\n".join(scripts) + "\n</body>")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / "citi-bike.html")
    args = parser.parse_args()
    write_text(args.output, bundle())
    print(f"Автономный дашборд сохранён в {args.output}")


if __name__ == "__main__":
    main()
