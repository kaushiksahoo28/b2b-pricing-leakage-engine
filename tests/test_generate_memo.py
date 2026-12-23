"""Milestone 4 checks: the memo can only contain computed figures."""
import json
import re

import anthropic
import httpx2
import pytest

import generate_memo as gm
from config import ROOT
from export_bi import SUMMARIES, load_summaries

SUMMARY_DIR = ROOT / "outputs" / "summary"
GOOD = "# Memo\n\nWe leaked {{kpis.total_leakage_amt|usdm}}, or {{kpis.leakage_rate|pct}} of contract revenue."


@pytest.fixture(scope="module")
def data():
    return load_summaries(SUMMARY_DIR)


@pytest.fixture(autouse=True)
def no_real_key(monkeypatch):
    """No test may reach the paid API."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")


def fake_client(*drafts, stop_reason="end_turn"):
    """The real SDK over a fake network, so an invalid request shape would still fail."""
    sent, queue = [], list(drafts)

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx2.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": "stub", "stop_reason": stop_reason,
            "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1},
            "content": [{"type": "text", "text": queue.pop(0)}]})
    client = anthropic.Anthropic(api_key="test", http_client=anthropic.DefaultHttpxClient(
        transport=httpx2.MockTransport(handler)))
    return client, sent


def test_dry_run_memo_is_complete_and_matches_the_data(tmp_path, data):
    memo = gm.generate_memo(SUMMARY_DIR, dry_run=True, out=tmp_path / "memo.md").read_text(encoding="utf-8")
    assert "{{" not in memo and "synthetic" in memo.lower()
    assert f"${data['kpis']['total_leakage_amt'] / 1e6:.2f}M" in memo
    assert f"${data['recovery']['scenarios']['base']['r100']['net'] / 1e6:.2f}M" in memo
    assert len(re.findall(r"\w+", memo)) <= 600                     # about one page


def test_template_itself_contains_no_typed_figures(data):
    gm.validate_draft(gm.TEMPLATE.read_text(encoding="utf-8"), data)


def test_committed_memo_uses_current_figures(data):
    """Whoever wrote the draft, every figure in it must be one the current data can produce."""
    memo = (ROOT / "outputs" / "EXECUTIVE_MEMO.md").read_text(encoding="utf-8")
    assert f"${data['kpis']['total_leakage_amt'] / 1e6:.2f}M" in memo and "{{" not in memo


@pytest.mark.parametrize("bad", [
    "We lost $4.2M", "Leakage was {{kpis.total_leakage_amt|usdm}}, up 3%", "About five million was lost",
    "Roughly half of it is recoverable", "Costs doubled to twice the level", "{{kpis.invented|usd}}",
    "{{kpis.total_leakage_amt}}", "An unclosed {{kpis.total_leakage_amt|usdm", "Two reps caused it", "",
])
def test_invented_figures_are_rejected(bad, data):
    with pytest.raises(gm.MemoValidationError):
        gm.validate_draft(bad, data)


def test_two_bad_drafts_publish_nothing(tmp_path):
    client, sent = fake_client("We lost $4.2M", "We lost $4.3M")
    with pytest.raises(SystemExit, match="not written"):
        gm.generate_memo(SUMMARY_DIR, client=client, out=tmp_path / "memo.md")
    assert not (tmp_path / "memo.md").exists() and len(sent) == 2


def test_failed_run_keeps_the_previous_memo(tmp_path):
    path = tmp_path / "memo.md"
    path.write_text("last good memo")
    client, _ = fake_client("$1", "$2")
    with pytest.raises(SystemExit):
        gm.generate_memo(SUMMARY_DIR, client=client, out=path)
    assert path.read_text() == "last good memo"


def test_a_bad_draft_is_corrected_on_the_second_try(tmp_path, data):
    client, sent = fake_client("We lost $4.2M", GOOD)
    memo = gm.generate_memo(SUMMARY_DIR, client=client, out=tmp_path / "memo.md").read_text(encoding="utf-8")
    assert f"${data['kpis']['total_leakage_amt'] / 1e6:.2f}M" in memo
    assert "synthetic" in memo.lower()                              # added by code, not left to the model
    assert "4.2" in sent[1]["messages"][-1]["content"]              # told what was wrong


def test_model_sees_only_the_four_summaries(tmp_path, data):
    client, sent = fake_client(GOOD)
    gm.generate_memo(SUMMARY_DIR, client=client, out=tmp_path / "memo.md")
    payload = json.loads(sent[0]["messages"][0]["content"])
    assert set(payload) == set(SUMMARIES) == {"kpis", "leakage", "recovery", "data_quality"}
    assert payload == data and "INV-" not in json.dumps(sent)


@pytest.mark.parametrize("reason", ["refusal", "max_tokens"])
def test_incomplete_answers_are_not_published(tmp_path, reason):
    client, _ = fake_client(GOOD, stop_reason=reason)
    with pytest.raises(SystemExit, match=reason):
        gm.generate_memo(SUMMARY_DIR, client=client, out=tmp_path / "memo.md")
    assert not (tmp_path / "memo.md").exists()


def test_missing_key_gives_a_clear_message(tmp_path):
    with pytest.raises(SystemExit, match="ANTHROPIC_API_KEY"):
        gm.generate_memo(SUMMARY_DIR, out=tmp_path / "memo.md")


def test_missing_summaries_say_what_to_run(tmp_path):
    with pytest.raises(SystemExit, match="export_bi.py"):
        gm.generate_memo(tmp_path, dry_run=True, out=tmp_path / "memo.md")
