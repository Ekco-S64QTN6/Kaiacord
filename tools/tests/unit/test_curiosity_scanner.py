"""The curiosity scanner quotes what the user said, from the user's own log."""
import time
from datetime import datetime

from utils.core import curiosity_scanner as cs
from utils.core.chat_turns import parse


def _logs(tmp_path, folder, text):
    d = tmp_path / "user_logs" / folder
    d.mkdir(parents=True)
    (d / "interactions_20260922.md").write_text(text, encoding="utf-8")
    return d


def test_the_folder_is_found_by_id_then_by_name(tmp_path):
    chat = _logs(tmp_path, "Ekco_177011971818782721", "x")
    found = cs._find_user_log_dir("177011971818782721", "Ekco", str(tmp_path))
    assert found == str(chat)
    assert cs._find_user_log_dir("999", "Ekco", str(tmp_path)) == str(chat)
    assert cs._find_user_log_dir("999", "Nobody", str(tmp_path)) is None


def test_an_account_elsewhere_is_nobody_on_the_server(tmp_path):
    """A login that is also a member's name was asked how the member's plans went."""
    _logs(tmp_path, "Ekco_177011971818782721", "x")
    theirs = _logs(tmp_path, "social_twitch_some_login__", "x")
    find = lambda uid, name: cs._find_user_log_dir(uid, name, str(tmp_path))
    assert find("social_twitch_some_login__", "Ekco") == str(theirs)
    assert find("social_twitch_ekco", "Ekco") is None
    assert find("519557167779676160", "Ekco") is None, "a real id with no log is not looked up by name"


def test_a_plan_from_a_file_only_touched_today_is_not_recent(tmp_path):
    folder = _logs(tmp_path, "Cara_177011971818782721", "")
    (folder / "interactions_202606_archive.md").write_text(
        "[2026-06-02 10:00:00] Cara: i'll try the new driver tonight\n", encoding="utf-8")
    ask = lambda: cs.get_curiosity_prompt("177011971818782721", "Cara", str(tmp_path), {})
    assert ask() is None
    now = datetime.fromtimestamp(time.time() - 3600)
    (folder / f"interactions_{now:%Y%m%d}.md").write_text(
        f"[{now:%Y-%m-%d %H:%M:%S}] Cara: hello again\n\ni'll fix the fan bracket tomorrow\n", encoding="utf-8")
    assert "fix the fan bracket" in ask()


def test_kaia_is_never_quoted_as_the_user():
    log = (
        "---\nsummary: \"\"\n---\n"
        "[2026-09-22 03:09:07] Ekco: status?\n"
        "[2026-09-22 03:09:07] Kaia: i'll try to remain grounded in the data.\n"
        "i'm planning to reread the logs.\n"
        "[2026-09-22 03:10:00] Ekco: nice\n[2026-09-22 03:10:00] Kaia: i'll check the cron job later.\n"
    )
    assert cs._find_unresolved_mentions(parse(log)) == []


def test_the_users_own_intent_is_found_most_recent_first():
    log = (
        "[2026-09-22 03:09:07] Ekco: i'll try the new driver tonight\n"
        "[2026-09-22 03:09:07] Kaia: good luck.\n"
        "[2026-09-22 04:00:00] Ekco: going to fix the fan bracket tomorrow\n"
        "and I'm working on the case mod too\n"
    )
    found = cs._find_unresolved_mentions(parse(log))
    assert found[0] == "and I'm working on the case mod too"
    assert "i'll try the new driver tonight" in found
