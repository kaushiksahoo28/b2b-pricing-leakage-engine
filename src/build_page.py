"""Build the live page, docs/index.html, from the computed results. MySQL is not needed.

Run from the repo root, after export_bi.py:  python src/build_page.py
The page is one self-contained file. It holds summary figures only, never invoice lines.
"""
import json
from pathlib import Path

from config import ROOT
from render import load_summaries, render

SUMMARY_DIR = ROOT / "outputs" / "summary"
EXPLORER = ROOT / "outputs" / "web" / "explorer.json"
WEB = ROOT / "src" / "web"
PAGE_TEMPLATE = WEB / "page.template.html"
PAGE = ROOT / "docs" / "index.html"


def build_page(summaries: dict, explorer: dict) -> str:
    page = render(_read(PAGE_TEMPLATE), summaries)
    scenarios = {name: {share: {k: v for k, v in result.items() if k != "kept_share"} for share, result in shares.items()}
                 for name, shares in summaries["recovery"]["scenarios"].items()}
    # "<" is escaped so that no name in the data can close the script tag.
    data = json.dumps({"data": explorer, "recovery": scenarios}, ensure_ascii=False,
                      separators=(",", ":")).replace("<", "\\u003c")
    for mark, text in (("/*STYLE*/", _read(WEB / "style.css")), ("/*ENGINE*/", _read(WEB / "engine.js")),
                       ("/*APP*/", _read(WEB / "app.js")), ("/*DATA*/", data)):
        assert page.count(mark) == 1, mark
        page = page.replace(mark, text.strip())
    return page


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def main() -> None:
    summaries = load_summaries(SUMMARY_DIR)
    if not EXPLORER.exists():
        raise SystemExit(f"Missing {EXPLORER.name} in {EXPLORER.parent}. Run: python src/export_bi.py")
    PAGE.write_text(build_page(summaries, json.loads(_read(EXPLORER))), encoding="utf-8", newline="\n")
    print(f"Wrote {PAGE.relative_to(ROOT).as_posix()} ({PAGE.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
