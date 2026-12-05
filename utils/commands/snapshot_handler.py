"""
Conversation Memory Snapshots
=============================

!snapshot — Capture the current conversation as a structured RAG node
           tagged with participants, date, topic, and channel.
"""

import asyncio
import os
from datetime import datetime
from utils.infrastructure.logging.kaia_logger import log_error, log_success
from utils.commands.embed_style import clean, notice


async def handle_snapshot_command(ctx, msg, send_kaia_response):
    """Handle the !snapshot command — distill current conversation into a persistent RAG node."""
    from utils.infrastructure.system.yaml_config import config

    is_owner = config.is_owner(msg.author.name, msg.author.display_name, str(msg.author.id))
    if not is_owner:
        await msg.channel.send(embed=notice("you aren't my architect. restricted.", error=True))
        return

    # A snapshot is filed in knowledge_base/, which retrieval serves to everyone;
    # a DM or an invitation-only thread is not for that.
    from utils.core.message_processor import _in_private_thread
    import discord
    if msg.guild is None or isinstance(msg.channel, (discord.DMChannel, discord.GroupChannel)) \
            or _in_private_thread(msg):
        await msg.channel.send(embed=notice("Snapshots are only taken in a public channel.", error=True))
        return

    if not config.get('features.snapshots_enabled', True):
        await msg.channel.send(embed=notice("Snapshots are switched off.", error=True))
        return

    message_count = config.get('snapshots.message_count', 50)

    try:
        # Fetch recent messages from the channel
        messages = []
        async for m in msg.channel.history(limit=message_count):
            if m.content and m.content.strip():
                messages.append(m)
        messages.reverse()  # Oldest first

        if len(messages) < 3:
            await msg.channel.send(embed=notice("Not enough conversation to snapshot.", error=True))
            return

        # Extract participants
        participants = sorted(set(m.author.display_name for m in messages))

        # Extract topic from first substantial message (skip bot commands)
        topic = "General Discussion"
        for m in messages[:10]:
            if m.author.bot:
                continue
            text = m.clean_content.strip()
            if not text.startswith("!") and len(text) > 20:
                # Use first ~80 chars as topic summary
                topic = text[:80].replace("\n", " ")
                if len(text) > 80:
                    topic += "..."
                break

        # Build the snapshot content
        channel_name = getattr(msg.channel, 'name', 'DM')
        timestamp = datetime.now()
        date_str = timestamp.strftime("%Y-%m-%d %H:%M")
        file_date = timestamp.strftime("%Y%m%d_%H%M%S")

        # Build structured Markdown
        # `participants` are Discord display names and `topic` is free text —
        # both user-controlled, and a comma in a display name turned
        # `participants: [a, b]` into the wrong list entirely.
        from utils.core.frontmatter import dump_frontmatter

        lines = [
            dump_frontmatter({
                "title": f"Conversation Snapshot — {date_str}",
                "date": date_str,
                "participants": list(participants),
                "channel": channel_name,
                "topic": topic,
                "document_type": "Snapshot",
            }).rstrip("\n"),
            "",
            f"# Conversation Snapshot — {date_str}",
            f"**Channel:** {channel_name}",
            f"**Participants:** {', '.join(participants)}",
            f"**Topic:** {topic}",
            "",
            "---",
            "",
        ]

        # Local times, to match the header; mentions as names, not <@id>.
        for m in messages:
            msg_time = m.created_at.astimezone().strftime("%H:%M")
            author = m.author.display_name
            content = m.clean_content.replace("\n", "\n> ")
            lines.append(f"**[{msg_time}] {author}:** {content}")
            lines.append("")

        snapshot_text = "\n".join(lines)

        # Save to knowledge_base/snapshots/
        kb_dir = config.get('paths.knowledge_base', './knowledge_base')
        snapshot_dir = os.path.join(kb_dir, "runtime", "snapshots")
        os.makedirs(snapshot_dir, exist_ok=True)

        filename = f"snapshot_{file_date}.md"
        filepath = os.path.join(snapshot_dir, filename)

        from utils.core.atomic_write import write_atomic
        await asyncio.to_thread(write_atomic, filepath, snapshot_text)

        log_success(f"Snapshot saved: {filename}")

        # Trigger reindex
        _trigger_reindex()

        await msg.channel.send(embed=notice(
            f"{len(messages)} messages saved.\n"
            f"**Participants:** {clean(', '.join(participants), 300)}\n"
            f"**Topic:** {clean(topic, 120)}", title="📸  Snapshot"))

    except Exception as e:
        log_error(f"Snapshot failed: {e}")
        await msg.channel.send(embed=notice("The snapshot failed; the log has the reason.", error=True))


def _trigger_reindex():
    """Touch the trigger file so RAG picks up new content."""
    from utils.core.rag_utils import request_reindex
    request_reindex()
