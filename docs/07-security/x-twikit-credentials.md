# X credentials

How the X session credentials are stored and rotated. To report a vulnerability, see the
[security policy](../../SECURITY.md).

## Why it matters

Kaiacord reaches X through [twikit](https://github.com/d60/twikit), which authenticates with a
browser session's cookies rather than OAuth.

> [!CAUTION]
> The cookie file (`memory/x_cookies.json`) holds **live session tokens**. Anyone who has it has
> full access to the X account until the session expires or is revoked.

## What is kept out of git

| File or pattern | Ignored by | Holds |
|:--|:--|:--|
| `.env` | `.gitignore` | Tokens and keys (Discord, Bluesky, Twitch client ID) |
| `memory/` | `.gitignore` | All live state, including `memory/x_cookies.json` and the Twitch token |
| `cookies.json`, `x_cookies.json`, `twikit_cookies.json` | `.gitignore` | Cookie files anywhere in the tree |
| `*.cookies` | `.gitignore` | Any other cookie export |

## Writing a session

`tools/social/export_x_cookies.py` writes `memory/x_cookies.json` from a logged-in browser session.
With no arguments it tries Chrome, Firefox, Edge and Chromium; `--cookie-file <cookies.sqlite>`
reads one Firefox-family profile (Firedragon, LibreWolf); `--manual <auth_token> <ct0>` writes the
two cookies that matter, copied from the browser's developer tools. The script holds no credentials
and is safe to commit; its output is not. Restart the bot after writing a new session.

The bot drops a session only on evidence that it is dead (a challenge or an authentication error,
never a bare 403), and a locked account keeps its cookies and is never logged in again
automatically.

## If the cookies are compromised

1. Log into X in a browser.
2. Settings → Security → Sessions → sign out all other sessions.
3. Delete the leaked cookie file.
4. Write a fresh session with `tools/social/export_x_cookies.py`.

## Practice

- Never commit a cookie file, and never paste one into an issue or a log.
- Rotate the session from time to time by exporting it again.
- Keep `x_twitter.enabled` off when the integration is not in use; the flag, not the presence of
  credentials, decides whether it runs.
