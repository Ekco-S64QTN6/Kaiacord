"""A self-model whose claims move with what she actually says."""
from utils.core import self_claims as sc

TURNS = ["honestly, i don't know the answer to that one and i'd rather not guess.",
         "yeah that's wrong. the patch landed in 2019, not 2021, check the changelog.",
         "sure, whatever you think is best, you're probably right about all of it."]


def test_seeded_claims_need_a_real_quote():
    reply = {"claims": [{"claim": "I admit when I don't know", "quote": "i don't know the answer to that one"},
                        {"claim": "I am endlessly patient", "quote": "i am endlessly patient"}]}
    claims = sc.apply_seed(reply, TURNS, 1.0)
    assert [c["claim"] for c in claims] == ["i admit when i don't know"]


def test_a_claim_goes_down_when_her_words_go_against_it():
    claims = [{"claim": "i hold my ground on facts", "confidence": 0.6, "evidence": []}]
    events = sc.apply_review(claims, [0], {"results": [{"i": 0, "supports": [],
        "contradicts": ["whatever you think is best, you're probably right"]}]}, TURNS, 2.0)
    assert claims[0]["confidence"] == 0.48 and events[0]["type"] == "self_claim_weakened"
    # An invented quote moves nothing.
    sc.apply_review(claims, [0], {"results": [{"i": 0, "contradicts": ["i always cave instantly"]}]}, TURNS, 3.0)
    assert claims[0]["confidence"] == 0.48


def test_the_self_model_is_shown_only_when_asked(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "STORE", str(tmp_path / "self.json"))
    sc.save([{"claim": "i admit when i don't know", "confidence": 0.7}])
    assert "i admit when i don't know (0.7)" in sc.note("kaia, what are you like when you're stuck?")
    assert sc.note("what's the weather like") == ""


def test_the_small_hours_look_back_on_the_day_before(tmp_path, monkeypatch):
    """Asked at a quarter to four for "today", she had said next to nothing yet, and no
    claim was held up against anything for ten nights."""
    from datetime import datetime
    folder = tmp_path / "Ekco_1"
    folder.mkdir()
    long = "that is the sort of thing i would say about it, number"
    for day, hours in (("2026-12-16", (2, 20)), ("2026-12-17", (2, 5, 14, 21, 23)), ("2026-12-18", (1,))):
        (folder / f"interactions_{day.replace('-', '')}.md").write_text("".join(
            f"[{day} {h:02d}:10:00] Ekco: go on\n[{day} {h:02d}:10:05] Kaia: {long} {day[-2:]}-{h}.\n" for h in hours),
            encoding="utf-8")
    monkeypatch.setattr(sc, "LOGS", tmp_path)
    said = sc.her_turns(1, datetime(2026, 12, 18, 3, 45))
    assert [t.rsplit(" ", 1)[1].rstrip(".") for t in said] == ["17-5", "17-14", "17-21", "17-23", "18-1"]
