import time
import re
import threading
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton

def register_admin_handlers(bot):

    def is_admin(message):
        try:
            chat_member = bot.get_chat_member(message.chat.id, message.from_user.id)
            return chat_member.status in ['creator', 'administrator']
        except Exception:
            return False

    def extract_user(message):
        if message.reply_to_message:
            return message.reply_to_message.from_user.id

        text = message.text.strip()
        args = text.split()
        
        target = None
        if len(args) > 1:
            target = args[1]

        if target:
            if target.startswith('@'):
                try:
                    chat_user = bot.get_chat(target)
                    return chat_user.id
                except Exception:
                    try:
                        member = bot.get_chat_member(message.chat.id, target)
                        return member.user.id
                    except Exception:
                        return None
            elif target.isdigit():
                return int(target)

        if message.entities:
            for entity in message.entities:
                if entity.type == "text_mention":
                    return entity.user.id

        return None

    # --- BAN COMMAND ---
    @bot.message_handler(commands=['ban'])
    def ban_user(message):
        if message.chat.type not in ['group', 'supergroup']:
            bot.reply_to(message, "This command can only be used in group chats.")
            return
        if not is_admin(message):
            bot.reply_to(message, "You need admin privileges to use this command.")
            return

        target_user_id = extract_user(message)
        if not target_user_id:
            bot.reply_to(message, "Please reply to the user's message, tag them, or type `/ban @username`.", parse_mode="Markdown")
            return

        try:
            bot.ban_chat_member(message.chat.id, target_user_id)
            bot.reply_to(message, "User has been banned successfully.")
        except Exception as e:
            bot.reply_to(message, f"Failed to ban user. Make sure I have admin permissions to ban members. ({e})")

    # --- UNBAN COMMAND (Short & Clean) ---
    @bot.message_handler(commands=['unban'])
    def unban_user(message):
        if message.chat.type not in ['group', 'supergroup']:
            bot.reply_to(message, "This command can only be used in group chats.")
            return
        if not is_admin(message):
            bot.reply_to(message, "You need admin privileges to use this command.")
            return

        target_user_id = extract_user(message)
        if not target_user_id:
            bot.reply_to(message, "Please reply to the user's message, tag them, or type `/unban @username`.", parse_mode="Markdown")
            return

        try:
            bot.unban_chat_member(message.chat.id, target_user_id, only_if_banned=True)
            bot.reply_to(message, "Unbanned successfully")
        except Exception as e:
            bot.reply_to(message, f"Failed to unban user: {e}")

    # --- MUTE COMMAND ---
    @bot.message_handler(commands=['mute'])
    def mute_user(message):
        if message.chat.type not in ['group', 'supergroup']:
            bot.reply_to(message, "This command can only be used in group chats.")
            return
        if not is_admin(message):
            bot.reply_to(message, "You need admin privileges to use this command.")
            return

        target_user_id = extract_user(message)
        if not target_user_id:
            bot.reply_to(message, "Please reply to their message, tag them, or type `/mute @username 2h`.", parse_mode="Markdown")
            return

        args = message.text.split()
        duration_str = "1h"
        for arg in args[1:]:
            if re.match(r"^\d+[mhd]$", arg.lower()):
                duration_str = arg.lower()
                break

        match = re.match(r"^(\d+)([mhd])$", duration_str)
        val = int(match.group(1))
        unit = match.group(2)
        
        seconds = val * 60 if unit == 'm' else val * 3600 if unit == 'h' else val * 86400
        until_date = int(time.time()) + seconds

        try:
            bot.restrict_chat_member(
                chat_id=message.chat.id,
                user_id=target_user_id,
                until_date=until_date,
                can_send_messages=False
            )
            
            try:
                target_member = bot.get_chat_member(message.chat.id, target_user_id)
                target_name = target_member.user.first_name
            except Exception:
                target_name = "User"

            bot.reply_to(message, f"{target_name} has been muted for {val}{unit}.")

            def auto_unmute_announce():
                time.sleep(seconds)
                try:
                    bot.send_message(
                        message.chat.id,
                        f"Notice: <a href='tg://user?id={target_user_id}'>{target_name}</a>, your mute duration has expired. You can now send messages.",
                        parse_mode="HTML"
                    )
                except Exception:
                    pass

            threading.Thread(target=auto_unmute_announce, daemon=True).start()

        except Exception as e:
            bot.reply_to(message, f"Failed to mute user: {e}")

    # --- UNMUTE COMMAND ---
    @bot.message_handler(commands=['unmute'])
    def unmute_user(message):
        if message.chat.type not in ['group', 'supergroup']:
            bot.reply_to(message, "This command can only be used in group chats.")
            return
        if not is_admin(message):
            bot.reply_to(message, "You need admin privileges to use this command.")
            return

        target_user_id = extract_user(message)
        if not target_user_id:
            bot.reply_to(message, "Please reply to their message, tag them, or type `/unmute @username`.", parse_mode="Markdown")
            return

        try:
            bot.restrict_chat_member(
                chat_id=message.chat.id,
                user_id=target_user_id,
                can_send_messages=True,
                can_send_media_messages=True,
                can_send_other_messages=True,
                can_add_web_page_previews=True
            )

            try:
                target_member = bot.get_chat_member(message.chat.id, target_user_id)
                target_name = target_member.user.first_name
            except Exception:
                target_name = "User"

            bot.send_message(
                message.chat.id,
                f"Restrictions lifted for <a href='tg://user?id={target_user_id}'>{target_name}</a>. You may speak in the chat again.",
                parse_mode="HTML"
            )
        except Exception as e:
            bot.reply_to(message, f"Failed to unmute user: {e}")

    # --- WELCOME NEW MEMBERS WITH TAGS ---
    @bot.message_handler(content_types=['new_chat_members'])
    def wellcome_new_members(message):
        if message.chat.type not in ['group', 'supergroup']:
            return

        for member in message.new_chat_members:
            if member.id == bot.get_me().id:
                continue

            member_id = member.id
            member_name = member.first_name
            
            welcome_text = (
                f"Welcome to {message.chat.title}, "
                f"<a href='tg://user?id={member_id}'>{member_name}</a>! "
                "Glad to have you here. Enjoy your stay!"
            )
            
            try:
                bot.send_message(
                    message.chat.id, 
                    welcome_text, 
                    parse_mode="HTML"
                )
            except Exception as e:
                print(f"Welcome error: {e}")
		
    # --- PROMOTE COMMAND ---
    @bot.message_handler(commands=['promote'])
    def promote_user(message):
        if message.chat.type not in ['group', 'supergroup']:
            bot.reply_to(message, "This command can only be used in group chats.")
            return
        if not is_admin(message):
            bot.reply_to(message, "You need admin privileges to use this command.")
            return

        target_user_id = extract_user(message)
        if not target_user_id:
            bot.reply_to(message, "Please reply to the user's message, tag them, or type `/promote @username`.", parse_mode="Markdown")
            return

        try:
            # Granting standard admin rights (modify as needed)
            bot.promote_chat_member(
                chat_id=message.chat.id,
                user_id=target_user_id,
                is_anonymous=False,
                can_manage_chat=True,
                can_delete_messages=True,
                can_manage_video_chats=False,
                can_restrict_members=True,
                can_promote_members=False,
                can_change_info=True,
                can_invite_users=True
            )
            
            try:
                target_member = bot.get_chat_member(message.chat.id, target_user_id)
                target_name = target_member.user.first_name
            except Exception:
                target_name = "User"

            bot.send_message(
                message.chat.id,
                f"Congratulations to <a href='tg://user?id={target_user_id}'>{target_name}</a>! You have been promoted to administrator. 👑",
                parse_mode="HTML"
            )
        except Exception as e:
            bot.reply_to(message, f"Failed to promote user. Make sure I have admin permissions to add administrators. ({e})")

