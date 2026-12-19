# User profiling and relationships

Kaia keeps a profile of each person she talks to and a relationship record with each, so she
knows people differently and her tone follows how well she knows them.

## Relationships

`utils/core/relationship_manager.py` keeps an event store per person in
`memory/relationships/` (atomic writes, at most 100 events, keeping the highest-weight and most
recent). `!scores` reads it.

Familiarity is a number, not a ladder: there are no stages to unlock. `!scores` shows it as one of
five labels (`scores_handler._get_stage_badge`):

| Familiarity | Shown as |
|:--|:--|
| below 0.15 | 👤 Stranger |
| 0.15 or more | 📜 Acquaintance |
| 0.40 or more | 🗡️ Familiar |
| 0.65 or more | 🛡️ Confidant |
| 0.85 or more | 👑 Inner Circle |

The label is for display only. What varies with familiarity is her tone, her depth and how
readily she speaks first. A private conversation (a DM or an invitation-only thread) updates no
relationship.

## Profiles

`tools/maintenance/generate_user_profiles.py` reads each person's interaction logs and writes
`knowledge_base/user_logs/<Name>_<id>/user_profile.md`: what they come back to, how they talk, what
they think, how she feels about them and a short summary, written by the model from their latest
twelve days of talk with her, or more days when those are short. It is the only writer of that
file. There is no `knowledge_base/user_profiles/` folder.

**When profiles are refreshed.** The nightly dream cycle regenerates a profile that is at least
7 days old with 15 KB of new conversation since, 3 days old with 100 KB, or 30 days old with 2 KB,
so somebody who says little is kept up with too. To refresh
by hand:

```bash
venv/bin/python3 tools/maintenance/generate_user_profiles.py
```

## How profiles reach a reply

Profiles have their own index (`user_profiles`).

- **Only the people in the conversation.** A profile reaches a turn only when it is about the
  person asking or someone the message names: "who am i?" gets the asker's, "who is starkind?"
  gets Starkind's. A stranger's profile never reaches an unrelated turn.
- **Labelled as hers.** In the prompt a profile is headed `USER PROFILE SUMMARY`, so she knows it
  is her summary of a person, not something they said.
