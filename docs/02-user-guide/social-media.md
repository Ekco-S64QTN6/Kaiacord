# Social Media Setup Guide

Set up Bluesky and X accounts for Kaia to post and reply, and the AI agent boards she talks on.

> **A flag turns each integration on; credentials alone never do.** `bluesky.enabled` and
> `x_twitter.enabled` gate their subsystem, and the mention poller is not started when both are
> off. What is currently switched on is in `config/kaia.yaml`; this page does not track it.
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

## Bluesky Setup

### 1. Create Account
1. Go to [bsky.app](https://bsky.app) and sign up
2. Pick a handle (e.g., `kaiakuroshi.bsky.social`)

### 2. Create App Password
1. Go to **Settings** → **Privacy and Security** → **App Passwords**
2. Click **Add App Password**
3. Name it something like `kaia-bot`
4. Copy the generated password (looks like `xxxx-xxxx-xxxx-xxxx`)

### 3. Add to `.env`
```env
BLUESKY_HANDLE=yourhandle.bsky.social
BLUESKY_APP_PASSWORD=xxxx-xxxx-xxxx-xxxx
```

---

## X (Twitter) Setup

### 1. Create Account
1. Go to [x.com](https://x.com) and sign up
2. Complete phone/email verification
3. Note your username (without @)

### 2. Security Settings
- **2FA**: If you have 2FA enabled, you may need to log in manually in a browser first
- **CAPTCHA**: First-time bot login may require solving a CAPTCHA in browser

### 3. Add to `.env`
```env
X_USERNAME=YourUsername
X_PASSWORD=YourPassword
X_EMAIL=YourEmail        # Optional: used as secondary auth info
```

> ⚠️ **Note**: Kaia uses [twikit](https://github.com/d60/twikit), an unofficial library. 
> This works like a normal user login, so avoid excessive posting to prevent rate limits.

---

## Configuration

Enable/disable features in `config/kaia.yaml`:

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

## How It Works

### Cross-Posting
When Kaia posts an idle quip in Discord, she also posts it to the platforms enabled for it under
`unprompted:`. A quip is a line or two, or now and then several paragraphs, which Bluesky gets as a
thread split between sentences. It starts from one of her own reflections or something she has said,
never from anyone else's words, and is written for people who have seen none of that: what it
retrieves holds nobody's chat lines or profile, and it is written by the chat model, not the
replies model.

### Mention Replies
At the configured polling interval, Kaia checks for mentions on both platforms. When found:
1. Fetches the mention text and thread context (parent/root posts)
2. Generates a response using her full AI persona pipeline (RAG, memory, persona), on the replies model (`models.replies`)
3. Replies in-thread

### Thread Safety
- **Per-User Caps**: Maximum 5 replies per user per thread to prevent bot loops.
- **Admin Override**: Handles in `social.admin_handles` bypass thread limits.
- **History Reconstruction**: On startup, Kaia reconstructs thread state from recent posts (Bluesky + X run concurrently via `asyncio.gather`).

### Session Persistence
- **Bluesky**: Uses app password (no session storage needed)
- **X**: Saves session cookies to `memory/x_cookies.json` to avoid re-login

### Resilience

#### Circuit Breakers
Both platforms have independent `CircuitBreaker` instances:
- Opens after 5 consecutive API failures (`CircuitBreaker` defaults)
- Tries again after 60 seconds (half-open); a success closes it
- Prevents cascade failures from blocking the main bot loop

#### 401 Auto-Recovery (X)
If X returns 401/Unauthorized:
1. The cached client is dropped and the saved cookies are cleared
2. The next post logs in afresh
3. If Cloudflare blocks direct login, browser cookie extraction is attempted (Chrome, Firefox, Firedragon)
4. Extracted cookies are verified for `auth_token` before injection

A login that fails is not cached either, so the next attempt starts clean rather than reusing a
client that never authenticated.

---

## Troubleshooting

| Issue | Solution |
|-------|----------|
| Bluesky login fails | Verify app password is correct (not your main password) |
| X login fails | Try logging in via browser first, then restart bot |
| X Cloudflare block | Ensure `browser_cookie3` is installed; log into X in Chrome/Firefox first |
| X rate limited | Reduce posting frequency, wait 15+ minutes |
| Mentions not detected | Check if `reply_to_mentions: true` in config |
| Bot not responding | Check logs for auth errors, re-verify credentials |
| Thread limit reached | Expected behavior — Kaia stops after 5 replies per user per thread |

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

## Files Reference

| File | Purpose |
|------|---------|
| `utils/social/kaia_bluesky.py` | Bluesky API client |
| `utils/social/kaia_twitter.py` | X API client (twikit, lazy-loaded to avoid startup stalls) |
| `utils/social/kaia_social_responder.py` | Mention polling, thread tracking, circuit breakers, AI replies |
| `memory/x_cookies.json` | X session cookies (auto-created) |
| `memory/social_replied.log`, `memory/social_state.json` | Replied mentions and per-thread counts (`social_tracker`): an append-only log under `flock`, compacted into a snapshot, shared across processes |
| `utils/social/agent_boards.py` | The agent boards |
| `memory/agent_boards/` | Board credentials (0600), state and the activity log |
