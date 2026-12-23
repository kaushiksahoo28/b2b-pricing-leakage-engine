"""Fill {{tokens}} in a template from the computed summaries, so no figure is typed by hand.

    {{kpis.total_leakage_amt|usdm}}   ->  $4.94M
    {{leakage.top_accounts.0.name}}   ->  text needs no format; numbers always do
"""
import json
import re
from pathlib import Path

SUMMARIES = ("kpis", "leakage", "recovery", "data_quality")
TOKEN = re.compile(r"\{\{\s*([\w.]+)\s*(?:\|\s*(\w+)\s*)?\}\}")


def _short_money(x: float) -> str:
    return f"${x / 1e6:,.2f}M" if abs(x) >= 1e6 else f"${x / 1e3:,.0f}K" if abs(x) >= 1e3 else f"${x:,.0f}"


FORMATS = {
    "usd": "${:,.0f}".format,
    "usdm": _short_money,
    "pct": "{:.1%}".format,
    "pct2": "{:.2%}".format,
    "int": "{:,.0f}".format,
    "dec2": "{:.2f}".format,
}


def render(template: str, data: dict) -> str:
    """Raises KeyError for an unknown token, an unknown or missing format, or leftover braces."""
    result = TOKEN.sub(lambda m: _format(m, data), template)
    if "{{" in result or "}}" in result:
        raise KeyError("A {{token}} is empty, unclosed or badly formed")
    return result


def _format(match: re.Match, data: dict) -> str:
    path, fmt = match.groups()
    value = data
    for part in path.split("."):
        try:
            value = value[int(part)] if isinstance(value, list) else value[part]
        except (KeyError, IndexError, ValueError, TypeError):
            raise KeyError(f"Unknown token: {path}") from None
    if isinstance(value, str) and fmt is None:
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool) and fmt in FORMATS:
        return FORMATS[fmt](value)
    raise KeyError(f"Token {path} needs one of the formats {', '.join(FORMATS)}" if isinstance(value, (int, float))
                   else f"Token {path} cannot be shown with format {fmt}")


def load_summaries(summary_dir: Path) -> dict:
    missing = [name for name in SUMMARIES if not (summary_dir / f"{name}.json").exists()]
    if missing:
        raise SystemExit(f"Missing {', '.join(missing)} in {summary_dir}. Run: python src/export_bi.py")
    return {name: json.loads((summary_dir / f"{name}.json").read_text(encoding="utf-8")) for name in SUMMARIES}
