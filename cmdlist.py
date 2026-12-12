"""/cmd: the full list of Jay's commands, for the owner only.

* Only the owner gets an answer. Anyone else gets NO reply at all (Jay stays silent).
* The list is sent to the owner's private chat, even when /cmd is typed in a group, and the
  command message is deleted from the group when Jay is allowed to, so nobody sees it.

Keep COMMANDS in step with the commands in the code. (A check on the project compares
them, so a command that is missing here is easy to spot.)
"""
import html

COMMANDS = [
    ("👥 Everyone", [
        ("start", "Start chatting with Jay"),
        ("help", "What Jay can do"),
        ("about", "About Jay"),
        ("owner", "Meet my creator"),
        ("play", "Play a song (also /song). Or just say: Jay play song by artist"),
        ("lyrics", "Lyrics of a song: /lyrics song by artist, or reply \"lyrics\" to a song"),
        ("yt", "Get a YouTube video (also /video)"),
        ("pic", "Real pictures (also /pics /photo /photos /image /img /real)"),
        ("imagine", "Draw an AI picture (also /draw)"),
        ("tt", "Download a TikTok video (also /tiktok)"),
        ("verse", "Look up a Bible verse"),
        ("quiz", "Start a quiz in the group"),
        ("stopquiz", "Stop the quiz (also /endquiz)"),
        ("leaderboard", "Quiz scores (also /lb)"),
        ("time", "Time and date"),
        ("timezone", "Set your timezone"),
        ("link", "Get this group's link"),
        ("admins", "List the group admins (also /adminlist)"),
        ("hs", "Name history of a member"),
        ("hidehistory", "Hide your name history"),
        ("forgetme", "Make Jay forget your chats"),
        ("myid", "Show your Telegram ID"),
    ]),
    ("🛡 Group admins", [
        ("lock", "Lock or unlock the group (also /unlock)"),
        ("antilink", "Anti-link on or off"),
        ("tagall", "Mention everyone Jay has seen in the group"),
        ("ban", "Ban a member (or say: Jay ban @name)"),
        ("unban", "Unban a member"),
        ("kick", "Remove a member, they can rejoin"),
        ("mute", "Mute a member (like /mute @name 10m)"),
        ("unmute", "Unmute a member"),
        ("promote", "Make someone an admin"),
        ("demote", "Take admin rights away"),
        ("permitted", "See who may forward"),
    ]),
    ("👑 Group owner", [
        ("antiforward", "Anti-forward on or off"),
        ("permit", "Let someone forward"),
        ("unpermit", "Take that permission away"),
    ]),
    ("🔑 Owner only (you)", [
        ("cmd", "This list. Private, and Jay ignores everyone else"),
        ("forcejoin", "Choose which channels/groups people must join"),
        ("stats", "Bot stats and AI status"),
        ("who", "See how Jay recognises someone"),
        ("know", "Make Jay know someone personally"),
        ("forget", "Make someone a regular member again"),
        ("setmum", "Set mum's (Arianna's) account"),
        ("addemoji", "Save premium emojis"),
        ("delemoji", "Remove a premium emoji"),
        ("emojis", "List saved premium emojis"),
        ("addpack", "Choose Jay's sticker pack"),
        ("delpack", "Remove a sticker pack"),
        ("packs", "List Jay's sticker packs"),
        ("groups", "List my groups"),
        ("leavegroup", "Leave a group"),
        ("broadcast", "Message everyone (also /update)"),
        ("ytcheck", "Test YouTube downloads (private chat)"),
    ]),
]


def listed_commands():
    """Every command name that appears in the list."""
    return {name for _, rows in COMMANDS for name, _ in rows}


def render():
    parts = ["📋 <b>Jay's commands</b>"]
    for title, rows in COMMANDS:
        lines = "\n".join(f"/{name} - {html.escape(desc, quote=False)}" for name, desc in rows)
        parts.append(f"<b>{title}</b>\n<blockquote expandable>{lines}</blockquote>")
    parts.append("Tap a section to open it.")
    return "\n\n".join(parts)


def register(bot, owner_id):
    @bot.message_handler(commands=["cmd"])
    def cmd_list(message):
        user = message.from_user
        if not owner_id or user is None or user.id != owner_id:
            return                                     # nobody else gets any answer
        try:
            bot.send_message(owner_id, render(), parse_mode="HTML")    # always your private chat
        except Exception as e:
            print(f"[cmd] could not send the list: {e}")
            return
        if message.chat.type != "private":             # keep it out of the group
            try:
                bot.delete_message(message.chat.id, message.message_id)
            except Exception:
                pass
