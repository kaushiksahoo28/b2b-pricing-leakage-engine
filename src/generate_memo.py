"""Milestone 4: write the Executive Margin Recovery Memo.

Run from the repo root, after export_bi.py:
    python src/generate_memo.py --dry-run     fills docs/MEMO.template.md; needs no API key
    python src/generate_memo.py               a language model writes the draft

The model never supplies a figure. It sees only the JSON summaries and must write figures as
{{tokens}}. A draft with any typed number is rejected, and the script fills in the real values.
"""
import argparse
import json
import os
import re
from pathlib import Path

import anthropic
from dotenv import load_dotenv

from config import ROOT
from render import FORMATS, TOKEN, load_summaries, render

SUMMARY_DIR = ROOT / "outputs" / "summary"
MEMO = ROOT / "outputs" / "EXECUTIVE_MEMO.md"
TEMPLATE = ROOT / "docs" / "MEMO.template.md"
DEFAULT_MODEL = "claude-opus-5-6"
MAX_TOKENS = 16_000

# Added by code to every memo, so a draft cannot leave it out.
FOOTER = """
---
*Based on synthetic data. Leakage rates are generator settings, not market evidence. Every figure is filled in by \
`src/generate_memo.py` from `outputs/summary/`.*
"""

_NUMBER_WORDS = re.compile(
    r"\b(two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|(?:thir|four|fif|six|seven|eigh|nine)teen|"
    r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundreds?|thousands?|millions?|billions?|dozens?|"
    r"percent|per cent|half|halves|halved?|doubled?|twice|tripled?|thrice)\b", re.IGNORECASE)

SYSTEM = """You write a one-page Executive Margin Recovery Memo in Markdown for a B2B distributor's leadership team. \
The user message is JSON with all the facts you may use.

Write every figure as a token that points into the JSON, with a format: {{kpis.total_leakage_amt|usdm}}. \
Use a number for list positions: {{leakage.ranked.0.amount|usdm}}. Text values take no format: \
{{leakage.ranked.0.name}}.
Formats: usdm (short money), usd (exact money), pct (one decimal), pct2 (two decimals), int, dec2. \
Ratios are stored as fractions, so use pct.

A program fills in the tokens and rejects the draft if it finds any digit, $, % or number word ("two", "half", \
"million", "percent") outside a token. So use bullets instead of numbered lists, and do not state sums, differences \
or comparisons that are not in the JSON.

Cover, in this order: the headline; where margin leaks; what is realistically recoverable; the main actions, each \
with an owner by role; risks and assumptions. Keep these facts straight:
- kpis.total_leakage_amt is what leaked. recovery.scenarios.*.r100.net is what is worth recovering after lost volume \
and churn. Always give both, with the pessimistic to optimistic range.
- Amounts cover the whole period from kpis.first_month to kpis.last_month, unless the name ends in per_year.
- recovery.guardrail.max_price_increase is the largest safe price increase.
- State recovery.churn.evidence plainly. Do not claim that price increases cause churn.

Write in plain, short sentences. Reply with the memo only, starting with its title."""


class MemoValidationError(Exception):
    """The draft contains a figure that did not come from the summaries."""


def validate_draft(draft: str, data: dict) -> None:
    problems = []
    try:
        render(draft, data)
    except KeyError as err:
        problems.append(str(err.args[0]))
    prose = TOKEN.sub(" ", draft)
    typed = re.findall(r"[$€£]?\d[\d.,]*[%KMB]?|[$€£%]", prose) + [m.group(0) for m in _NUMBER_WORDS.finditer(prose)]
    if typed:
        problems.append("Figures outside a token: " + ", ".join(dict.fromkeys(typed)))
    if not draft.strip():
        problems.append("The draft is empty")
    if problems:
        raise MemoValidationError("; ".join(problems))


def generate_memo(summary_dir: Path = SUMMARY_DIR, dry_run: bool = False, client=None, out: Path = MEMO) -> Path:
    """Write the memo and return its path. On any failure an existing memo is left untouched."""
    data = load_summaries(summary_dir)
    if dry_run:
        draft = TEMPLATE.read_text(encoding="utf-8")
        validate_draft(draft, data)
    else:
        draft = _draft_with_model(client or _client(), data)
    memo = render(draft.strip() + "\n" + FOOTER, data)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(memo, encoding="utf-8", newline="\n")
    return out


def _client() -> anthropic.Anthropic:
    load_dotenv(ROOT / ".env")
    if not os.getenv("ANTHROPIC_API_KEY"):
        raise SystemExit("ANTHROPIC_API_KEY is not set in .env. Add it, or run with --dry-run to use the template.")
    return anthropic.Anthropic()


def _draft_with_model(client: anthropic.Anthropic, data: dict) -> str:
    messages = [{"role": "user", "content": json.dumps(data, ensure_ascii=False)}]
    problem = ""
    for _ in range(2):
        response = _ask(client, messages)
        draft = "".join(block.text for block in response.content if block.type == "text")
        try:
            validate_draft(draft, data)
            return draft
        except MemoValidationError as err:
            problem = str(err)
            messages += [{"role": "assistant", "content": response.content},
                         {"role": "user", "content": f"The draft was rejected. {problem}. Allowed formats: "
                                                     f"{', '.join(FORMATS)}. Send the full corrected memo."}]
    raise SystemExit(f"The memo was not written: both drafts failed the figure check. {problem}")


def _ask(client: anthropic.Anthropic, messages: list) -> anthropic.types.Message:
    try:
        response = client.messages.create(model=os.getenv("LLM_MODEL") or DEFAULT_MODEL, max_tokens=MAX_TOKENS,
                                          system=SYSTEM, messages=messages)
    except anthropic.AuthenticationError:
        raise SystemExit("The API rejected ANTHROPIC_API_KEY. Check the key in .env.") from None
    except anthropic.NotFoundError:
        raise SystemExit("The API does not know the model in LLM_MODEL. Check .env.") from None
    except anthropic.RateLimitError:
        raise SystemExit("The API rate limit was reached. Try again later.") from None
    except anthropic.APIStatusError as err:
        raise SystemExit(f"The API returned an error ({err.status_code}): {err.message}") from None
    except anthropic.APIConnectionError:
        raise SystemExit("Could not reach the API. Check the network connection.") from None
    if response.stop_reason != "end_turn":
        raise SystemExit(f"The memo was not written: the model stopped early ({response.stop_reason}).")
    return response


def main() -> None:
    parser = argparse.ArgumentParser(description="Write outputs/EXECUTIVE_MEMO.md from the computed summaries.")
    parser.add_argument("--dry-run", action="store_true", help="fill the built-in template; no API key needed")
    args = parser.parse_args()
    path = generate_memo(dry_run=args.dry_run)
    print(f"Wrote {path.relative_to(ROOT).as_posix()} " + ("from the template." if args.dry_run else
          "from a model draft. Every figure is computed, but read the wording before you share it."))


if __name__ == "__main__":
    main()
