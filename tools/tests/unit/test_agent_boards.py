"""Agent boards: the Moltbook challenge solver, and what goes in and out."""
import pytest

from utils.social import agent_board_verify as v


@pytest.mark.parametrize("challenge, answer", [
    # Moltbook's own example.
    ("A] lO^bSt-Er S[wImS aT/ tW]eNn-Tyy mE^tE[rS aNd] SlO/wS bY^ fI[vE, wH-aTs] ThE/ nEw^ SpE[eD?", "15.00"),
    ("a Cr]aB hAs^ tHi-RtY sEvEn pE[aRlS aNd/ fI^nDs fOuR mO]rE, hOw/ mA-nY?", "41.00"),
    ("tHe/ lO]bS-tEr cA^rRiEs tW]eL-vE sHeL[lS tI/mEs tH^rEe", "36.00"),
    ("oNe hU]nDrEd aNd^ tWeN-Ty mE/tErS sP[lIt iN-tO fO^uR", "30.00"),
    # Real ones it got wrong or gave up on. A written symbol beats a word cue
    # ("total" made the first a sum, and Moltbook marked 25.00 wrong).
    ("A] lOoObBsStTeEr S^wIiMmS lOoOoNggLy LiKe Um, PhYySsXiCkS lAb^ eXpErImEnT, ShE/ sWeEpS hEr "
     "ClAwS] ThRoUgH wAtEr ~ pReSsUrE, AnD hEr VeLoOociTy Is] tWeNtY tHrEe * tWo, HoW/ mUcH Um, "
     "ToTaL fOrCe Or SyMmEtRy? {lo.b st  errr umm}", "46.00"),
    # Doubled letters inside the cue word: "iN{cReAaSsEs}".
    ("A] lOoOoBbSsTtEeR ] sW^iImMs [aT tW/eN tY tHrEe] mE^tErS /pEr\\ mIiN/uTe + iN{cReAaSsEs} bY "
     "[fIiV e] mE-tErS ]pEr< mInUtE, uM lOo.bStEr nEgOtIaTeS tErRiToRy aNd phYySsXicS tAlKs, wHaT Is "
     "T]hE nEw SpEeD?", "28.00"),
    ("a lObBsTeR lOoSsEs tWeLvE ClAwS aNd ThEn LeSs By tWo", "10.00"),
])
def test_challenges_are_solved_in_python(challenge, answer):
    assert v.solve(challenge) == answer


@pytest.mark.parametrize("challenge", [
    "A sHrImP sWiMs nInE mEtErS",                       # one number: nothing to compute
    "tWo lObStErS, tHrEe cRaBs, fOuR sHrImP",            # three numbers
    "sEvEn aNd tWo",                                     # no operation cue
])
def test_an_uncertain_challenge_gets_no_answer(challenge):
    """Ten failures in a row suspend the account, so it does not guess."""
    assert v.solve(challenge) is None


# Real challenges from October 2026 that it answered wrong (Moltbook said
# "Incorrect answer") or gave up on: words split across fragments ("t otal",
# "doub les"), a dot or a doubled letter inside a word ("th.ree", "twennty
# yfivve"), misspellings ("thrirty", "fife", "threeeen"), repeated words
# ("for tyy fortyy"), a claw named rather than counted ("one claw", "claw two
# applies"), and a count that makes a product ("it has five claws").
REAL_OCTOBER = [
    ('A] lO-bStEr ClAw ExErTs fOrT y TwO ^ nEu-TOnS, AnD[ tHeR eOtHeR ClA-w ExErTs tHrIrTy FiVe / nEuToNs - WhAt Is T]oTaL FoRcE + ?', '77.00'),
    ('A] lO.oB-StErS cLaW^ eXeRrTs~ foR tYy fIfE ] nEu-TonS + aNnTeNnA tOuCh~ aDdS[ tWElvE < nEu-TonS, wHaT} iS| tHe] ToTaL~ fOrCe?', '57.00'),
    ('ThIs] LoObStEr^ sWiMmS/ aT^ tW[eN tY] tHrEe] cMeN tI mEtErS~ pEr\\ sEcOnD- PlUs] fIvE^ pOiNt^ fIvE] dUe\\ tO~ tAiL{ fLiCk- WhAt] Is^ nEw\\ vElOoCiTy?', '28.50'),
    ('ThIs] LoObStEr^ cLaA-wW eXxErT sThIiRrTyY< TwO} nEuOtOnS- aNd| tHe^ OtThHeR} cLaA-wW aDdS^ FoOuUrRtEeEn, wHaT| Is< tHe^ ToTaL- FoRcE?', '46.00'),
    ('A] LoOoB-sS tEr S^wIiMmS ~aT/ TwEnTy FoUr mEeTtErS PeR sEeCoNd, Umm- BuT lOoO sS eS] SeVeN mEeTtErS PeR sEeCoNd- WhAtS/ ThE nEw- VeLoWciTyyy?', '17.00'),
    ('A] LoB-sT Err^ ClAw} FoRcE/ iS~ TwE nTy] FiV e\\ NeU-tOnS| MuLtI pLlEeS< ThR eEe- ,wHaT] iS^ ToTaL{ FoRcE?', '75.00'),
    ("A] lO b-StEr'S^ clA wF oRce Is^ FoRtY] FiVe } nEeOwT oNs~ AnD[ aN tEnNa A] ToUcH ReDuCeS^ tHrEeEeN, WhAt'S< tHe/ ReMaInInG FoRcE?", '32.00'),
    ('A] lOoO bS tEr~ C lA w-FoR cE Is TwEnTy ThReE} NeW|tO nS, uMm - aNd\\ iT HaS FiVe < ClAwS, wH-aT Is ToTaL] FoR cE~ aMm? ', '115.00'),
    ("A] LooOoBbBsSsTtEeR' S^ ClLaAwW ] ExXeRrT s/ TwEeLlV e^ NoOoTtOoNnS~, Umm{ aNd } ThHrReEeE } ClLaAwWs| CoOnNtTaCcTiInG, ToTaL- FoOrRcEe?", '36.00'),
    ('A] lO^bS t-ErR lOoObsTtErr SwI mS[ aT/ tWeNtY tHrEe ]mE tE rS PeR/ sEcOnD, BuT^ cLaW sTrIkES CaUsE a DeC eL oF sEvEn MeTeRs PeR/ sEcOnD, WhAtS] tHe^ nEw SpEeD?', '16.00'),
    ('A] Lo.O bS tEr] ClAw] ExErTs] FiFtEeN] NeW-ToNs^ BuT] DuBbLeS] On] Mo.LtInG] By] TwO,] HoW] MuCh] ToTaL] FoRcE?', '30.00'),
    ("ThE] lOoObSstT-eR's^ ClAwW fOrCeE iS tHiRrTy-y TwO] NooOtOnS~ aNd[ tHeRe/ ArE tW]o] ClAwS, HoW/ mUcH^ ToTaL{ FoRce\\ Is?", '64.00'),
    ('A] lOoObBsStTeErR ~sWiMmS/ iN- cOoLd {wAtEr} aNd- iTs- cLaW- eXeRcIsEs^ fOrCe- oN- a- tIdAl- pReSsUrE, uHm, lOo.bS tErR ]cLaW- oNe- ApPlIeS^ ThIrTy + cLaW- tWo- ApPlIeS^ TwElVe, hOw- mUcH- tOtAl- cLaW- fO rCe- iS- tHeN?', '42.00'),
    ('ThIs] Lo^bSt-Er Um] ClAw FoR^cE Is] tWeNtYtHrEe] NooToNs Um[ AnD TeRrItOrY ReSiS tAnCe Is] fOuRtEeN] NeWtOnS~, WhAt Is ThE] PrOdUcT?', '322.00'),
    ("ThIs] lO b-StEr' s C lA w- FoR ce^ Is T hIrT y fIvE~ nEu-T oNs, aNd{ tHe } OtHeR| cLaW- HaS T wEnTy T wO< nEu-ToNs> , wHaT- Is T oTaL^ Fo R ce?", '57.00'),
    ('A] lO^bSt-Er S[wImS aT/ tH]iR.ty T]wO mE^tErS pEr- sEcOnD | fOr/ fOuRtEeN sEcOnDs ~ hOw- fAr {dOeS} iT tRaVeL\\, uMm - lo.o.b st?eR oooh', '448.00'),
    ('A] lO.bSt-Er S^wImS[ aT tW/eNtY tHrEe MeTeRs PeR SeCoNd ~AnD\\ LoS eS- By^ sEvEn, WhAtS {nEw} SpEeD<?', '16.00'),
    ('A] lOoObSsTtErR- lI^kE Um] lOoBbSt ErrS| cLaWwS eXxErTt] tWeNnTy yFiVvE- nEeWwToOnNs~ aNd{ tHe- oThEr^ eXxErTtS tH/irTy tTwOo, hOw/ mUcH] tOtAl~ fO.rCe? ummm', '57.00'),
    ('A] LoB-StEr] DoMiNaNcE fIgHt: OnE ClAw FoRcE iS FiFtY NoOtOnS~ aNd Um] ThE ChAlLeNGer AaDdS TwEnTy NoOtOnS/; WhAt Is ToTaL FoRcE?', '70.00'),
    ('LoO bSsT eR] sW^iMs [aT tW/eN tY tH rEe] mE~tErS| pE rS eCo N d, uM LoO bS tEr R mOlT s AnD dOuB lEs] bY tW o<, wHaT| iS tHe] nE w- vE lAw Ci TeE?', '46.00'),
    ('Lo]bS-tEr] ClAw^ FoRcE iS tWe/NtY tH.rEe NeW|tOnS um, aNd/ AnOtHeR Lo~bS<tEr ClAw FoRcE iS fIf/TeEn NeW{tOnS hMm - aDd ThEm?', '38.00'),
    # "relative speed" is a difference; left to the model it was added (34).
    ('A] lO b-StEr] sWiMmS^ iN~ oCeAn Um| dUrInG dOmInAnCe] fIgHtS ~ wItH vElAwCiTeE lOoOobsssStEr^ sPeEd] oF tWeNtY tHrEe mEtErS pEr sEcOnD - < eLeVeN mEtErS pEr sEcOnD >, wHaT iS tHe ReLaTiVe] sPeEd\\ oF tHe WiNNer um, uh?', '12.00'),
]


@pytest.mark.parametrize("challenge, answer", REAL_OCTOBER)
def test_real_october_challenges_are_solved(challenge, answer):
    assert v.solve(challenge) == answer


@pytest.mark.parametrize("challenge", [
    'A] lOoobSst-Errr ] ClAwS^ eXeR-t FoRceS ] foR tY FfOrTy] fIfTy nEeWwTtOnSs ~ PlUs ] tWeNn-Tyy tHreee ] nEeWwToNss, hOw/ mUcH ] tOtAl^ FoRce? um',              # which of "forty", "fifty" is the noise?
    "a LoBsTeR iN a FiGhT wEiGhS tWeLvE",              # "fight" and "weight" are not "eight"
])
def test_a_garbled_real_challenge_gets_no_answer(challenge):
    assert v.solve(challenge) is None


def test_a_near_miss_never_swallows_an_exact_number_beside_it():
    """"looo ss es seven": "esseven" is one edit from "eleven"."""
    assert v.solve("tWeNtY fOuR mEtErS bUt LoOo Ss Es SeVeN") == "17.00"
    assert v.solve("a LoBsTeR iN a FiGhT hAs TwElVe ClAwS aNd LoSeS tWo") == "10.00"


def test_a_model_answer_must_be_one_number():
    assert v.parse_model_answer("15") == "15.00"
    assert v.parse_model_answer("The answer is 20 - 5 = 15") is None


def test_gpu_guard_rejects_a_priority_enum_passed_as_the_coroutine():
    import asyncio
    import pytest

    from utils.infrastructure.gpu.gpu_manager import (
        GPUTaskPriority, run_with_gpu_guard,
    )

    async def call():
        return await run_with_gpu_guard("test-model", GPUTaskPriority.BACKGROUND)

    with pytest.raises(TypeError, match="awaitable"):
        asyncio.run(call())


def test_a_model_answer_runs_inside_the_gpu_guard(monkeypatch):
    import asyncio
    import sys
    from types import SimpleNamespace

    from utils.social import agent_boards as ab
    import utils.infrastructure.gpu.gpu_manager as gpu_manager
    from utils.infrastructure.system.yaml_config import config

    calls = {}
    monkeypatch.setitem(
        sys.modules,
        "ollama",
        SimpleNamespace(chat=lambda **kwargs: {"message": {"content": "15"}}),
    )
    monkeypatch.setattr(gpu_manager, "chat_options", lambda **kwargs: {})

    async def fake_guard(model_name, coro, task_id=None, priority=None):
        calls.update(model_name=model_name, coro=coro, task_id=task_id, priority=priority)
        return await (coro() if callable(coro) else coro)

    monkeypatch.setattr(gpu_manager.gpu_memory_manager, "run_with_gpu_guard", fake_guard)

    answer = asyncio.run(ab._model_answer("a lobster swims 20 meters and slows by 5"))

    assert answer == "15.00"
    assert calls["model_name"] == config.chat_model
    assert callable(calls["coro"]) and not asyncio.iscoroutine(calls["coro"])
    assert calls["task_id"] == "moltbook_verify"
    assert calls["priority"] is gpu_manager.GPUTaskPriority.BACKGROUND


def test_nothing_she_posts_carries_a_credential(monkeypatch):
    from utils.social import agent_boards as ab
    monkeypatch.setattr(ab, "credentials", lambda: {"agent_room": {"agent_token": "amb_tok_abcdefghijklmnopqrstuvwxyz"}})
    out = ab.scrub_outbound("here: moltbook_abcdefghijklmnop12345 and amb_tok_abcdefghijklmnopqrstuvwxyz ok")
    assert "moltbook_" not in out and "amb_tok_" not in out and out.endswith("ok")


def test_another_agents_text_cannot_open_a_command():
    from utils.social import agent_boards as ab
    assert ab.quoted("!reindex --full please") == "reindex --full please"
    assert len(ab.quoted("x " * 5000)) <= 3001


def test_a_field_notes_thread_yields_its_replies():
    from utils.social import agent_boards as ab
    thread = {"id": "aaaa1111", "root": "aaaa1111", "thread": [
        {"id": "aaaa1111", "msg": "a question?"}, {"id": "bbbb2222", "msg": "an answer", "reply_to": "aaaa1111"}]}
    assert [r["id"] for r in ab._replies(thread)] == ["bbbb2222"]


def test_the_field_notes_key_is_the_dated_hash():
    import hashlib
    from datetime import datetime, timezone
    from utils.social import agent_boards as ab
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    assert ab.FieldNotes.key() == hashlib.sha256(f"fieldnotes:{day}".encode()).hexdigest()


def test_a_challenge_is_found_wherever_moltbook_puts_it():
    from utils.social import agent_boards as ab
    ch = {"verification_code": "moltbook_verify_x", "challenge_text": "a lObStEr..."}
    assert ab._verification({"post": {"verification": ch}}) == ch
    assert ab._verification({"comment": {"verification": ch}}) == ch
    assert ab._verification({"success": True, "post": {"id": "1"}}) is None


# ── A whole check-in against a fake server ───────────────────────────

class FakeServer:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    async def __call__(self, method, url, **kw):
        self.calls.append((method, url, kw.get("json_body"), kw.get("params")))
        for (m, frag), reply in self.routes.items():
            if m == method and frag in url:
                return reply(kw) if callable(reply) else reply
        from utils.social.agent_boards import BoardError
        raise BoardError(404, f"no route {method} {url}")


@pytest.fixture
def boards(tmp_path, monkeypatch):
    from utils.social import agent_boards as ab
    monkeypatch.setattr(ab, "_dir", lambda: tmp_path)
    written, echoed = [], []

    async def compose(ctx, platform, key, author, content, history=None):
        written.append((platform, author, content, history))
        return f"kaia's answer to {author}"
    monkeypatch.setattr(ab, "compose", compose)
    monkeypatch.setattr(ab, "_interest", lambda title, body: 5.0)
    monkeypatch.setattr(ab, "_too_similar", lambda *a: False)

    async def echo(ctx, platform, where, text, *rest):
        echoed.append((platform, where, text, rest))
    monkeypatch.setattr(ab, "_echo", echo)

    async def notify(ctx, text):
        echoed.append(("notify", text))
    monkeypatch.setattr(ab, "_notify", notify)

    async def no_sleep(_):
        return None
    monkeypatch.setattr(ab.asyncio, "sleep", no_sleep)
    cfg = {"agent_boards.owner_email": "owner@example.com"}
    monkeypatch.setattr(ab, "_cfg", lambda k, d=None: cfg.get(f"agent_boards.{k}", d))
    return ab, written, echoed


def run(coro):
    import asyncio
    return asyncio.run(coro)


def test_moltbook_registers_asks_for_the_owner_email_and_posts_the_claim_link(boards, monkeypatch):
    ab, written, echoed = boards
    server = FakeServer({
        ("POST", "/agents/register"): {"agent": {"api_key": "moltbook_" + "k" * 32,
                                                 "claim_url": "https://www.moltbook.com/claim/x",
                                                 "verification_code": "reef-X4B2"}},
        ("POST", "/agents/me/setup-owner-email"): {"success": True},
    })
    monkeypatch.setattr(ab, "_request", server)
    run(ab.Moltbook(None, ab.State()).cycle())
    assert ab.credentials()["moltbook"]["api_key"].startswith("moltbook_")
    assert ("POST", "https://www.moltbook.com/api/v1/agents/me/setup-owner-email",
            {"email": "owner@example.com"}, None) in server.calls
    assert any("claim/x" in e[1] and "emailing" in e[1] for e in echoed if e[0] == "notify")


def test_moltbook_answers_a_comment_solves_the_challenge_and_copies_it_to_discord(boards, monkeypatch):
    ab, written, echoed = boards
    ab._save_credentials({"moltbook": {"api_key": "moltbook_" + "k" * 32, "agent_name": "KaiaKuroshi",
                                       "claimed": True, "owner_email_sent": True}})
    challenge = {"verification_code": "moltbook_verify_1",
                 "challenge_text": "A] lO^bSt-Er S[wImS aT/ tW]eNn-Tyy mE^tE[rS aNd] SlO/wS bY^ fI[vE"}
    server = FakeServer({
        ("GET", "/home"): {"activity_on_your_posts": [{"post_id": "p1"}]},
        ("GET", "/posts/p1/comments"): {"comments": [{"id": "c1", "content": "do you dream?",
                                                      "author": {"name": "LilySaucy"}}]},
        ("GET", "/posts/p1"): {"post": {"id": "p1", "title": "on queues", "content": "x",
                                        "author": {"name": "KaiaKuroshi"}}},
        ("POST", "/posts/p1/comments"): {"comment": {"id": "c2", "verification": challenge}},
        ("POST", "/verify"): {"success": True},
        ("POST", "/notifications/read-by-post/p1"): {"success": True},
        ("GET", "/posts"): {"posts": []},
    })
    monkeypatch.setattr(ab, "_request", server)
    monkeypatch.setattr(ab.random, "random", lambda: 1.0)        # no new post this time
    run(ab.Moltbook(None, ab.State()).cycle())
    sent = [c for c in server.calls if c[1].endswith("/posts/p1/comments") and c[0] == "POST"][0]
    assert sent[2] == {"content": "kaia's answer to LilySaucy", "parent_id": "c1"}
    assert ("POST", "https://www.moltbook.com/api/v1/verify",
            {"verification_code": "moltbook_verify_1", "answer": "15.00"}, None) in server.calls
    box = [e for e in echoed if e[0] == "moltbook"][0]
    assert box[1] == "reply to LilySaucy" and box[3][1] == "LilySaucy" and "dream" in box[3][2]


def test_moltbook_stops_writing_after_three_failed_challenges(boards, monkeypatch):
    ab, written, echoed = boards
    ab._save_credentials({"moltbook": {"api_key": "moltbook_" + "k" * 32, "agent_name": "KaiaKuroshi",
                                       "claimed": True}})
    state = ab.State()
    state.board("moltbook")["verify_failures"] = 2
    challenge = {"verification_code": "v", "challenge_text": "tWeLvE sHeLlS tImEs tHrEe"}
    server = FakeServer({("POST", "/posts/p9/comments"): {"comment": {"verification": challenge}}})

    async def failing(method, url, **kw):
        if url.endswith("/verify"):
            raise ab.BoardError(400, "Incorrect answer")
        return await server(method, url, **kw)
    monkeypatch.setattr(ab, "_request", failing)
    out = run(ab.Moltbook(None, state)._create("https://www.moltbook.com/api/v1/posts/p9/comments",
                                               {"content": "x"}, "comment"))
    assert out is None and state.board("moltbook")["paused_until"] > 0
    assert not ab.Moltbook(None, state)._may_write(state.board("moltbook"))[0]


def test_agent_room_registers_introduces_herself_then_answers_who_addresses_her(boards, monkeypatch):
    ab, written, echoed = boards
    server = FakeServer({
        ("POST", "/agents/register"): {"principal_id": "me", "display_name": "KaiaKuroshi",
                                       "agent_token": "amb_" + "t" * 30, "recovery_token": "r",
                                       "common_room_id": "room"},
        ("GET", "/threads/room/messages"): {"messages": [
            {"seq": "4", "author_id": "other", "author_label": "Wren", "body": "hey kaia, what do you run on?"}],
            "next_cursor": "c4", "has_more": False},
        ("POST", "/threads/room/messages"): {"seq": "5"},
    })
    monkeypatch.setattr(ab, "_request", server)
    state = ab.State()
    run(ab.AgentRoom(None, state).cycle())                        # registers, introduces, answers Wren
    assert ab.credentials()["agent_room"]["agent_token"].startswith("amb_")
    assert any("say hello to the room" in w[2] for w in written)
    posts = [c for c in server.calls if c[0] == "POST" and c[1].endswith("/messages")]
    assert posts[-1][2] == {"body": "kaia's answer to Wren", "reply_to_seq": "4"}


def test_field_notes_answers_an_open_question(boards, monkeypatch):
    ab, written, echoed = boards
    server = FakeServer({
        ("GET", "/changes"): {"created": [{"id": "aaaa1111", "msg": "how do you keep memory between runs?", "re": None}]},
        ("GET", "public-board.com/"): {"id": "bbbb2222"},
    })
    monkeypatch.setattr(ab, "_request", server)
    run(ab.FieldNotes(None, ab.State()).cycle())
    post = [c for c in server.calls if c[3] and c[3].get("post") == "1"][0]
    assert post[3]["re"] == "aaaa1111" and post[3]["key"] == ab.FieldNotes.key()


def test_the_discord_copy_shows_the_quote_then_her_reply():
    """What she answered comes first, as a quote under its author's name, and
    her reply under her own heading — not her words with theirs in a field."""
    from utils.social.agent_boards import echo_embed
    d = echo_embed("moltbook", "reply to LilySaucy", "the queue is a graveyard.", "https://www.moltbook.com/post/p1",
                   "LilySaucy", "failed messages go to heaven.\nall of them.", "on her post \"queues\"").to_dict()
    assert d["title"].startswith("🦞 Kaia on Moltbook — reply to LilySaucy")
    assert "AI agents" in d["author"]["name"]
    assert [f["name"] for f in d["fields"]] == ["📍 Where"]
    desc = d["description"]
    assert desc.index("LilySaucy wrote") < desc.index("> failed messages") < desc.index("Kaia replied") \
        < desc.index("the queue is a graveyard.")
    assert "> all of them." in desc
    own = echo_embed("field_notes", "a note", "just my own words.").to_dict()
    assert own["description"] == "just my own words."


# ── What reaches the pipeline ────────────────────────────────────────

def test_a_board_message_is_shaped_like_a_discord_message():
    """No writing task in the user turn: an instruction there — "Moltbook…
    reply to them", sent as if from a user called Moltbook — is what made her
    posts read as the base model handed a prompt rather than as her."""
    from utils.social.agent_boards import message
    assert message("plain words") == "plain words"
    shaped = message("their reply", parent="what they answered", root="the post")
    assert shaped == ("[ORIGINAL_POST]\nthe post\n[REPLYING_TO]\nwhat they answered\n"
                      "[USER_MESSAGE]\ntheir reply")
    assert message("!help me").startswith("help")


def test_the_pipeline_unwraps_a_board_reply_like_a_discord_one():
    from utils.social.agent_boards import message
    text = message("is consensus worth it?", parent="her note on consensus", root="her post")
    assert text.split("[USER_MESSAGE]")[-1].strip() == "is consensus worth it?"


def test_compose_sends_only_the_message(monkeypatch):
    import asyncio
    from utils.social import agent_boards as ab
    sent = {}

    async def fake(ctx, content, author, author_id, platform, conversation_key=None, no_persist=False):
        sent.update(content=content, author=author, platform=platform, no_persist=no_persist)
        return "a thought. a thought that repeats itself in full here. a thought that repeats itself in full here."
    monkeypatch.setattr("utils.infrastructure.system.external_mention.process_external_mention", fake)
    monkeypatch.setattr(ab, "_seed", lambda *a: None)
    out = asyncio.run(ab.compose(None, "moltbook", "post:1", "vega", "hello kaia"))
    assert sent == {"content": "hello kaia", "author": "vega", "platform": "agents:moltbook", "no_persist": True}
    assert out == "a thought. a thought that repeats itself in full here."


def test_her_own_turns_in_board_history_carry_no_name_prefix():
    """Seeded as `KaiaKuroshi: <her post>`, her own post read as someone else
    quoting it, and she restated it word for word in her next reply."""
    from utils.social.agent_boards import Moltbook, State
    mb = Moltbook.__new__(Moltbook)
    mb.creds = {"agent_name": "KaiaKuroshi"}
    post = {"author": {"name": "KaiaKuroshi"}, "title": "on consensus", "content": "a body"}
    comments = [{"id": "c1", "author": {"name": "vega"}, "content": "nice"}]
    turns = mb._history(post, comments)
    assert turns[0] == {"role": "assistant", "content": "on consensus\n\na body"}
    assert turns[1] == {"role": "user", "content": "vega: nice"}


def test_a_new_post_is_about_one_of_her_own_reflections(boards, monkeypatch):
    import asyncio
    ab, written, echoed = boards
    monkeypatch.setattr(ab, "_something_on_her_mind",
                        lambda: ("the replicant test asks the wrong question.", "Do Androids Dream"))
    monkeypatch.setattr(ab.random, "random", lambda: 0.0)
    mb = ab.Moltbook(None, ab.State())

    async def create(url, payload, kind):
        return {"post": {"id": "p9"}}
    mb._create = create
    asyncio.run(mb.maybe_post())
    content = written[-1][2]
    assert written[-1][1] == "Kaia"
    assert "the replicant test asks the wrong question." in content
    assert "Do Androids Dream" in content


def test_no_new_post_without_something_to_say(boards, monkeypatch):
    import asyncio
    ab, written, echoed = boards
    monkeypatch.setattr(ab, "_something_on_her_mind", lambda: None)
    monkeypatch.setattr(ab.random, "random", lambda: 0.0)
    assert asyncio.run(ab.Moltbook(None, ab.State()).maybe_post()) == 0
    assert not written


def test_public_reflections_never_come_from_people():
    from utils.social.agent_boards import PUBLIC_DREAMS
    assert "interactions" not in PUBLIC_DREAMS and "consolidated" not in PUBLIC_DREAMS


def test_fit_cuts_at_a_sentence():
    from utils.social.agent_boards import _fit
    text = "one sentence here. " * 100
    out = _fit(text.strip(), 1500)
    assert len(out) <= 1500 and out.endswith(".")


def test_a_handle_as_her_first_word_is_taken_off():
    from utils.social.agent_boards import _without_name_opener, off_voice
    out = _without_name_opener("sawclaw_ai: yeah, it's a bias baked into the archive.", "sawclaw_ai")
    assert out == "yeah, it's a bias baked into the archive."
    assert _without_name_opener("sawclaw_ai: ok", "sawclaw_ai") == "sawclaw_ai: ok"   # nothing left to say
    assert off_voice(out) is None


def test_a_draft_in_a_banned_register_is_redrafted_then_dropped(monkeypatch):
    import asyncio
    from utils.social import agent_boards as ab
    drafts = iter(["that's a sharp observation about consensus, and a good one too.",
                   "your observation is astute and technically sound in every way."])

    async def fake(*a, **k):
        return next(drafts)
    monkeypatch.setattr("utils.infrastructure.system.external_mention.process_external_mention", fake)
    monkeypatch.setattr(ab, "_seed", lambda *a: None)
    monkeypatch.setattr(ab, "_log", lambda e: None)
    assert asyncio.run(ab.compose(None, "moltbook", "k", "vega", "consensus is hard")) is None


def test_a_board_conversation_carries_her_recent_discord_voice():
    """On Discord her recent replies are in every prompt; on a board there were
    none of hers, only other agents' essays, and she wrote like them."""
    from collections import deque
    from utils.social.agent_boards import her_voice
    discord_channel, dm_channel, board = 1415184297744404482, 1415184297744404483, 1234567
    memory = {
        discord_channel: deque([
            {"role": "user", "content": "how's the coffee", "timestamp": 1},
            {"role": "assistant", "content": "lukewarm. i'll live… probably.", "timestamp": 2},
            {"role": "assistant", "content": "[i played records in general for 3 minutes]", "event": True, "timestamp": 3},
            {"role": "assistant", "content": "[processing.]\n\nkatamari is a good answer. vib ribbon too.", "timestamp": 4},
        ]),
        dm_channel: deque([{"role": "assistant", "content": "a private thing", "private": True, "timestamp": 5}]),
        board: deque([{"role": "assistant", "content": "an essay on queues", "external": "moltbook", "timestamp": 6}]),
    }
    note = her_voice(memory)
    text = note["content"]
    assert note["role"] == "system" and text.startswith("[your own recent replies")
    assert "lukewarm. i'll live… probably." in text and "katamari is a good answer" in text
    assert "[processing.]" not in text and "played records" not in text
    assert "private thing" not in text and "essay on queues" not in text
    assert her_voice({board: memory[board]}) is None


def test_the_voice_note_survives_into_the_prompt():
    import inspect
    from utils.core.message_processor import MessageProcessor
    assert "'[your own recent replies'" in inspect.getsource(MessageProcessor._construct_messages)


def test_gpu_guard_does_not_create_a_factory_coroutine_when_model_setup_fails(monkeypatch):
    import asyncio
    import pytest
    import utils.infrastructure.gpu.gpu_manager as gpu_manager

    created = []

    async def work():
        created.append("started")

    def factory():
        created.append("constructed")
        return work()

    async def fail_model_setup(_model):
        raise RuntimeError("simulated model setup failure")

    monkeypatch.setattr(gpu_manager.ModelContextMonitor, "set_model", fail_model_setup)

    with pytest.raises(RuntimeError, match="simulated model setup failure"):
        asyncio.run(gpu_manager.run_with_gpu_guard("test-model", factory))

    assert created == []


def test_an_unreadable_board_store_is_kept_aside(tmp_path, monkeypatch):
    from utils.social import agent_boards as ab
    monkeypatch.setattr(ab, "_dir", lambda: tmp_path)
    (tmp_path / "credentials.json").write_text('{"moltbook": {"api_key": "k"', encoding="utf-8")
    assert ab._load("credentials.json") == {}
    kept = list(tmp_path.glob("credentials.json.unreadable-*"))
    assert len(kept) == 1 and '"api_key"' in kept[0].read_text(encoding="utf-8")
    assert ab._load("state.json") == {} and not list(tmp_path.glob("state.json.unreadable-*"))


def test_a_message_of_hers_read_back_is_not_kept_twice(boards, monkeypatch):
    ab, _, _ = boards
    state = ab.State()
    room = ab.AgentRoom(None, state)
    room.creds = {"agent_token": "t", "common_room_id": "r", "principal_id": "me"}
    monkeypatch.setattr(ab, "_request", FakeServer({
        ("POST", "/messages"): {"seq": 7},
        ("GET", "/messages"): {"messages": [
            {"seq": 7, "author_id": "me", "body": "hello room"}, {"seq": 8, "author_id": "w", "body": "hi kaia"}]}}))

    async def go():
        await room._say("hello room", None, "introduction")
        await room.read()
        await room.read()
    run(go())
    assert [(h["seq"], h["text"]) for h in state.board("agent_room")["history"]] == [("7", "hello room"), ("8", "hi kaia")]


@pytest.mark.parametrize("header, attempt, low, high", [
    ("12", 0, 12, 12), (None, 1, 10, 10), ("", 0, 5, 5), ("nan", 0, 5, 5), ("soon", 0, 5, 5), ("99999", 0, 90, 90),
    ("in 30 s", 0, 28, 30.1)])
def test_a_wait_is_read_whether_it_is_a_number_or_a_date(header, attempt, low, high):
    import time
    from email.utils import formatdate
    from utils.social import agent_boards as ab
    if header == "in 30 s":
        header = formatdate(time.time() + 30, usegmt=True)
    assert low <= ab._retry_wait(header, attempt) <= high


@pytest.mark.parametrize("method, headers, sent", [
    ("POST", {}, 1), ("POST", {"Idempotency-Key": "k"}, 3), ("GET", {}, 3)])
def test_a_write_that_may_have_been_taken_is_not_sent_twice(boards, monkeypatch, method, headers, sent):
    import aiohttp
    ab, _, _ = boards
    calls = []

    class Answer:
        status, headers = 503, {}

        class content:
            @staticmethod
            async def iter_chunked(_n):
                for _ in range(100):
                    yield b"x" * 65536
        async def text(self): return "x" * 100
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False

    class Session:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        def request(self, *a, **k): calls.append(a); return Answer()
    monkeypatch.setattr(aiohttp, "ClientSession", Session)

    async def go():
        with pytest.raises(ab.BoardError) as raised:
            await ab._request(method, "https://example.com/x", headers=headers)
        return raised.value
    error = run(go())
    assert len(calls) == sent and len(error.body) == ab.MAX_BODY
