"""Build a standalone share copy of the exterior-only 2015/2024 PCA page."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "national-integrated-exterior.html"
REPORT = ROOT / "analysis-report.js"
DATA = ROOT / "dist" / "data" / "national-pca-integrated-exterior-2015-2024-results.json"
OUTPUT = ROOT / "national-pca-2015-2024-exterior-share.html"
DEPLOY_OUTPUT = ROOT / "dist" / OUTPUT.name


def main() -> None:
    page = PAGE.read_text(encoding="utf-8")
    report = REPORT.read_text(encoding="utf-8")
    data = json.loads(DATA.read_text(encoding="utf-8"))
    embedded = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    for original, replacement in (
        ("<", "\\u003c"),
        (">", "\\u003e"),
        ("&", "\\u0026"),
        ("\u2028", "\\u2028"),
        ("\u2029", "\\u2029"),
    ):
        embedded = embedded.replace(original, replacement)

    page = page.replace(
        '<script src="./analysis-report.js"></script>',
        "<script>\n" + report + "\n</script>",
        1,
    )
    marker = "  <script>\n    const esc="
    if marker not in page:
        raise ValueError("Could not find the page's application script")
    page = page.replace(
        marker,
        f'  <script type="application/json" id="embedded-pca-data">{embedded}</script>\n{marker}',
        1,
    )
    OUTPUT.write_text(page, encoding="utf-8")
    DEPLOY_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    DEPLOY_OUTPUT.write_text(page, encoding="utf-8")
    print(f"Wrote standalone share page to {OUTPUT}")
    print(f"Copied standalone share page to {DEPLOY_OUTPUT}")


if __name__ == "__main__":
    main()
