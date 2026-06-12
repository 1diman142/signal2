import sqlite3
import time
import logging
import os
from pathlib import Path
from datetime import datetime, timedelta
from config import ADMIN_IDS

logging.basicConfig(level=logging.INFO)

class SubscriptionManager:
    def __init__(self, db_name='subscriptions.db'):
        db_path = os.getenv("DB_PATH", "").strip()
        self.db_name = db_path or str(Path(__file__).resolve().parent / db_name)
        Path(self.db_name).resolve().parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(self.db_name) as conn:
            conn.execute('''
                CREATE TABLE IF NOT EXISTS subscriptions (
                    user_id INTEGER PRIMARY KEY,
                    expires_at INTEGER NOT NULL
                )
            ''')
            conn.execute('CREATE INDEX IF NOT EXISTS idx_expires_at ON subscriptions (expires_at)')

    def add_subscription(self, user_id: int, duration_days: int = 30):
        expires_at = int((datetime.now() + timedelta(days=duration_days)).timestamp())
        with sqlite3.connect(self.db_name) as conn:
            conn.execute('''
                INSERT INTO subscriptions (user_id, expires_at)
                VALUES (?, ?)
                ON CONFLICT(user_id) DO UPDATE SET expires_at = excluded.expires_at
            ''', (user_id, expires_at))
        logging.info(f"Подписка добавлена для {user_id}, истекает {expires_at}")

    def is_active(self, user_id: int) -> bool:
        if user_id in ADMIN_IDS:
            return True
        with sqlite3.connect(self.db_name) as conn:
            cur = conn.execute('SELECT expires_at FROM subscriptions WHERE user_id = ?', (user_id,))
            row = cur.fetchone()
            if row:
                return row[0] > int(time.time())
        return False

    def get_expiration_date(self, user_id: int):
        if user_id in ADMIN_IDS:
            return None
        with sqlite3.connect(self.db_name) as conn:
            cur = conn.execute('SELECT expires_at FROM subscriptions WHERE user_id = ?', (user_id,))
            row = cur.fetchone()
            return row[0] if row else None

    def get_all_active_users(self):
        active = []
        with sqlite3.connect(self.db_name) as conn:
            cur = conn.execute('SELECT user_id FROM subscriptions WHERE expires_at > ?', (int(time.time()),))
            active = [row[0] for row in cur.fetchall()]
        active.extend(ADMIN_IDS)
        return list(set(active))

    def get_active_subscriber_count(self):
        with sqlite3.connect(self.db_name) as conn:
            cur = conn.execute('SELECT COUNT(*) FROM subscriptions WHERE expires_at > ?', (int(time.time()),))
            return cur.fetchone()[0]

    def get_total_subscriber_count(self):
        with sqlite3.connect(self.db_name) as conn:
            cur = conn.execute('SELECT COUNT(*) FROM subscriptions')
            return cur.fetchone()[0]
