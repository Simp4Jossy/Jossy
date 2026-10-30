import sqlite3

def init_db():
    conn = sqlite3.connect("jay_bot.db")
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS verified_users (
            user_id INTEGER PRIMARY KEY,
            joined INTEGER DEFAULT 0
        )
    ''')
    conn.commit()
    conn.close()

def is_user_verified(user_id):
    conn = sqlite3.connect("jay_bot.db")
    cursor = conn.cursor()
    cursor.execute("SELECT joined FROM verified_users WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    conn.close()
    return row is not None and row[0] == 1

def mark_user_verified(user_id):
    conn = sqlite3.connect("jay_bot.db")
    cursor = conn.cursor()
    cursor.execute("INSERT OR REPLACE INTO verified_users (user_id, joined) VALUES (?, 1)", (user_id,))
    conn.commit()
    conn.close()

