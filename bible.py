import os
import time
import threading
import schedule
import requests

USER_IDS_FILE = "users.txt"

def load_users():
    if not os.path.exists(USER_IDS_FILE):
        return set()
    with open(USER_IDS_FILE, "r") as f:
        return set(line.strip() for line in f if line.strip())

def save_user(user_id):
    users = load_users()
    if str(user_id) not in users:
        with open(USER_IDS_FILE, "a") as f:
            f.write(f"{user_id}\n")

def fetch_random_verse():
    """Fetches a random Bible verse using the free labs.bible.org API."""
    try:
        url = "https://labs.bible.org/api/?passage=random&type=json"
        response = requests.get(url, timeout=10)
        if response.status_code == 200:
            data = response.json()[0]
            book = data['bookname']
            chapter = data['chapter']
            verse = data['verse']
            text = data['text']
            return f"📖 *{book} {chapter}:{verse}*\n\n\"{text}\""
    except Exception as e:
        print(f"Error fetching verse: {e}")
    
    return "📖 *Philippians 4:13*\n\n\"I can do all things through Christ who strengthens me.\""

def broadcast_verse(bot, header_title):
    """Sends the formatted verse to all saved users."""
    users = load_users()
    if not users:
        print("No users registered for broadcast.")
        return

    verse_content = fetch_random_verse()
    full_message = f"{header_title}\n\n{verse_content}"

    for user_id in users:
        try:
            bot.send_message(user_id, full_message, parse_mode="Markdown")
            time.sleep(0.3)  # Delay to respect Telegram rate limits
        except Exception as e:
            print(f"Failed to send broadcast to {user_id}: {e}")

def run_scheduler(bot):
    # Set your preferred daily broadcast times here (24-hour format)
    schedule.every().day.at("09:00").do(lambda: broadcast_verse(bot, "🌅 *Morning Devotion*"))
    schedule.every().day.at("14:00").do(lambda: broadcast_verse(bot, "☀️ *Afternoon Reflection*"))
    schedule.every().day.at("20:00").do(lambda: broadcast_verse(bot, "🌙 *Night Peace*"))

    while True:
        schedule.run_pending()
        time.sleep(30)

def start_scheduler_thread(bot):
    """Starts the scheduler in a background thread and passes the bot instance."""
    scheduler_thread = threading.Thread(target=run_scheduler, args=(bot,), daemon=True)
    scheduler_thread.start()

