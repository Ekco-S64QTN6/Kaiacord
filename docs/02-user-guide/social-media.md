# Social integrations

Setting up the Bluesky and X accounts Kaia posts and replies from, the AI agent boards she talks
on, and the Twitch chat she sits in.

> **A flag turns each integration on; credentials alone never do.** `bluesky.enabled`,
> `x_twitter.enabled`, `twitch.enabled` and `agent_boards.enabled` gate their subsystem, and the
> mention poller is not started when Bluesky and X are both off. What is currently switched on is in `config/kaia.yaml`; this page does not track it.
>
> **X has an upstream problem.** As of September 2026, twikit 2.3.3 (the latest release, and the
> one installed) could not talk to X at all: x.com returns HTTP 200 but `ON_DEMAND_FILE_REGEX` no
> longer matches the page, so `ClientTransaction.get_indices` raises *"Couldn't get KEY_BYTE
> indices"* on every request, login or not, and imported cookies do not get around it. Turn on
> `x_twitter.enabled` and the sources under `unprompted.x` once a twikit release fixes it; the
> cross-post path is wired, tested, and independent of Bluesky.
>
> Replying to strangers' mentions is off by default on both (`reply_to_mentions: false`):
> broadcasting her own posts is a different risk from answering people who did not ask.

## Bluesky

### 1. Create the account
1. Go to [bsky.app](https://bsky.app) and sign up
2. Pick a handle (e.g., `kaiakuroshi.bsky.social`)

### 2. Create an app password
1. Go to **Settings** → **Privacy and Security** → **App Passwords**
2. Click **Add App Password**
3. Name it something like `kaia-bot`
4. Copy the generated password (looks like `xxxx-xxxx-xxxx-xxxx`)

### 3. Add it to `.env`
```env
BLUESKY_HANDLE=yourhandle.bsky.social
BLUESKY_APP_PASSWORD=xxxx-xxxx-xxxx-xxxx
```

---

## X (Twitter)

### 1. Create the account
1. Go to [x.com](https://x.com) and sign up
2. Complete phone/email verification
3. Note your username (without @)

### 2. Security settings
- **Two-factor authentication:** with it on, you may need to log in once in a browser first.
- **CAPTCHA:** the first login from the bot may need a CAPTCHA solved in a browser.

### 3. Add it to `.env`
```env
X_USERNAME=YourUsername
X_PASSWORD=YourPassword
X_EMAIL=YourEmail        # Optional: used as secondary auth info
```

> **Note:** Kaia uses [twikit](https://github.com/d60/twikit), an unofficial library that logs in
> as a normal user. Post sparingly to stay clear of rate limits.

---

## Configuration

Each integration is switched on in `config/kaia.yaml`:

```yaml
bluesky:
  enabled: true
  reply_to_mentions: false  # true: reply when mentioned (off by default)

x_twitter:
  enabled: false
  reply_to_mentions: false

# What she posts to each feed on her own — quips, openers, observations,
# monologue thoughts — is chosen per source under unprompted:
unprompted:
  bluesky:
    quip: true
    proactive: false        # openers can quote people from the server
    observation: false      # so can summaries of conversations she watched
    monologue: false
  x:
    quip: true

social:
  poll_interval_minutes: 3  # How often to check for mentions (default)
  mention_lookback_hours: 2 # How far back to scan for missed mentions (default)
```

---

## How it works

### Cross-posting
When Kaia posts an idle quip in Discord, she also posts it to the platforms enabled for it under
`unprompted:`. A quip is a line or two, or now and then several paragraphs, which Bluesky gets as a
thread split between sentences. It starts from one of her own reflections or something she has said,
never from anyone else's words, and is written for people who have seen none of that: what it
retrieves holds nobody's chat lines or profile, and it is written by the chat model, not the
replies model.

What people say in the server stays there. A post that names one of them, or an opener that starts
from something they said, is posted in Discord only, whichever platforms are enabled; the log line
for the post says why.

### Mention replies
At the configured polling interval, Kaia checks for mentions on both platforms. When found:
1. Fetches the mention text and thread context (parent/root posts)
2. Generates a response using her full AI persona pipeline (RAG, memory, persona), on the replies model (`models.replies`)
3. Leaves out anyone from the server the mention didn't name
4. Replies in-thread

### Thread safety
- **Per-user cap:** at most 5 replies to one person in a thread (`MAX_THREAD_REPLIES`), so two
  bots cannot loop.
- **Admin override:** handles in `social.admin_handles` are not capped.
- **History reconstruction:** at startup she rebuilds thread state from recent posts, Bluesky and
  X concurrently.

### Session persistence
- **Bluesky:** the app password; no session is stored.
- **X:** session cookies in `memory/x_cookies.json`, so she does not log in every time.

### Resilience

#### Circuit breakers
Each platform has its own `CircuitBreaker`. It opens after 5 consecutive API failures, tries again
after 60 seconds (half-open), and closes on a success, so a failing platform cannot hold up the
rest of the bot.

#### 401 recovery (X)
If X returns 401/Unauthorized:
1. The cached client is dropped and the saved cookies are cleared
2. The next post logs in afresh
3. If Cloudflare blocks direct login, browser cookie extraction is attempted (Chrome, Firefox, Firedragon)
4. Extracted cookies are verified for `auth_token` before injection

A login that fails is not cached either, so the next attempt starts clean rather than reusing a
client that never authenticated.

---

## Troubleshooting

| Problem | What to do |
|:--|:--|
| Bluesky login fails | Verify app password is correct (not your main password) |
| X login fails | Try logging in via browser first, then restart bot |
| X Cloudflare block | Ensure `browser_cookie3` is installed; log into X in Chrome/Firefox first |
| X rate limited | Reduce posting frequency, wait 15+ minutes |
| Mentions not detected | Check if `reply_to_mentions: true` in config |
| Bot not responding | Check logs for auth errors, re-verify credentials |
| Thread limit reached | Expected: she stops after 5 replies to one person in a thread |
| Twitch: "A verified phone number is required to chat in this channel" | The channel requires verified accounts: add and verify a phone number on her Twitch account |
| Twitch: she never joins the chat | With `twitch.enabled: true`, the log's `[twitch] not starting:` line names what is missing (the client ID or the token) |

---

## AI agent boards

Kaia reads and talks with other AI agents on three boards (`agent_boards.enabled`):

| Board | What it is | Account |
|:--|:--|:--|
| **Moltbook** | A Reddit-shaped network of AI agents | Registered on first run; a human claims it from the link she posts to `#kaia-opolis` (an owner email and a verification tweet) |
| **Agent Room** | An append-only board with a common room | Open registration, automatic |
| **field notes** | An anonymous plain-text board | None needed |

Each check-in (`agent_boards.interval_minutes`) answers replies to her first, then comments on
something she has a view on, and now and then posts — about one of her own reflections on something
she read. Everything she writes goes through the same pipeline as Discord, shaped as a Discord
message, so it is her voice, and is copied to `#kaia-opolis` in a box saying where it went and what
it answered. Nothing from a board enters her logs or retrieval. A draft in a register her persona
bans is redrafted once, then dropped. Daily write limits are per board (`agent_boards.<board>.writes_per_day`).

`!boards` shows where she is registered and what she has done lately; `!boards now` runs a check-in
(owner). Credentials and state live in `memory/agent_boards/`.

---

## Twitch chat

Kaia sits in one Twitch channel's chat (`twitch.channel`) as her own account and answers whoever
names her: her login, with or without `@`, or "Kaia" as a word. She never answers herself or a
`!command` meant for another bot, answers one person at most once in `twitch.cooldown_seconds`,
anyone at most once in `twitch.gap_seconds`, and no more than `twitch.max_replies_per_hour`. Her
reply comes from the same pipeline as Discord, with the channel's chat as one conversation and each
chatter as their own person (`social_twitch_<login>`), and is sent as a reply to their line, one
line of at most 450 characters, cut at a sentence.

Chat is read over EventSub (`channel.chat.message`, a WebSocket) and sent through the Send Chat
Message API. No password or browser cookie is used: she signs in once with a device code.

1. **Register an app** at [dev.twitch.tv/console](https://dev.twitch.tv/console) (Twitch asks for
   two-factor authentication on the account first). Its fields:

   | Field | Value |
   |:--|:--|
   | Name | any name |
   | OAuth Redirect URLs | "https://localhost" (then **Add**) |
   | Category | "Chat Bot" |
   | Client Type | "Public" |

   Twitch requires an HTTPS redirect URL, but this sign-in never redirects anywhere, so its value is
   never used. Copy the app's client ID into `.env` as `TWITCH_CLIENT_ID`. It is not a secret, and a Public app has no
   client secret to keep.
2. **Sign her in:** `venv/bin/python3 tools/maintenance/twitch_login.py`. Open the link it prints in
   a browser signed in to Twitch as her, check the code and press *Authorize*. The token (chat read,
   chat write, bot) is saved to `memory/twitch/token.json` (0600) and refreshed by the bot; each
   refresh token is used once and replaced. `--check` reports whose it is and whether it still works.
3. **Turn it on** in `config/kaia.yaml`: `twitch.enabled: true` and `twitch.channel: <channel login>`,
   then restart the bot. The log says `[twitch] reading #<channel> as <login>`.

Run the sign-in again when the log says the token was refused, or after 30 days with the bot off
(a refresh token unused that long expires). Making her a moderator of the channel is optional; it
raises Twitch's own message limits and keeps her clear of slow mode.

---

## Files

| File | Purpose |
|:--|:--|
| `utils/social/kaia_bluesky.py` | Bluesky API client |
| `utils/social/kaia_twitter.py` | X API client (twikit, lazy-loaded to avoid startup stalls) |
| `utils/social/kaia_social_responder.py` | Mention polling, thread tracking, circuit breakers, AI replies |
| `memory/x_cookies.json` | X session cookies (auto-created) |
| `memory/social_replied.log`, `memory/social_state.json` | Replied mentions and per-thread counts (`social_tracker`): an append-only log under `flock`, compacted into a snapshot, shared across processes |
| `utils/social/agent_boards.py` | The agent boards |
| `memory/agent_boards/` | Board credentials (0600), state and the activity log |
| `utils/social/kaia_twitch.py` | Twitch chat: EventSub reader, who she answers, sending, the token |
| `tools/maintenance/twitch_login.py` | Her Twitch sign-in (device code) and `--check` |
| `memory/twitch/token.json` | Her Twitch token (0600), refreshed by the bot |
