import os
import sqlite3
import logging
import random
import json
import uuid
from datetime import datetime, timedelta
from telegram import (
    Update,
    ReplyKeyboardMarkup,
    KeyboardButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto
)
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
    JobQueue
)

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# تنظیمات ربات
BOT_TOKEN = "8269762228:AAEHor-HA004A64pxMT4QBjUKNHi41On7I0"
ADMIN_CHAT_IDS = [74873812]
SUPPORT_USERNAME = "@Mehdikarimii55"
BOT_USERNAME = "@mehdi135558_bot"

# ولت‌های ارزی
TRON_WALLET = "TRHhYdbHkoqpsih7tEztYuB3RcEtXo1UAP"
TON_WALLET = "UQA4wjRhtDqNaNNAJqxI9KO4v62FM74ujhAJgwDojWr1HR9s"

# حداقل برداشت (دلار)
MIN_WITHDRAWAL = 3

# حداقل و حداکثر مبلغ بازی
MIN_GAME_AMOUNT = 0.1
MAX_GAME_AMOUNT = 10000

# کارمزد بازی (5٪)
GAME_FEE_PERCENTAGE = 0.05

# پاداش زیرمجموعه‌گیری (دلار ثابت)
REFERRAL_BONUS = 0.32

# مسیر دیتابیس با تنظیمات WAL
DB_PATH = "betting_bot_fixed.db"

# وضعیت‌های کاربر
user_states = {}
pending_crypto_hash = {}
pending_crypto_topup = {}

# سیستم بازی‌ها - فقط برای بازی‌های فعال
active_games = {}

# Rate limiting
last_user_action = {}

# ===== توابع دیتابیس =====
def get_db_connection():
    """ایجاد اتصال به دیتابیس با تنظیمات WAL"""
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.row_factory = sqlite3.Row
    return conn

def init_database():
    """راه‌اندازی اولیه دیتابیس"""
    conn = get_db_connection()
    cur = conn.cursor()
    
    # جدول کاربران
    cur.execute("""
    CREATE TABLE IF NOT EXISTS users(
        chat_id INTEGER PRIMARY KEY,
        balance REAL DEFAULT 0,
        is_banned INTEGER DEFAULT 0,
        referrer INTEGER DEFAULT NULL,
        referral_code TEXT UNIQUE,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)
    
    # جدول قوانین
    cur.execute("""
    CREATE TABLE IF NOT EXISTS rules(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        rules_text TEXT NOT NULL,
        last_updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)
    
    # جدول راهنما
    cur.execute("""
    CREATE TABLE IF NOT EXISTS help_text(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        help_text TEXT NOT NULL,
        last_updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)
    
    # جدول درخواست‌های برداشت
    cur.execute("""
    CREATE TABLE IF NOT EXISTS withdrawals(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER,
        amount REAL,
        crypto_type TEXT,
        wallet_address TEXT,
        status TEXT DEFAULT 'pending',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        processed_at TIMESTAMP,
        admin_id INTEGER
    )
    """)
    
    # جدول چنل‌های اجباری
    cur.execute("""
    CREATE TABLE IF NOT EXISTS forced_join(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id TEXT NOT NULL UNIQUE,
        chat_title TEXT,
        chat_type TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)
    
    # جدول زیرمجموعه‌ها
    cur.execute("""
    CREATE TABLE IF NOT EXISTS referrals(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        referrer_id INTEGER NOT NULL,
        referred_id INTEGER NOT NULL UNIQUE,
        bonus_paid BOOLEAN DEFAULT FALSE,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)
    
    # جدول بازی‌ها
    cur.execute("""
    CREATE TABLE IF NOT EXISTS games(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        game_id TEXT NOT NULL UNIQUE,
        creator_id INTEGER NOT NULL,
        opponent_id INTEGER,
        amount REAL NOT NULL,
        winner_id INTEGER,
        creator_balance_before REAL,
        opponent_balance_before REAL,
        creator_balance_after REAL,
        opponent_balance_after REAL,
        fee REAL,
        status TEXT DEFAULT 'pending',
        chat_id INTEGER,
        message_id INTEGER,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        locked_at TIMESTAMP,
        ended_at TIMESTAMP
    )
    """)
    
    # جدول عکس‌های بازی
    cur.execute("""
    CREATE TABLE IF NOT EXISTS game_photos(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        photo_type TEXT NOT NULL,
        file_id TEXT NOT NULL,
        file_unique_id TEXT,
        last_updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)
    
    # جدول تراکنش‌های انتقال
    cur.execute("""
    CREATE TABLE IF NOT EXISTS transfers(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sender_id INTEGER NOT NULL,
        receiver_id INTEGER NOT NULL,
        amount REAL NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)
    
    # ایجاد ایندکس‌ها
    cur.execute("CREATE INDEX IF NOT EXISTS idx_games_game_id ON games(game_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_games_status ON games(status)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_games_creator ON games(creator_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_games_opponent ON games(opponent_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_withdrawals_status ON withdrawals(status)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_referrals_referrer ON referrals(referrer_id)")
    
    # اضافه کردن قوانین پیش‌فرض
    cur.execute("SELECT COUNT(*) FROM rules")
    if cur.fetchone()[0] == 0:
        default_rules = """🎯 قوانین ربات شرط‌بندی 🎯

🔸 قوانین عمومی:
• استفاده از ربات برای افراد بالای 18 سال
• مسئولیت شرط‌بندی بر عهده کاربر است

🔸 قوانین مالی:
• حداقل برداشت: 3 دلار
• برداشت‌ها طی 24 ساعت پردازش می‌شوند
• تمامی پرداخت‌ها غیرقابل بازگشت است

🔸 قوانین بازی:
• حداقل مبلغ بازی: 0.1 دلار
• کارمزد بازی: 5٪ از کل مبلغ
• بازی بین دو نفر انجام می‌شود
• برنده به صورت تصادفی انتخاب می‌شود

🔸 نکات مهم:
• در صورت نقض قوانین، حساب مسدود می‌شود
• این سرویس هیچ مسئولیتی در قبال استفاده نادرست ندارد

✅ با استفاده از ربات، قوانین را پذیرفته‌اید."""
        cur.execute("INSERT INTO rules (rules_text) VALUES (?)", (default_rules,))
    
    # اضافه کردن راهنمای پیش‌فرض
    cur.execute("SELECT COUNT(*) FROM help_text")
    if cur.fetchone()[0] == 0:
        default_help = """ℹ️ راهنمای ربات ℹ️

💰 موجودی حساب:
• نمایش موجودی دلاری شما

💳 افزایش موجودی:
1. انتخاب ارز (TON یا TRON)
2. واریز به آدرس کیف‌پول
3. ارسال هش تراکنش
4. تأیید توسط ادمین

💸 برداشت موجودی:
1. انتخاب ارز (TON یا TRON)
2. وارد کردن مبلغ (حداقل 3 دلار)
3. وارد کردن آدرس کیف‌پول
4. تأیید توسط ادمین

🎮 سیستم بازی:
• برای شروع بازی در گروه: بازی 0.1 (مثال)
• حداقل مبلغ: 0.1 دلار
• حداکثر مبلغ: 10000 دلار
• کارمزد: 5٪ از کل مبلغ
• برنده به صورت تصادفی انتخاب می‌شود

👥 سیستم زیرمجموعه‌گیری:
• با دعوت دوستان 0.32 دلار پاداش دریافت کنید
• از لینک دعوت اختصاصی خود استفاده کنید

📞 پشتیبانی:
• برای مشکل یا سوال با پشتیبانی تماس بگیرید

✅ نکته: تمامی تراکنش‌ها به دلار محاسبه می‌شوند."""
        cur.execute("INSERT INTO help_text (help_text) VALUES (?)", (default_help,))
    
    conn.commit()
    conn.close()

init_database()

# ===== توابع مدیریت عکس بازی =====
def get_game_photo(photo_type):
    """دریافت عکس بازی از دیتابیس"""
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT file_id FROM game_photos WHERE photo_type = ? ORDER BY last_updated DESC LIMIT 1", (photo_type,))
    row = cur.fetchone()
    conn.close()
    return row['file_id'] if row else None

def update_game_photo(photo_type, file_id, file_unique_id=None):
    """به‌روزرسانی عکس بازی در دیتابیس"""
    conn = get_db_connection()
    cur = conn.cursor()
    
    cur.execute("DELETE FROM game_photos WHERE photo_type = ?", (photo_type,))
    
    cur.execute("INSERT INTO game_photos (photo_type, file_id, file_unique_id) VALUES (?, ?, ?)", 
                (photo_type, file_id, file_unique_id))
    
    conn.commit()
    conn.close()
    return True

def ensure_user(chat_id):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("INSERT OR IGNORE INTO users(chat_id) VALUES (?)", (chat_id,))
    conn.commit()
    conn.close()

def get_user_balance(chat_id):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT balance FROM users WHERE chat_id=?", (chat_id,))
    row = cur.fetchone()
    conn.close()
    return row['balance'] if row else 0

def update_balance(chat_id, amount):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("UPDATE users SET balance = balance + ? WHERE chat_id=?", (amount, chat_id))
    conn.commit()
    conn.close()

def increase_user_balance(chat_id, amount):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("INSERT OR IGNORE INTO users(chat_id) VALUES (?)", (chat_id,))
    cur.execute("UPDATE users SET balance = balance + ? WHERE chat_id=?", (amount, chat_id))
    conn.commit()
    conn.close()
    return True

def decrease_user_balance(chat_id, amount):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT balance FROM users WHERE chat_id=?", (chat_id,))
        row = cur.fetchone()
        current_balance = row['balance'] if row else 0
        
        if current_balance < amount:
            return False, "موجودی کاربر کافی نیست"
        
        cur.execute("UPDATE users SET balance = balance - ? WHERE chat_id=?", (amount, chat_id))
        conn.commit()
        conn.close()
        return True, "موجودی با موفقیت کاهش یافت"
    except Exception as e:
        conn.rollback()
        conn.close()
        logger.error(f"خطا در decrease_user_balance برای کاربر {chat_id}: {e}")
        return False, f"خطا در سیستم: {str(e)}"

def is_user_banned(chat_id):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT is_banned FROM users WHERE chat_id=?", (chat_id,))
    row = cur.fetchone()
    conn.close()
    return bool(row['is_banned']) if row else False

def ban_user(chat_id):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("INSERT OR IGNORE INTO users(chat_id) VALUES (?)", (chat_id,))
    cur.execute("UPDATE users SET is_banned=1 WHERE chat_id=?", (chat_id,))
    conn.commit()
    conn.close()
    return True

def unban_user(chat_id):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("UPDATE users SET is_banned=0 WHERE chat_id=?", (chat_id,))
    conn.commit()
    conn.close()
    return True

def get_user_stats_admin():
    conn = get_db_connection()
    cur = conn.cursor()
    
    cur.execute("SELECT COUNT(*) FROM users")
    total_users = cur.fetchone()[0]
    
    cur.execute("SELECT COUNT(*) FROM users WHERE is_banned=1")
    banned_users = cur.fetchone()[0]
    
    cur.execute("SELECT COUNT(*) FROM users WHERE created_at >= datetime('now', '-1 day')")
    today_users = cur.fetchone()[0]
    
    active_users = total_users - banned_users
    
    conn.close()
    return total_users, banned_users, today_users, active_users

def get_all_users():
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT chat_id FROM users WHERE is_banned=0")
    users = cur.fetchall()
    conn.close()
    return [user['chat_id'] for user in users]

def get_rules():
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT rules_text, last_updated FROM rules ORDER BY id DESC LIMIT 1")
    row = cur.fetchone()
    conn.close()
    if row:
        return row['rules_text'], row['last_updated']
    else:
        return "📜 قوانین در حال بروزرسانی...", None

def update_rules(new_rules_text):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("INSERT INTO rules (rules_text) VALUES (?)", (new_rules_text,))
    conn.commit()
    conn.close()
    return True

def get_help_text():
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT help_text, last_updated FROM help_text ORDER BY id DESC LIMIT 1")
    row = cur.fetchone()
    conn.close()
    if row:
        return row['help_text'], row['last_updated']
    else:
        return "ℹ️ راهنما در حال بروزرسانی...", None

def update_help_text(new_help_text):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("INSERT INTO help_text (help_text) VALUES (?)", (new_help_text,))
    conn.commit()
    conn.close()
    return True

def create_withdrawal(chat_id, amount, crypto_type, wallet_address):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO withdrawals (chat_id, amount, crypto_type, wallet_address, status)
        VALUES (?, ?, ?, ?, 'pending')
    """, (chat_id, amount, crypto_type, wallet_address,))
    conn.commit()
    withdrawal_id = cur.lastrowid
    conn.close()
    return withdrawal_id

def get_pending_withdrawals():
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT w.id, w.chat_id, w.amount, w.crypto_type, w.wallet_address, w.created_at
        FROM withdrawals w
        JOIN users u ON w.chat_id = u.chat_id
        WHERE w.status = 'pending'
        ORDER BY w.created_at
    """)
    withdrawals = cur.fetchall()
    conn.close()
    return withdrawals

def update_withdrawal_status(withdrawal_id, status, admin_id):
    conn = get_db_connection()
    cur = conn.cursor()
    if status == "completed":
        cur.execute("""
            UPDATE withdrawals 
            SET status=?, processed_at=CURRENT_TIMESTAMP, admin_id=?
            WHERE id=?
        """, (status, admin_id, withdrawal_id))
    else:
        cur.execute("""
            UPDATE withdrawals 
            SET status=?, admin_id=?
            WHERE id=?
        """, (status, admin_id, withdrawal_id))
    conn.commit()
    conn.close()
    return True

def get_withdrawal_details(withdrawal_id):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT chat_id, amount, crypto_type, wallet_address FROM withdrawals WHERE id=?", (withdrawal_id,))
    withdrawal = cur.fetchone()
    conn.close()
    return withdrawal

def add_forced_join_chat(chat_id, chat_title, chat_type):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("INSERT INTO forced_join (chat_id, chat_title, chat_type) VALUES (?, ?, ?)", 
                (chat_id, chat_title, chat_type))
    conn.commit()
    conn.close()
    return True

def remove_forced_join_chat(chat_id):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("DELETE FROM forced_join WHERE chat_id=?", (chat_id,))
    conn.commit()
    conn.close()
    return True

def get_forced_join_chats():
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT chat_id, chat_title, chat_type FROM forced_join")
    chats = cur.fetchall()
    conn.close()
    return chats

def get_forced_join_chat(chat_id):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT chat_id, chat_title, chat_type FROM forced_join WHERE chat_id=?", (chat_id,))
    chat = cur.fetchone()
    conn.close()
    return chat

# ===== توابع سیستم بازی =====

def normalize_number(text):
    """تبدیل اعداد فارسی و حذف کاما"""
    persian_numbers = '۰۱۲۳۴۵۶۷۸۹'
    english_numbers = '0123456789'
    
    for p, e in zip(persian_numbers, english_numbers):
        text = text.replace(p, e)
    
    return text.replace(',', '').strip()

def generate_game_id():
    """تولید آیدی منحصربه‌فرد برای بازی"""
    return f"GAME{uuid.uuid4().hex[:8].upper()}"

def create_game_record(game_id, creator_id, amount, chat_id, message_id):
    """ثبت بازی در دیتابیس"""
    conn = get_db_connection()
    cur = conn.cursor()
    
    cur.execute("""
        INSERT INTO games (game_id, creator_id, amount, status, chat_id, message_id)
        VALUES (?, ?, ?, 'pending', ?, ?)
    """, (game_id, creator_id, amount, chat_id, message_id))
    
    conn.commit()
    conn.close()
    return True

def lock_game(game_id):
    """قفل کردن بازی برای جلوگیری از race condition"""
    conn = get_db_connection()
    cur = conn.cursor()
    
    cur.execute("""
        UPDATE games 
        SET status = 'locked', locked_at = CURRENT_TIMESTAMP
        WHERE game_id = ? AND status = 'pending'
    """, (game_id,))
    
    rowcount = cur.rowcount
    conn.commit()
    conn.close()
    return rowcount > 0

def unlock_game(game_id):
    """باز کردن قفل بازی در صورت خطا"""
    conn = get_db_connection()
    cur = conn.cursor()
    
    cur.execute("""
        UPDATE games 
        SET status = 'pending', locked_at = NULL
        WHERE game_id = ? AND status = 'locked'
    """, (game_id,))
    
    rowcount = cur.rowcount
    conn.commit()
    conn.close()
    return rowcount > 0

def update_game_opponent(game_id, opponent_id):
    """ثبت حریف در بازی"""
    conn = get_db_connection()
    cur = conn.cursor()
    
    cur.execute("""
        UPDATE games 
        SET opponent_id = ?, status = 'active'
        WHERE game_id = ? AND status = 'locked'
    """, (opponent_id, game_id))
    
    conn.commit()
    conn.close()
    return True

def complete_game(game_id, winner_id, creator_balance_before, opponent_balance_before, 
                  creator_balance_after, opponent_balance_after, fee):
    """تکمیل بازی و ثبت برنده"""
    conn = get_db_connection()
    cur = conn.cursor()
    
    cur.execute("""
        UPDATE games 
        SET winner_id = ?, 
            creator_balance_before = ?,
            opponent_balance_before = ?,
            creator_balance_after = ?,
            opponent_balance_after = ?,
            fee = ?,
            status = 'completed',
            ended_at = CURRENT_TIMESTAMP
        WHERE game_id = ?
    """, (winner_id, creator_balance_before, opponent_balance_before, 
          creator_balance_after, opponent_balance_after, fee, game_id))
    
    conn.commit()
    conn.close()
    return True

def cancel_game(game_id):
    """لغو بازی"""
    conn = get_db_connection()
    cur = conn.cursor()
    
    cur.execute("""
        UPDATE games 
        SET status = 'cancelled',
            ended_at = CURRENT_TIMESTAMP
        WHERE game_id = ?
    """, (game_id,))
    
    conn.commit()
    conn.close()
    return True

def get_pending_game(game_id):
    """دریافت اطلاعات بازی در حال انتظار"""
    conn = get_db_connection()
    cur = conn.cursor()
    
    cur.execute("""
        SELECT game_id, creator_id, amount, status, chat_id, message_id
        FROM games 
        WHERE game_id = ? AND status IN ('pending', 'locked')
    """, (game_id,))
    
    row = cur.fetchone()
    conn.close()
    return dict(row) if row else None

def cleanup_old_pending_games():
    """پاکسازی بازی‌های قدیمی"""
    conn = get_db_connection()
    cur = conn.cursor()
    
    cur.execute("""
        UPDATE games 
        SET status = 'cancelled', ended_at = CURRENT_TIMESTAMP
        WHERE status IN ('pending', 'locked')
        AND datetime(created_at) < datetime('now', '-10 minutes')
    """)
    
    cleaned_count = cur.rowcount
    conn.commit()
    conn.close()
    
    if cleaned_count > 0:
        logger.info(f"تمیز کردن بازی‌های قدیمی: {cleaned_count} بازی لغو شد")
    
    return cleaned_count

def get_user_game_stats(chat_id):
    """دریافت آمار بازی‌های کاربر"""
    conn = get_db_connection()
    cur = conn.cursor()
    
    cur.execute("SELECT COUNT(*) FROM games WHERE creator_id = ?", (chat_id,))
    created_games = cur.fetchone()[0]
    
    cur.execute("SELECT COUNT(*) FROM games WHERE winner_id = ?", (chat_id,))
    won_games = cur.fetchone()[0]
    
    cur.execute("SELECT COUNT(*) FROM games WHERE opponent_id = ?", (chat_id,))
    participated_games = cur.fetchone()[0]
    
    cur.execute("SELECT SUM(amount) FROM games WHERE winner_id = ?", (chat_id,))
    total_won_amount = cur.fetchone()[0] or 0
    
    conn.close()
    return created_games, won_games, participated_games, total_won_amount

# ===== توابع سیستم زیرمجموعه‌گیری =====

def generate_referral_code(chat_id):
    """تولید کد دعوت منحصربه‌فرد برای کاربر"""
    import hashlib
    code = hashlib.md5(f"{chat_id}{datetime.now()}".encode()).hexdigest()[:8].upper()
    return code

def ensure_referral_code(chat_id):
    """اطمینان از وجود کد دعوت برای کاربر"""
    conn = get_db_connection()
    cur = conn.cursor()
    
    cur.execute("SELECT referral_code FROM users WHERE chat_id=?", (chat_id,))
    row = cur.fetchone()
    
    if not row or not row['referral_code']:
        referral_code = generate_referral_code(chat_id)
        cur.execute("UPDATE users SET referral_code=? WHERE chat_id=?", (referral_code, chat_id))
        conn.commit()
    else:
        referral_code = row['referral_code']
    
    conn.close()
    return referral_code

def add_referral(referrer_id, referred_id):
    """ثبت زیرمجموعه جدید"""
    conn = get_db_connection()
    cur = conn.cursor()
    
    cur.execute("SELECT COUNT(*) FROM referrals WHERE referred_id=?", (referred_id,))
    if cur.fetchone()[0] > 0:
        conn.close()
        return False
    
    try:
        cur.execute("INSERT INTO referrals (referrer_id, referred_id) VALUES (?, ?)", 
                   (referrer_id, referred_id))
        conn.commit()
        success = True
    except sqlite3.IntegrityError:
        success = False
    
    conn.close()
    return success

def get_referrer_id(referred_id):
    """دریافت آیدی معرف کاربر"""
    conn = get_db_connection()
    cur = conn.cursor()
    
    cur.execute("SELECT referrer_id FROM referrals WHERE referred_id=?", (referred_id,))
    row = cur.fetchone()
    
    conn.close()
    return row['referrer_id'] if row else None

def get_referral_stats(chat_id):
    """دریافت آمار زیرمجموعه‌ها"""
    conn = get_db_connection()
    cur = conn.cursor()
    
    cur.execute("SELECT COUNT(*) FROM referrals WHERE referrer_id=?", (chat_id,))
    total_referrals = cur.fetchone()[0]
    
    cur.execute("SELECT COUNT(*) FROM referrals WHERE referrer_id=? AND bonus_paid=1", (chat_id,))
    paid_referrals = cur.fetchone()[0]
    
    total_bonus = paid_referrals * REFERRAL_BONUS
    
    conn.close()
    return total_referrals, paid_referrals, total_bonus

def pay_referral_bonus(referred_id):
    """پرداخت پاداش به معرف"""
    referrer_id = get_referrer_id(referred_id)
    
    if not referrer_id:
        return False
    
    conn = get_db_connection()
    cur = conn.cursor()
    
    cur.execute("SELECT bonus_paid FROM referrals WHERE referrer_id=? AND referred_id=?", 
                (referrer_id, referred_id))
    row = cur.fetchone()
    
    if row and row['bonus_paid'] == 1:
        conn.close()
        return False
    
    cur.execute("UPDATE users SET balance = balance + ? WHERE chat_id=?", (REFERRAL_BONUS, referrer_id))
    
    cur.execute("UPDATE referrals SET bonus_paid = 1 WHERE referrer_id=? AND referred_id=?", 
                (referrer_id, referred_id))
    
    conn.commit()
    conn.close()
    return True

async def check_user_membership(context: ContextTypes.DEFAULT_TYPE, user_id: int, chat_id: str):
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
        if member.status in ['member', 'administrator', 'creator']:
            return True
        return False
    except Exception as e:
        logger.error(f"خطا در بررسی عضویت کاربر {user_id} در {chat_id}: {e}")
        return False

async def check_all_forced_joins(context: ContextTypes.DEFAULT_TYPE, user_id: int):
    forced_chats = get_forced_join_chats()
    if not forced_chats:
        return True, []
    
    not_joined = []
    for chat in forced_chats:
        chat_id, chat_title, chat_type = chat
        is_member = await check_user_membership(context, user_id, chat_id)
        if not is_member:
            not_joined.append((chat_title, chat_id, chat_type))
    
    if not_joined:
        return False, not_joined
    return True, []

# ===== سیستم بازی‌ها =====

async def handle_group_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """مدیریت پیام‌های گروه"""
    # حل مشکل 1: هندل نکردن Updateهایی که متن ندارن
    if not update.message or not update.message.text:
        return
    
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id
    text = update.message.text.strip()
    
    if update.effective_chat.type not in ['group', 'supergroup']:
        return
    
    if is_user_banned(user_id):
        return
    
    ensure_user(user_id)
    
    if text.startswith('/start'):
        return
    
    if text.lower() == "موجودی":
        balance = get_user_balance(user_id)
        try:
            await update.message.reply_text(
                f"💰 موجودی شما: ${balance:.2f}\n\n"
                f"💳 برای افزایش موجودی، به ربات پیام دهید و از منوی اصلی استفاده کنید.",
                reply_to_message_id=update.message.message_id
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام موجودی: {e}")
        return
    
    if text.lower().startswith("بازی "):
        await handle_game_command(update, context)
        return

async def handle_game_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """مدیریت دستور بازی در گروه"""
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id
    text = update.message.text.strip()
    
    if not text.lower().startswith("بازی "):
        return
    
    # حل مشکل 7: Rate limiting
    current_time = datetime.now().timestamp()
    if user_id in last_user_action:
        time_diff = current_time - last_user_action[user_id]
        if time_diff < 2:  # 2 ثانیه محدودیت
            try:
                await update.message.reply_text(
                    "⏳ لطفاً کمی صبر کنید و دوباره تلاش کنید.",
                    reply_to_message_id=update.message.message_id
                )
            except Exception as e:
                logger.error(f"خطا در ارسال پیام rate limit: {e}")
            return
    
    last_user_action[user_id] = current_time
    
    # حل مشکل 7: بررسی بازی در انتظار کاربر
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM games WHERE creator_id = ? AND status IN ('pending', 'locked')", (user_id,))
    pending_games_count = cur.fetchone()[0]
    conn.close()
    
    if pending_games_count > 0:
        try:
            await update.message.reply_text(
                "⏳ شما در حال حاضر یک بازی در انتظار دارید. لطفاً صبر کنید.",
                reply_to_message_id=update.message.message_id
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام بازی در انتظار: {e}")
        return
    
    try:
        amount_text = text.split(" ", 1)[1]
        amount_text = normalize_number(amount_text)
        amount = float(amount_text)
    except (ValueError, IndexError):
        try:
            await update.message.reply_text(
                "❌ فرمت دستور نادرست است!\n\n"
                "📌 فرمت صحیح:\n"
                "بازی 0.1 (مثال)\n\n"
                "💰 مبلغ باید بین 0.1 تا 10000 دلار باشد.",
                reply_to_message_id=update.message.message_id
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام فرمت نادرست: {e}")
        return
    
    if amount < MIN_GAME_AMOUNT:
        try:
            await update.message.reply_text(
                f"❌ مبلغ بازی کمتر از حد مجاز است!\n\n"
                f"💰 حداقل مبلغ: {MIN_GAME_AMOUNT} دلار",
                reply_to_message_id=update.message.message_id
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام حداقل مبلغ: {e}")
        return
    
    if amount > MAX_GAME_AMOUNT:
        try:
            await update.message.reply_text(
                f"❌ مبلغ بازی بیشتر از حد مجاز است!\n\n"
                f"💰 حداکثر مبلغ: {MAX_GAME_AMOUNT} دلار",
                reply_to_message_id=update.message.message_id
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام حداکثر مبلغ: {e}")
        return
    
    # بررسی موجودی کاربر
    user_balance = get_user_balance(user_id)
    if user_balance < amount:
        try:
            await update.message.reply_text(
                f"❌ موجودی شما کافی نیست!\n\n"
                f"💰 مبلغ بازی: {amount:.2f} دلار\n"
                f"💰 موجودی شما: {user_balance:.2f} دلار",
                reply_to_message_id=update.message.message_id
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام موجودی ناکافی: {e}")
        return
    
    game_id = generate_game_id()
    
    start_photo_id = get_game_photo('start')
    
    # اطلاعات سازنده
    creator_username = f"@{update.effective_user.username}" if update.effective_user.username else f"آیدی: {user_id}"
    
    caption = (
        f"◈ ━━━ Betdo ━━━ ◈\n"
        f"𝐕𝐈𝐏 | بازی جدید✅\n"
        f"𝐕𝐈𝐏 | سازنده بازی : {creator_username}\n"
        f"𝐕𝐈𝐏 | برنده : \n"
        f"𝐕𝐈𝐏 | بازنده : \n"
        f"𝐕𝐈𝐏 | مبلغ شرط: ${amount:.2f}\n"
        f"𝐕𝐈𝐏 | جایزه: ${amount * 2 * (1 - GAME_FEE_PERCENTAGE):.2f}\n"
        f"𝐕𝐈𝐏 | مالیات: ${amount * 2 * GAME_FEE_PERCENTAGE:.2f}\n"
        f"◈ ━━━ Betdo ━━━ ◈\n"
        f"\nبرای شرکت در بازی روی دکمه زیر کلیک کنید."
    )
    
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("🎮 بازی میکنم", callback_data=f"join_game:{game_id}")],
        [InlineKeyboardButton("❌ لغو بازی", callback_data=f"cancel_game:{game_id}:{user_id}")]
    ])
    
    try:
        if start_photo_id:
            sent_message = await context.bot.send_photo(
                chat_id=chat_id,
                photo=start_photo_id,
                caption=caption,
                reply_markup=keyboard
            )
            message_id = sent_message.message_id
        else:
            sent_message = await context.bot.send_message(
                chat_id=chat_id,
                text=caption,
                reply_markup=keyboard
            )
            message_id = sent_message.message_id
    except Exception as e:
        logger.error(f"خطا در ارسال پیام بازی: {e}")
        try:
            await update.message.reply_text(
                f"❌ خطا در ایجاد بازی! لطفاً دوباره تلاش کنید.",
                reply_to_message_id=update.message.message_id
            )
        except Exception as e2:
            logger.error(f"خطا در ارسال پیام خطا: {e2}")
        return
    
    # ثبت بازی در دیتابیس
    create_game_record(game_id, user_id, amount, chat_id, message_id)
    
    # ذخیره در active_games برای دسترسی سریع
    active_games[game_id] = {
        'creator_id': user_id,
        'creator_name': update.effective_user.first_name,
        'creator_username': update.effective_user.username,
        'amount': amount,
        'status': 'pending',
        'chat_id': chat_id,
        'message_id': message_id
    }
    
    logger.info(f"بازی جدید ایجاد شد: {game_id} توسط کاربر {user_id}")

async def handle_game_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """مدیریت کلیک روی دکمه‌های بازی"""
    query = update.callback_query
    
    # حل مشکل 6: پاسخ سریع به callback
    try:
        await query.answer()
    except Exception as e:
        logger.error(f"خطا در پاسخ به callback: {e}")
        return
    
    user_id = query.from_user.id
    data = query.data
    
    if is_user_banned(user_id):
        return
    
    if data.startswith("join_game:"):
        await handle_join_game(query, context, data)
    elif data.startswith("cancel_game:"):
        await handle_cancel_game(query, context, data)

async def handle_join_game(query, context: ContextTypes.DEFAULT_TYPE, data: str):
    """مدیریت شرکت در بازی"""
    try:
        game_id = data.split(":")[1]
    except:
        try:
            await query.edit_message_text("❌ خطا در دریافت اطلاعات بازی!")
        except Exception as e:
            logger.error(f"خطا در ویرایش پیام خطا: {e}")
        return
    
    # Rate limiting
    current_time = datetime.now().timestamp()
    if query.from_user.id in last_user_action:
        time_diff = current_time - last_user_action[query.from_user.id]
        if time_diff < 2:
            try:
                await query.answer("⏳ لطفاً کمی صبر کنید و دوباره تلاش کنید.", show_alert=True)
            except Exception as e:
                logger.error(f"خطا در پاسخ rate limit: {e}")
            return
    
    last_user_action[query.from_user.id] = current_time
    
    # اول قفل بازی برای جلوگیری از race condition
    if not lock_game(game_id):
        try:
            await query.answer("❌ این بازی قبلاً شروع شده یا لغو شده!", show_alert=True)
        except Exception as e:
            logger.error(f"خطا در پاسخ بازی قفل شده: {e}")
        return
    
    try:
        # دریافت اطلاعات بازی از دیتابیس
        game_data = get_pending_game(game_id)
        if not game_data:
            try:
                await query.answer("❌ این بازی دیگر فعال نیست!", show_alert=True)
            except Exception as e:
                logger.error(f"خطا در پاسخ بازی غیرفعال: {e}")
            unlock_game(game_id)  # حل مشکل 5: باز کردن قفل
            return
        
        if game_data['creator_id'] == query.from_user.id:
            try:
                await query.answer("❌ شما سازنده این بازی هستید!", show_alert=True)
            except Exception as e:
                logger.error(f"خطا در پاسخ سازنده بازی: {e}")
            unlock_game(game_id)  # حل مشکل 5: باز کردن قفل
            return
        
        # بررسی موجودی کاربر دوم
        opponent_balance = get_user_balance(query.from_user.id)
        if opponent_balance < game_data['amount']:
            try:
                await query.answer(f"❌ موجودی شما کافی نیست! نیاز: ${game_data['amount']:.2f}", show_alert=True)
            except Exception as e:
                logger.error(f"خطا در پاسخ موجودی ناکافی: {e}")
            unlock_game(game_id)  # حل مشکل 5: باز کردن قفل
            return
        
        # بررسی موجودی سازنده بازی
        creator_balance = get_user_balance(game_data['creator_id'])
        if creator_balance < game_data['amount']:
            try:
                await query.answer("❌ موجودی سازنده بازی کافی نیست! بازی لغو شد.", show_alert=True)
            except Exception as e:
                logger.error(f"خطا در پاسخ موجودی سازنده: {e}")
            
            # لغو بازی به دلیل کمبود موجودی سازنده
            cancel_game(game_id)
            
            try:
                await query.edit_message_caption(
                    caption=f"❌ بازی لغو شد!\n\nعلت: موجودی ناکافی سازنده بازی\n🆔 شناسه بازی: {game_id}",
                    reply_markup=None
                )
            except:
                try:
                    await query.edit_message_text(
                        f"❌ بازی لغو شد!\n\nعلت: موجودی ناکافی سازنده بازی\n🆔 شناسه بازی: {game_id}",
                        reply_markup=None
                    )
                except Exception as e:
                    logger.error(f"خطا در ویرایش پیام لغو بازی: {e}")
            
            if game_id in active_games:
                del active_games[game_id]
            return
        
        # شروع تراکنش مالی
        conn = get_db_connection()
        cur = conn.cursor()
        
        try:
            # حل مشکل 4: ترتیب صحیح عملیات مالی
            # کسر از سازنده
            cur.execute("UPDATE users SET balance = balance - ? WHERE chat_id = ? AND balance >= ?", 
                       (game_data['amount'], game_data['creator_id'], game_data['amount']))
            if cur.rowcount == 0:
                raise Exception("کسر از سازنده ناموفق")
            
            # کسر از حریف
            cur.execute("UPDATE users SET balance = balance - ? WHERE chat_id = ? AND balance >= ?", 
                       (game_data['amount'], query.from_user.id, game_data['amount']))
            if cur.rowcount == 0:
                raise Exception("کسر از حریف ناموفق")
            
            # انتخاب تصادفی برنده
            players = [game_data['creator_id'], query.from_user.id]
            winner_id = random.choice(players)
            
            total_pot = game_data['amount'] * 2
            fee = total_pot * GAME_FEE_PERCENTAGE
            prize = total_pot - fee
            
            # افزایش موجودی برنده
            if winner_id == game_data['creator_id']:
                cur.execute("UPDATE users SET balance = balance + ? WHERE chat_id = ?", 
                           (prize, game_data['creator_id']))
            else:
                cur.execute("UPDATE users SET balance = balance + ? WHERE chat_id = ?", 
                           (prize, query.from_user.id))
            
            # ذخیره ترازها
            cur.execute("SELECT balance FROM users WHERE chat_id = ?", (game_data['creator_id'],))
            creator_balance_after = cur.fetchone()['balance']
            
            cur.execute("SELECT balance FROM users WHERE chat_id = ?", (query.from_user.id,))
            opponent_balance_after = cur.fetchone()['balance']
            
            creator_balance_before = creator_balance_after + game_data['amount'] - (prize if winner_id == game_data['creator_id'] else 0)
            opponent_balance_before = opponent_balance_after + game_data['amount'] - (prize if winner_id == query.from_user.id else 0)
            
            # تکمیل بازی در دیتابیس
            cur.execute("""
                UPDATE games 
                SET opponent_id = ?, winner_id = ?, status = 'completed',
                    creator_balance_before = ?, opponent_balance_before = ?,
                    creator_balance_after = ?, opponent_balance_after = ?,
                    fee = ?, ended_at = CURRENT_TIMESTAMP
                WHERE game_id = ?
            """, (query.from_user.id, winner_id, creator_balance_before, opponent_balance_before,
                  creator_balance_after, opponent_balance_after, fee, game_id))
            
            conn.commit()
            
            # دریافت اطلاعات کاربران برای نمایش
            game_info = active_games.get(game_id, {})
            creator_name = game_info.get('creator_name', 'کاربر')
            opponent_name = query.from_user.first_name
            
            if winner_id == game_data['creator_id']:
                winner_name = creator_name
                loser_name = opponent_name
            else:
                winner_name = opponent_name
                loser_name = creator_name
            
            result_photo_id = get_game_photo('result')
            result_caption = (
                f"◈ ━━━ Betdo ━━━ ◈\n"
                f"𝐕𝐈𝐏 | نتیجه بازی : تکمیل شده ✅\n"
                f"𝐕𝐈𝐏 | برنده : {winner_name}\n"
                f"𝐕𝐈𝐏 | بازنده : {loser_name}\n"
                f"𝐕𝐈𝐏 | جایزه: ${prize:.2f}\n"
                f"𝐕𝐈𝐏 | مالیات: ${fee:.2f}\n"
                f"◈ ━━━ Betdo ━━━ ◈"
            )
            
            # ویرایش پیام بازی
            try:
                if result_photo_id:
                    await query.edit_message_media(
                        media=InputMediaPhoto(
                            media=result_photo_id,
                            caption=result_caption
                        ),
                        reply_markup=None
                    )
                else:
                    await query.edit_message_caption(
                        caption=result_caption,
                        reply_markup=None
                    )
            except:
                try:
                    await query.edit_message_text(
                        result_caption,
                        reply_markup=None
                    )
                except Exception as e:
                    logger.error(f"خطا در ویرایش متن بازی: {e}")
            
            # ارسال پیام به برنده
            try:
                winner_balance = get_user_balance(winner_id)
                await context.bot.send_message(
                    chat_id=winner_id,
                    text=f"🎉 تبریک! شما برنده بازی شدید!\n\n"
                         f"🆔 شناسه بازی: {game_id}\n"
                         f"💰 مبلغ جایزه: ${prize:.2f}\n"
                         f"💰 موجودی جدید: ${winner_balance:.2f}"
                )
            except Exception as e:
                logger.error(f"خطا در ارسال پیام به برنده: {e}")
            
            # ارسال پیام به بازنده
            try:
                loser_id = game_data['creator_id'] if winner_id == query.from_user.id else query.from_user.id
                loser_balance = get_user_balance(loser_id)
                await context.bot.send_message(
                    chat_id=loser_id,
                    text=f"😔 متأسفانه شما در این بازی برنده نشدید.\n\n"
                         f"🆔 شناسه بازی: {game_id}\n"
                         f"💰 مبلغ از دست رفته: ${game_data['amount']:.2f}\n"
                         f"💰 موجودی جدید: ${loser_balance:.2f}\n\n"
                         f"💪 در بازی بعدی شانس خود را امتحان کنید!"
                )
            except Exception as e:
                logger.error(f"خطا در ارسال پیام به بازنده: {e}")
            
            # حذف از active_games
            if game_id in active_games:
                del active_games[game_id]
                
            logger.info(f"بازی {game_id} تکمیل شد. برنده: {winner_id}")
            
        except Exception as e:
            conn.rollback()
            logger.error(f"خطا در پردازش بازی {game_id}: {e}")
            try:
                await query.answer("❌ خطا در پردازش بازی! لطفاً با پشتیبانی تماس بگیرید.", show_alert=True)
            except Exception as e2:
                logger.error(f"خطا در پاسخ خطا: {e2}")
            
            # حل مشکل 5: بازگرداندن بازی به وضعیت pending در صورت خطا
            unlock_game(game_id)
            
        finally:
            conn.close()
            
    except Exception as e:
        logger.error(f"خطای کلی در handle_join_game برای بازی {game_id}: {e}")
        # حل مشکل 5: اطمینان از باز شدن قفل در صورت خطا
        unlock_game(game_id)

async def handle_cancel_game(query, context: ContextTypes.DEFAULT_TYPE, data: str):
    """مدیریت لغو بازی"""
    try:
        parts = data.split(":")
        game_id = parts[1]
        creator_id = int(parts[2]) if len(parts) > 2 else None
    except:
        try:
            await query.edit_message_text("❌ خطا در دریافت اطلاعات بازی!")
        except Exception as e:
            logger.error(f"خطا در ویرایش پیام خطا: {e}")
        return
    
    if query.from_user.id != creator_id:
        try:
            await query.answer("❌ فقط سازنده بازی می‌تواند آن را لغو کند!", show_alert=True)
        except Exception as e:
            logger.error(f"خطا در پاسخ عدم دسترسی: {e}")
        return
    
    # لغو بازی در دیتابیس
    cancel_game(game_id)
    
    cancel_message = (
        f"❌ بازی لغو شد!\n\n"
        f"🆔 شناسه بازی: {game_id}\n"
        f"👤 سازنده: {query.from_user.first_name}\n"
        f"💰 مبلغ: {active_games.get(game_id, {}).get('amount', 0):.2f} دلار\n\n"
        f"✅ بازی با موفقیت لغو شد."
    )
    
    try:
        await query.edit_message_caption(
            caption=cancel_message,
            reply_markup=None
        )
    except:
        try:
            await query.edit_message_text(
                cancel_message,
                reply_markup=None
            )
        except Exception as e:
            logger.error(f"خطا در ویرایش متن لغو بازی: {e}")
    
    # حذف بازی از لیست بازی‌های فعال
    if game_id in active_games:
        del active_games[game_id]

async def show_game_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """نمایش آمار بازی‌های کاربر"""
    chat_id = update.effective_chat.id
    
    if is_user_banned(chat_id):
        try:
            await update.message.reply_text("🚫 حساب کاربری شما مسدود شده است.")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام بن: {e}")
        return
    
    created_games, won_games, participated_games, total_won_amount = get_user_game_stats(chat_id)
    
    stats_text = (
        f"📊 آمار بازی‌های شما 📊\n\n"
        f"🎮 بازی‌های ایجاد شده: {created_games}\n"
        f"🏆 بازی‌های برده شده: {won_games}\n"
        f"👥 بازی‌های شرکت کرده: {participated_games}\n"
        f"💰 مجموع جوایز برده شده: ${total_won_amount:.2f}\n\n"
        f"📌 نحوه شروع بازی در گروه:\n"
        f"بازی 0.1 (مثال برای بازی با مبلغ 0.1 دلار)\n\n"
        f"💰 محدوده مبلغ:\n"
        f"• حداقل: ${MIN_GAME_AMOUNT}\n"
        f"• حداکثر: ${MAX_GAME_AMOUNT}\n\n"
        f"📊 کارمزد: {GAME_FEE_PERCENTAGE * 100}%\n"
        f"🎲 نحوه انتخاب برنده: تصادفی"
    )
    
    try:
        await update.message.reply_text(
            stats_text,
            reply_markup=get_main_keyboard(chat_id)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال آمار بازی: {e}")

# ===== کیبوردها =====

def get_main_keyboard(chat_id):
    buttons = [
        [KeyboardButton("💰 موجودی حساب"), KeyboardButton("💳 افزایش موجودی")],
        [KeyboardButton("💸 برداشت موجودی"), KeyboardButton("💸 انتقال موجودی")],
        [KeyboardButton("🎮 آمار بازی‌ها"), KeyboardButton("👥 زیرمجموعه‌گیری")],
        [KeyboardButton("📜 قوانین"), KeyboardButton("ℹ️ راهنما")],
        [KeyboardButton("📞 پشتیبانی")]
    ]
    if chat_id in ADMIN_CHAT_IDS:
        buttons.append([KeyboardButton("🛠️ پنل ادمین")])
    return ReplyKeyboardMarkup(buttons, resize_keyboard=True)

# کیبورد ادمین
admin_keyboard = ReplyKeyboardMarkup([
    [KeyboardButton("📊 آمار کاربران"), KeyboardButton("📢 پیام همگانی")],
    [KeyboardButton("👤 مدیریت کاربران"), KeyboardButton("💰 مدیریت مالی")],
    [KeyboardButton("📜 مدیریت قوانین"), KeyboardButton("ℹ️ مدیریت راهنما")],
    [KeyboardButton("🔗 مدیریت عضویت اجباری"), KeyboardButton("🎮 مدیریت بازی‌ها")],
    [KeyboardButton("🖼 مدیریت عکس بازی"), KeyboardButton("❌ لغو همه بازی‌های انتظار")],
    [KeyboardButton("🔙 بازگشت به منوی اصلی")]
], resize_keyboard=True)

# کیبورد مدیریت عکس بازی
photo_management_keyboard = ReplyKeyboardMarkup([
    [KeyboardButton("🖼 تنظیم عکس شروع بازی"), KeyboardButton("🖼 تنظیم عکس نتیجه بازی")],
    [KeyboardButton("👀 مشاهده عکس‌های فعلی"), KeyboardButton("🔙 بازگشت به پنل ادمین")]
], resize_keyboard=True)

# کیبورد مدیریت بازی‌ها
game_management_keyboard = ReplyKeyboardMarkup([
    [KeyboardButton("📊 آمار بازی‌ها"), KeyboardButton("🗑 پاک کردن بازی‌های قدیمی")],
    [KeyboardButton("❌ لغو همه بازی‌های انتظار"), KeyboardButton("🔙 بازگشت به پنل ادمین")]
], resize_keyboard=True)

# کیبورد مدیریت کاربران
user_management_keyboard = ReplyKeyboardMarkup([
    [KeyboardButton("🚫 بن کاربر"), KeyboardButton("✅ آن بن کاربر")],
    [KeyboardButton("🔙 بازگشت به پنل ادمین")]
], resize_keyboard=True)

# کیبورد مدیریت مالی
financial_management_keyboard = ReplyKeyboardMarkup([
    [KeyboardButton("➕ افزایش موجودی کاربر"), KeyboardButton("➖ کاهش موجودی کاربر")],
    [KeyboardButton("📋 درخواست‌های برداشت"), KeyboardButton("🔙 بازگشت به پنل ادمین")]
], resize_keyboard=True)

# کیبورد مدیریت قوانین
rules_management_keyboard = ReplyKeyboardMarkup([
    [KeyboardButton("✏️ ویرایش قوانین"), KeyboardButton("👀 مشاهده قوانین فعلی")],
    [KeyboardButton("🔙 بازگشت به پنل ادمین")]
], resize_keyboard=True)

# کیبورد مدیریت راهنما
help_management_keyboard = ReplyKeyboardMarkup([
    [KeyboardButton("✏️ ویرایش راهنما"), KeyboardButton("👀 مشاهده راهنمای فعلی")],
    [KeyboardButton("🔙 بازگشت به پنل ادمین")]
], resize_keyboard=True)

# کیبورد مدیریت عضویت اجباری
forced_join_management_keyboard = ReplyKeyboardMarkup([
    [KeyboardButton("➕ اضافه کردن چنل/گروه"), KeyboardButton("🗑 حذف کردن چنل/گروه")],
    [KeyboardButton("📋 لیست چنل/گروه‌ها"), KeyboardButton("🔙 بازگشت به پنل ادمین")]
], resize_keyboard=True)

# کیبورد انتخاب ارز برای شارژ
crypto_choice_keyboard = ReplyKeyboardMarkup([
    [KeyboardButton("💎 TON"), KeyboardButton("💠 TRON")],
    [KeyboardButton("🔙 بازگشت")]
], resize_keyboard=True)

# کیبورد انتخاب ارز برای برداشت
withdrawal_crypto_choice_keyboard = ReplyKeyboardMarkup([
    [KeyboardButton("💎 برداشت با TON"), KeyboardButton("💠 برداشت با TRON")],
    [KeyboardButton("🔙 بازگشت")]
], resize_keyboard=True)

# ===== توابع ارسال موجودی به چنل =====
async def send_balances_to_channel(context: ContextTypes.DEFAULT_TYPE):
    """ارسال موجودی کاربران به چنل هر 5 ساعت"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT chat_id, balance FROM users WHERE balance > 0 AND is_banned = 0 ORDER BY balance DESC LIMIT 50")
        users = cur.fetchall()
        conn.close()
        
        if not users:
            return
        
        channel_id = "@mog_betdo"
        message = "💰 موجودی کاربران:\n\n"
        
        for user in users:
            message += f"👤 کاربر {user['chat_id']}: ${user['balance']:.2f}\n"
        
        await context.bot.send_message(chat_id=channel_id, text=message)
        
    except Exception as e:
        logger.error(f"خطا در ارسال موجودی به چنل: {e}")

async def cleanup_old_games_job(context: ContextTypes.DEFAULT_TYPE):
    """کار تمیز کردن بازی‌های قدیمی"""
    try:
        cleaned = cleanup_old_pending_games()
        if cleaned > 0:
            logger.info(f"بازی‌های قدیمی تمیز شدند: {cleaned} بازی")
    except Exception as e:
        logger.error(f"خطا در تمیز کردن بازی‌های قدیمی: {e}")

# ===== توابع اصلی =====

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    chat_type = update.effective_chat.type
    
    if chat_type in ['group', 'supergroup']:
        return
    
    if is_user_banned(chat_id):
        try:
            await update.message.reply_text("🚫 حساب کاربری شما مسدود شده است.")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام بن: {e}")
        return
    
    ensure_user(chat_id)
    
    # سیستم زیرمجموعه‌گیری
    args = context.args
    if args and len(args) > 0:
        referral_code = args[0]
        if referral_code.startswith('ref_'):
            referral_code = referral_code[4:]
            
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute("SELECT chat_id FROM users WHERE referral_code=?", (referral_code,))
            row = cur.fetchone()
            
            if row and row['chat_id'] != chat_id:
                referrer_id = row['chat_id']
                success = add_referral(referrer_id, chat_id)
                if success:
                    try:
                        await context.bot.send_message(
                            chat_id=referrer_id,
                            text=f"🎉 کاربر جدید از لینک دعوت شما وارد ربات شد!\n\n"
                                 f"👤 کاربر: {chat_id}\n"
                                 f"💰 پس از اولین شارژ این کاربر، {REFERRAL_BONUS} دلار پاداش دریافت خواهید کرد."
                        )
                    except Exception as e:
                        logger.error(f"خطا در اطلاع به معرف: {e}")
            
            conn.close()
    
    # اضافه کردن 0.1 دلار به کاربران جدید
    balance = get_user_balance(chat_id)
    if balance == 0:
        increase_user_balance(chat_id, 0.1)
        try:
            await update.message.reply_text(
                f"🎁 هدیه خوش آمدگویی!\n\n"
                f"✅ 0.1 دلار به حساب شما اضافه شد.\n"
                f"💰 موجودی جدید: ${get_user_balance(chat_id):.2f}"
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام هدیه: {e}")
    
    # بررسی عضویت اجباری
    forced_chats = get_forced_join_chats()
    if forced_chats:
        is_member, not_joined = await check_all_forced_joins(context, chat_id)
        if not is_member:
            message = "⛔️ برای استفاده از ربات باید در چنل/گروه‌های زیر عضو شوید:\n\n"
            for chat_title, chat_id_forced, chat_type in not_joined:
                if chat_id_forced.startswith('@'):
                    link = f"https://t.me/{chat_id_forced[1:]}"
                else:
                    link = f"https://t.me/c/{chat_id_forced[4:]}" if chat_id_forced.startswith('-100') else f"https://t.me/c/{chat_id_forced}"
                
                message += f"🔹 {chat_title}\n📎 {link}\n\n"
            
            message += "✅ پس از عضویت، روی دکمه بررسی مجدد عضویت کلیک کنید."
            
            keyboard_buttons = []
            for chat_title, chat_id_forced, chat_type in not_joined:
                if chat_id_forced.startswith('@'):
                    link = f"https://t.me/{chat_id_forced[1:]}"
                else:
                    link = f"https://t.me/c/{chat_id_forced[4:]}" if chat_id_forced.startswith('-100') else f"https://t.me/c/{chat_id_forced}"
                
                keyboard_buttons.append([InlineKeyboardButton(f"عضویت در {chat_title}", url=link)])
            
            keyboard_buttons.append([InlineKeyboardButton("✅ بررسی مجدد عضویت", callback_data="check_membership")])
            
            reply_markup = InlineKeyboardMarkup(keyboard_buttons)
            
            try:
                await update.message.reply_text(message, reply_markup=reply_markup)
            except Exception as e:
                logger.error(f"خطا در ارسال پیام عضویت اجباری: {e}")
            return
    
    user_states.pop(chat_id, None)
    
    welcome_text = (
        "🎉 به ربات شرط‌بندی خوش آمدید! 🎉\n\n"
        "💰 سیستم مالی دلاری:\n"
        f"• تمام تراکنش‌ها به دلار انجام می‌شود\n"
        f"• حداقل برداشت: {MIN_WITHDRAWAL} دلار\n\n"
        "🎮 سیستم بازی:\n"
        f"• حداقل مبلغ بازی: {MIN_GAME_AMOUNT} دلار\n"
        f"• کارمزد بازی: {GAME_FEE_PERCENTAGE * 100}%\n"
        "• برای شروع بازی در گروه: بازی 0.1\n\n"
        "💳 روش‌های پرداخت:\n"
        "• TON (Toncoin)\n"
        "• TRON (TRX)\n\n"
        "👥 سیستم زیرمجموعه‌گیری:\n"
        f"• با دعوت هر دوست {REFERRAL_BONUS} دلار پاداش دریافت کنید\n\n"
        "📜 برای مشاهده قوانین روی 📜 قوانین کلیک کنید.\n"
        "ℹ️ برای راهنمایی روی ℹ️ راهنما کلیک کنید.\n"
        "📞 برای پشتیبانی روی 📞 پشتیبانی کلیک کنید."
    )
    
    try:
        await update.message.reply_text(welcome_text, reply_markup=get_main_keyboard(chat_id))
    except Exception as e:
        logger.error(f"خطا در ارسال پیام خوش آمدگویی: {e}")

async def show_balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    balance = get_user_balance(chat_id)
    
    balance_text = (
        f"💰 موجودی حساب شما: ${balance:.2f}\n\n"
        f"💳 برای افزایش موجودی روی 💳 افزایش موجودی کلیک کنید.\n"
        f"💸 برای برداشت موجودی روی 💸 برداشت موجودی کلیک کنید.\n"
        f"💸 برای انتقال موجودی به کاربر دیگر روی 💸 انتقال موجودی کلیک کنید."
    )
    
    try:
        await update.message.reply_text(balance_text, reply_markup=get_main_keyboard(chat_id))
    except Exception as e:
        logger.error(f"خطا در ارسال پیام موجودی: {e}")

async def show_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    
    help_text, last_updated = get_help_text()
    
    message = help_text
    if last_updated:
        message += f"\n\n🕒 آخرین بروزرسانی: {last_updated.split()[0]}"
    
    try:
        await update.message.reply_text(
            message,
            reply_markup=get_main_keyboard(chat_id)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام راهنما: {e}")

async def show_support(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    
    support_text = (
        f"📞 پشتیبانی\n\n"
        f"برای ارتباط با پشتیبانی، لطفاً به ایدی زیر پیام دهید:\n\n"
        f"👤 پشتیبانی: {SUPPORT_USERNAME}\n\n"
        f"✅ نکته: لطفاً آیدی خود ({chat_id}) را در پیام ذکر کنید تا سریع‌تر پاسخ داده شوید."
    )
    
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("📞 ارتباط با پشتیبانی", url=f"https://t.me/{SUPPORT_USERNAME[1:]}")]
    ])
    
    try:
        await update.message.reply_text(
            support_text,
            reply_markup=keyboard
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام پشتیبانی: {e}")

async def charge_account(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    try:
        await update.message.reply_text(
            "💳 افزایش موجودی حساب\n\n"
            "لطفاً ارز مورد نظر برای شارژ را انتخاب کنید:\n\n"
            "💎 TON: پرداخت با Toncoin\n"
            "💠 TRON: پرداخت با TRX",
            reply_markup=crypto_choice_keyboard
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام افزایش موجودی: {e}")

async def handle_crypto_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    text = update.message.text
    
    if text == "🔙 بازگشت":
        user_states.pop(chat_id, None)
        try:
            await update.message.reply_text("🔙 به منوی اصلی بازگشتید.", reply_markup=get_main_keyboard(chat_id))
        except Exception as e:
            logger.error(f"خطا در ارسال پیام بازگشت: {e}")
        return
    
    if text == "💎 TON":
        wallet = TON_WALLET
        crypto_name = "TON"
    elif text == "💠 TRON":
        wallet = TRON_WALLET
        crypto_name = "TRON"
    else:
        try:
            await update.message.reply_text("❌ لطفاً از گزینه‌ها انتخاب کنید:", reply_markup=crypto_choice_keyboard)
        except Exception as e:
            logger.error(f"خطا در ارسال پیام انتخاب ارز: {e}")
        return
    
    user_states[chat_id] = "awaiting_crypto_hash"
    context.user_data['crypto_type'] = crypto_name
    
    text = (
        f"🌍 پرداخت با {crypto_name}\n\n"
        f"💰 برای شارژ حساب به آدرس زیر واریز کنید:\n\n"
        f"🔗 آدرس کیف‌پول:\n{wallet}\n\n"
        "📝 مراحل شارژ:\n"
        "1. مبلغ مورد نظر را به آدرس بالا واریز کنید\n"
        "2. پس از انجام تراکنش، هش تراکنش (Transaction Hash) را ارسال کنید\n"
        "3. پس از تأیید ادمین، موجودی شما به دلار شارژ می‌شود\n\n"
        "⏳ زمان تأیید: معمولاً کمتر از 2 ساعت\n"
        "💡 توجه: ابتدا تراکنش را انجام دهید، سپس هش را ارسال کنید."
    )
    
    try:
        await update.message.reply_text(
            text,
            reply_markup=ReplyKeyboardMarkup([[KeyboardButton("🔙 بازگشت")]], resize_keyboard=True),
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام آدرس کیف پول: {e}")

async def handle_crypto_hash(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    tx_hash = (update.message.text or "").strip()
    
    if tx_hash == "🔙 بازگشت":
        user_states.pop(chat_id, None)
        try:
            await update.message.reply_text("🔙 به منوی اصلی بازگشتید.", reply_markup=get_main_keyboard(chat_id))
        except Exception as e:
            logger.error(f"خطا در ارسال پیام بازگشت: {e}")
        return
    
    if not tx_hash or len(tx_hash) < 10:
        try:
            await update.message.reply_text("❌ هش تراکنش نامعتبر است. لطفاً هش تراکنش را با دقت وارد کنید.")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام هش نامعتبر: {e}")
        return

    crypto_type = context.user_data.get('crypto_type', 'Unknown')
    pending_crypto_hash[chat_id] = (tx_hash, crypto_type)
    user_states.pop(chat_id, None)

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ تایید تراکنش", callback_data=f"approve_crypto:{chat_id}")],
        [InlineKeyboardButton("❌ رد تراکنش", callback_data=f"reject_crypto:{chat_id}")]
    ])
    
    msg = f"💸 درخواست شارژ ارزی جدید\n\n👤 کاربر: {chat_id}\n💰 ارز: {crypto_type}\n🔗 هش تراکنش:\n{tx_hash}"
    
    try:
        for admin_id in ADMIN_CHAT_IDS:
            await context.bot.send_message(
                chat_id=admin_id, 
                text=msg, 
                reply_markup=kb
            )
    except Exception as e:
        logger.error(f"خطا در ارسال به ادمین: {e}")

    try:
        await update.message.reply_text(
            "✅ هش تراکنش شما دریافت شد و برای بررسی به ادمین ارسال گردید.\n\n"
            "⏳ لطفاً منتظر تأیید ادمین باشید.", 
            reply_markup=get_main_keyboard(chat_id)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام تأیید دریافت: {e}")

async def handle_crypto_callback(query, context: ContextTypes.DEFAULT_TYPE, data: str):
    if data.startswith("approve_crypto:"):
        try:
            target_user = int(data.split(":")[1])
        except Exception:
            try:
                await query.message.reply_text("❌ داده نامعتبر.")
            except Exception as e:
                logger.error(f"خطا در ارسال پیام داده نامعتبر: {e}")
            return
        
        try:
            await query.edit_message_reply_markup(reply_markup=None)
            await query.message.reply_text("✅ تراکنش تأیید شد. لطفاً مبلغ معادل دلاری تراکنش را وارد کنید:")
        except Exception as e:
            logger.error(f"خطا در ویرایش پیام تأیید: {e}")
        
        pending_crypto_topup[query.from_user.id] = target_user
        return

    if data.startswith("reject_crypto:"):
        try:
            target_user = int(data.split(":")[1])
        except Exception:
            try:
                await query.message.reply_text("❌ داده نامعتبر.")
            except Exception as e:
                logger.error(f"خطا در ارسال پیام داده نامعتبر: {e}")
            return
        
        try:
            await query.edit_message_reply_markup(reply_markup=None)
            await query.message.reply_text(f"❌ تراکنش کاربر {target_user} رد شد.")
        except Exception as e:
            logger.error(f"خطا در ویرایش پیام رد: {e}")
        
        try:
            await context.bot.send_message(
                chat_id=target_user, 
                text="❌ تراکنش شما توسط ادمین رد شد. لطفاً مجدداً بررسی و ارسال کنید."
            )
        except Exception:
            logger.error("اعلام رد تراکنش به کاربر ناموفق بود")
        return

async def handle_crypto_amount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    admin_id = update.effective_chat.id
    if admin_id not in pending_crypto_topup:
        return False
    
    target_user = pending_crypto_topup.pop(admin_id)
    amt_text = update.message.text.replace(",", "").strip()
    
    try:
        amount = float(amt_text)
        if amount <= 0:
            try:
                await update.message.reply_text("❌ مبلغ باید بزرگتر از صفر باشد.")
            except Exception as e:
                logger.error(f"خطا در ارسال پیام مبلغ صفر: {e}")
            return True
    except:
        try:
            await update.message.reply_text("❌ مبلغ نامعتبر است. لطفاً عدد وارد کنید.")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام مبلغ نامعتبر: {e}")
        return True
    
    ensure_user(target_user)
    increase_user_balance(target_user, amount)
    
    pay_referral_bonus(target_user)
    
    try:
        await context.bot.send_message(
            chat_id=target_user, 
            text=f"💰 تراکنش شما تأیید شد!\n\nمبلغ: ${amount:.2f}\nموجودی شما با موفقیت افزایش یافت ✅"
        )
    except Exception:
        logger.error("اعلام شارژ موفق به کاربر ناموفق بود")
    
    try:
        await update.message.reply_text(f"✅ حساب کاربر {target_user} به میزان ${amount:.2f} شارژ شد.")
    except Exception as e:
        logger.error(f"خطا در ارسال پیام شارژ موفق: {e}")
    return True

async def start_withdrawal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    balance = get_user_balance(chat_id)
    
    if balance < MIN_WITHDRAWAL:
        try:
            await update.message.reply_text(
                f"❌ موجودی شما برای برداشت کافی نیست!\n\n"
                f"💰 موجودی شما: ${balance:.2f}\n"
                f"💸 حداقل برداشت: ${MIN_WITHDRAWAL:.2f}\n\n"
                f"💳 لطفاً ابتدا حساب خود را شارژ کنید.",
                reply_markup=get_main_keyboard(chat_id)
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام موجودی ناکافی برداشت: {e}")
        return
    
    try:
        await update.message.reply_text(
            "💸 برداشت موجودی\n\n"
            "لطفاً ارز مورد نظر برای برداشت را انتخاب کنید:",
            reply_markup=withdrawal_crypto_choice_keyboard
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام برداشت: {e}")

async def handle_withdrawal_crypto_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    text = update.message.text
    
    if text == "🔙 بازگشت":
        try:
            await update.message.reply_text("🔙 به منوی اصلی بازگشتید.", reply_markup=get_main_keyboard(chat_id))
        except Exception as e:
            logger.error(f"خطا در ارسال پیام بازگشت: {e}")
        return
    
    if "TON" in text:
        crypto_type = "TON"
    elif "TRON" in text:
        crypto_type = "TRON"
    else:
        try:
            await update.message.reply_text("❌ لطفاً از گزینه‌ها انتخاب کنید:", reply_markup=withdrawal_crypto_choice_keyboard)
        except Exception as e:
            logger.error(f"خطا در ارسال پیام انتخاب ارز برداشت: {e}")
        return
    
    context.user_data['withdrawal_crypto'] = crypto_type
    user_states[chat_id] = "awaiting_withdrawal_amount"
    
    balance = get_user_balance(chat_id)
    try:
        await update.message.reply_text(
            f"💸 برداشت با {crypto_type}\n\n"
            f"💰 موجودی شما: ${balance:.2f}\n"
            f"💸 حداقل برداشت: ${MIN_WITHDRAWAL:.2f}\n\n"
            f"💳 لطفاً مبلغ مورد نظر برای برداشت را وارد کنید (دلار):",
            reply_markup=ReplyKeyboardMarkup([[KeyboardButton("🔙 بازگشت")]], resize_keyboard=True)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام مبلغ برداشت: {e}")

async def handle_withdrawal_amount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    text = update.message.text
    
    if text == "🔙 بازگشت":
        user_states.pop(chat_id, None)
        await start_withdrawal(update, context)
        return
    
    try:
        amount = float(text.replace(",", ""))
        if amount <= 0:
            try:
                await update.message.reply_text("❌ مبلغ باید بزرگتر از صفر باشد:")
            except Exception as e:
                logger.error(f"خطا در ارسال پیام مبلغ صفر: {e}")
            return
    except:
        try:
            await update.message.reply_text("❌ لطفاً عدد معتبر وارد کنید:")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام عدد نامعتبر: {e}")
        return
    
    balance = get_user_balance(chat_id)
    
    if amount < MIN_WITHDRAWAL:
        try:
            await update.message.reply_text(
                f"❌ مبلغ برداشت باید حداقل ${MIN_WITHDRAWAL:.2f} باشد!\n\n"
                f"💸 لطفاً مجدداً مبلغ وارد کنید:"
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام حداقل برداشت: {e}")
        return
    
    if amount > balance:
        try:
            await update.message.reply_text(
                f"❌ موجودی شما کافی نیست!\n"
                f"💰 موجودی: ${balance:.2f}\n"
                f"💸 مبلغ درخواستی: ${amount:.2f}\n\n"
                f"💳 لطفاً مبلغ کمتری وارد کنید:"
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام موجودی ناکافی برداشت: {e}")
        return
    
    context.user_data['withdrawal_amount'] = amount
    user_states[chat_id] = "awaiting_wallet_address"
    
    crypto_type = context.user_data.get('withdrawal_crypto', 'TON')
    
    try:
        await update.message.reply_text(
            f"💰 مبلغ برداشت: ${amount:.2f}\n"
            f"💰 ارز: {crypto_type}\n\n"
            f"🔗 لطفاً آدرس کیف‌پول {crypto_type} خود را ارسال کنید:",
            reply_markup=ReplyKeyboardMarkup([[KeyboardButton("🔙 بازگشت")]], resize_keyboard=True)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام آدرس کیف پول برداشت: {e}")

async def handle_wallet_address(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    wallet_address = update.message.text
    
    if wallet_address == "🔙 بازگشت":
        user_states.pop(chat_id, None)
        await start_withdrawal(update, context)
        return
    
    amount = context.user_data.get('withdrawal_amount')
    crypto_type = context.user_data.get('withdrawal_crypto')
    
    if not amount or not crypto_type:
        try:
            await update.message.reply_text("❌ خطا در دریافت اطلاعات. لطفاً مجدداً شروع کنید.")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام خطای اطلاعات: {e}")
        user_states.pop(chat_id, None)
        return
    
    success, message = decrease_user_balance(chat_id, amount)
    if not success:
        try:
            await update.message.reply_text(f"❌ {message}", reply_markup=get_main_keyboard(chat_id))
        except Exception as e:
            logger.error(f"خطا در ارسال پیام خطای کسر: {e}")
        user_states.pop(chat_id, None)
        return
    
    withdrawal_id = create_withdrawal(chat_id, amount, crypto_type, wallet_address)
    
    try:
        await update.message.reply_text(
            f"✅ درخواست برداشت شما ثبت شد!\n\n"
            f"🆔 شماره درخواست: #{withdrawal_id}\n"
            f"💰 مبلغ: ${amount:.2f}\n"
            f"💰 ارز: {crypto_type}\n"
            f"🔗 آدرس: {wallet_address}\n\n"
            f"⏳ درخواست شما در صف پردازش قرار گرفت.\n"
            f"💰 موجودی جدید: ${get_user_balance(chat_id):.2f}\n\n"
            f"📞 لطفاً منتظر تأیید ادمین باشید.",
            reply_markup=get_main_keyboard(chat_id)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام ثبت برداشت: {e}")
    
    await notify_admin_new_withdrawal(context, chat_id, withdrawal_id, amount, crypto_type, wallet_address)
    
    user_states.pop(chat_id, None)
    context.user_data.pop('withdrawal_amount', None)
    context.user_data.pop('withdrawal_crypto', None)

async def notify_admin_new_withdrawal(context: ContextTypes.DEFAULT_TYPE, user_chat_id: int, withdrawal_id: int, amount: float, crypto_type: str, wallet_address: str):
    try:
        notification = (
            "💸 درخواست برداشت جدید 💸\n\n"
            f"🆔 شماره درخواست: #{withdrawal_id}\n"
            f"👤 کاربر: {user_chat_id}\n"
            f"💰 مبلغ: ${amount:.2f}\n"
            f"💰 ارز: {crypto_type}\n"
            f"🔗 آدرس: {wallet_address}\n\n"
            f"🕒 زمان: {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        )
        
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ تسویه شد", callback_data=f"complete_withdrawal:{withdrawal_id}")],
            [InlineKeyboardButton("❌ رد درخواست", callback_data=f"reject_withdrawal:{withdrawal_id}")]
        ])
        
        for admin_id in ADMIN_CHAT_IDS:
            await context.bot.send_message(
                chat_id=admin_id,
                text=notification,
                reply_markup=kb
            )
        
    except Exception as e:
        logger.error(f"خطا در اطلاع به ادمین: {e}")

# ===== سیستم انتقال موجودی بین کاربران =====

async def start_transfer_balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    balance = get_user_balance(chat_id)
    
    if balance <= 0:
        try:
            await update.message.reply_text(
                f"❌ موجودی شما برای انتقال کافی نیست!\n\n"
                f"💰 موجودی شما: ${balance:.2f}\n\n"
                f"💳 لطفاً ابتدا حساب خود را شارژ کنید.",
                reply_markup=get_main_keyboard(chat_id)
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام موجودی ناکافی انتقال: {e}")
        return
    
    user_states[chat_id] = "awaiting_transfer_user_id"
    
    try:
        await update.message.reply_text(
            "💸 انتقال موجودی به کاربر دیگر\n\n"
            "لطفاً آیدی عددی کاربر مقصد را وارد کنید:\n\n"
            "📝 نحوه دریافت آیدی:\n"
            "1. از کاربر مقصد بخواهید به ربات @userinfobot پیام دهد\n"
            "2. عددی که ربات به او می‌دهد را برای شما ارسال کند\n"
            "3. آن عدد را اینجا وارد کنید\n\n"
            "💡 نکته: آیدی عددی کاربر مانند: 123456789",
            reply_markup=ReplyKeyboardMarkup([[KeyboardButton("🔙 بازگشت")]], resize_keyboard=True)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام انتقال: {e}")

async def handle_transfer_user_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    text = update.message.text
    
    if text == "🔙 بازگشت":
        user_states.pop(chat_id, None)
        try:
            await update.message.reply_text("🔙 به منوی اصلی بازگشتید.", reply_markup=get_main_keyboard(chat_id))
        except Exception as e:
            logger.error(f"خطا در ارسال پیام بازگشت: {e}")
        return
    
    if not text.isdigit():
        try:
            await update.message.reply_text("❌ آیدی باید عدد باشد. لطفاً مجدداً وارد کنید:")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام آیدی غیرعددی: {e}")
        return
    
    target_user_id = int(text)
    
    if target_user_id == chat_id:
        try:
            await update.message.reply_text("❌ نمی‌توانید موجودی را به خودتان انتقال دهید! لطفاً آیدی کاربر دیگری وارد کنید:")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام انتقال به خود: {e}")
        return
    
    target_balance = get_user_balance(target_user_id)
    
    context.user_data['transfer_target_id'] = target_user_id
    user_states[chat_id] = "awaiting_transfer_amount"
    
    sender_balance = get_user_balance(chat_id)
    
    try:
        await update.message.reply_text(
            f"👤 کاربر مقصد: {target_user_id}\n"
            f"💰 موجودی فعلی کاربر مقصد: ${target_balance:.2f}\n"
            f"💰 موجودی شما: ${sender_balance:.2f}\n\n"
            f"💸 لطفاً مبلغ مورد نظر برای انتقال را وارد کنید (دلار):",
            reply_markup=ReplyKeyboardMarkup([[KeyboardButton("🔙 بازگشت")]], resize_keyboard=True)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام اطلاعات انتقال: {e}")

async def handle_transfer_amount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    text = update.message.text
    
    if text == "🔙 بازگشت":
        user_states.pop(chat_id, None)
        context.user_data.pop('transfer_target_id', None)
        await start_transfer_balance(update, context)
        return
    
    try:
        amount = float(text.replace(",", ""))
        if amount <= 0:
            try:
                await update.message.reply_text("❌ مبلغ باید بزرگتر از صفر باشد. لطفاً مجدداً وارد کنید:")
            except Exception as e:
                logger.error(f"خطا در ارسال پیام مبلغ صفر: {e}")
            return
    except:
        try:
            await update.message.reply_text("❌ مبلغ باید عدد باشد. لطفاً مجدداً وارد کنید:")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام عدد نامعتبر: {e}")
        return
    
    sender_balance = get_user_balance(chat_id)
    if amount > sender_balance:
        try:
            await update.message.reply_text(
                f"❌ موجودی شما کافی نیست!\n"
                f"💰 موجودی شما: ${sender_balance:.2f}\n"
                f"💸 مبلغ درخواستی: ${amount:.2f}\n\n"
                f"لطفاً مبلغ کمتری وارد کنید:"
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام موجودی ناکافی: {e}")
        return
    
    target_user_id = context.user_data.get('transfer_target_id')
    if not target_user_id:
        try:
            await update.message.reply_text("❌ خطا در دریافت اطلاعات کاربر مقصد. لطفاً مجدداً شروع کنید.")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام خطای اطلاعات: {e}")
        user_states.pop(chat_id, None)
        return
    
    success, message = decrease_user_balance(chat_id, amount)
    if not success:
        try:
            await update.message.reply_text(f"❌ خطا در کسر موجودی: {message}")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام خطای کسر: {e}")
        user_states.pop(chat_id, None)
        context.user_data.pop('transfer_target_id', None)
        return
    
    increase_user_balance(target_user_id, amount)
    
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("INSERT INTO transfers (sender_id, receiver_id, amount) VALUES (?, ?, ?)", 
                (chat_id, target_user_id, amount))
    conn.commit()
    conn.close()
    
    new_sender_balance = get_user_balance(chat_id)
    try:
        await update.message.reply_text(
            f"✅ انتقال موجودی با موفقیت انجام شد!\n\n"
            f"👤 به کاربر: {target_user_id}\n"
            f"💰 مبلغ انتقال: ${amount:.2f}\n"
            f"💰 موجودی جدید شما: ${new_sender_balance:.2f}\n\n"
            f"📊 تراکنش شما ثبت گردید.",
            reply_markup=get_main_keyboard(chat_id)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام انتقال موفق: {e}")
    
    try:
        new_receiver_balance = get_user_balance(target_user_id)
        await context.bot.send_message(
            chat_id=target_user_id,
            text=f"💰 شما دریافت کننده انتقال موجودی هستید!\n\n"
                 f"👤 از کاربر: {chat_id}\n"
                 f"💰 مبلغ دریافت شده: ${amount:.2f}\n"
                 f"💰 موجودی جدید شما: ${new_receiver_balance:.2f}\n\n"
                 f"✅ این مبلغ به حساب شما واریز شد."
        )
    except Exception as e:
        logger.error(f"خطا در اطلاع به کاربر گیرنده: {e}")
    
    user_states.pop(chat_id, None)
    context.user_data.pop('transfer_target_id', None)

async def show_referral_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    ensure_user(chat_id)
    
    referral_code = ensure_referral_code(chat_id)
    referral_link = f"https://t.me/{BOT_USERNAME[1:]}?start=ref_{referral_code}"
    
    total_referrals, paid_referrals, total_bonus = get_referral_stats(chat_id)
    
    message = (
        "👥 سیستم زیرمجموعه‌گیری\n\n"
        f"🔗 لینک اختصاصی شما:\n{referral_link}\n\n"
        f"📊 آمار شما:\n"
        f"• 👥 کل زیرمجموعه‌ها: {total_referrals} نفر\n"
        f"• 💰 زیرمجموعه‌های فعال: {paid_referrals} نفر\n"
        f"• 💸 کل پاداش‌های دریافت شده: ${total_bonus:.2f}\n\n"
        "💸 شرایط پاداش:\n"
        f"• با هر زیرمجموعه جدید، {REFERRAL_BONUS} دلار پاداش دریافت می‌کنید\n"
        "• زیرمجموعه‌ها باید از لینک اختصاصی شما استفاده کنند\n"
        "• پاداش پس از اولین شارژ زیرمجموعه واریز می‌شود\n\n"
        "📣 لینک خود را با دوستانتان به اشتراک بگذارید و پاداش دریافت کنید!"
    )
    
    share_keyboard = ReplyKeyboardMarkup([
        [KeyboardButton("📤 اشتراک‌گذاری لینک")],
        [KeyboardButton("🔙 بازگشت")]
    ], resize_keyboard=True)
    
    try:
        await update.message.reply_text(
            message,
            reply_markup=share_keyboard
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام زیرمجموعه: {e}")

async def share_referral_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    referral_code = ensure_referral_code(chat_id)
    referral_link = f"https://t.me/{BOT_USERNAME[1:]}?start=ref_{referral_code}"
    
    share_text = (
        "🎰 ربات شرط بندی حرفه‌ای\n\n"
        "💰 امکان شرط بندی با ضرایب عالی\n"
        "💸 پرداخت سریع و مطمئن\n\n"
        f"🔗 برای عضویت روی لینک زیر کلیک کنید:\n{referral_link}\n\n"
        f"👥 با عضویت از این لینک، {REFERRAL_BONUS} دلار پاداش دریافت کنید!"
    )
    
    try:
        await update.message.reply_text(
            "📤 برای اشتراک‌گذاری لینک دعوت خود، متن زیر را کپی کرده و برای دوستانتان ارسال کنید:\n\n"
            f"{share_text}\n\n"
            "✅ همچنین می‌توانید لینک را مستقیماً به اشتراک بگذارید:",
            reply_markup=get_main_keyboard(chat_id)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام اشتراک: {e}")
    
    try:
        await update.message.reply_text(
            f"🔗 لینک مستقیم:\n{referral_link}"
        )
    except Exception as e:
        logger.error(f"خطا در ارسال لینک مستقیم: {e}")

async def show_rules(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    rules_text, last_updated = get_rules()
    
    message = rules_text
    if last_updated:
        message += f"\n\n🕒 آخرین بروزرسانی: {last_updated.split()[0]}"
    
    try:
        await update.message.reply_text(
            message,
            reply_markup=get_main_keyboard(chat_id)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام قوانین: {e}")

# ===== پنل ادمین =====

async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        try:
            await update.message.reply_text("❌ دسترسی denied!")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام دسترسی ادمین: {e}")
        return
    
    try:
        await update.message.reply_text("🛠️ پنل ادمین", reply_markup=admin_keyboard)
    except Exception as e:
        logger.error(f"خطا در ارسال پیام پنل ادمین: {e}")

async def show_user_stats_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    total_users, banned_users, today_users, active_users = get_user_stats_admin()
    
    stats_text = (
        f"📊 آمار کاربران\n\n"
        f"👥 کل کاربران: {total_users}\n"
        f"✅ کاربران فعال: {active_users}\n"
        f"🚫 کاربران بن شده: {banned_users}\n"
        f"📈 کاربران 24 ساعت گذشته: {today_users}"
    )
    
    try:
        await update.message.reply_text(stats_text, reply_markup=admin_keyboard)
    except Exception as e:
        logger.error(f"خطا در ارسال آمار کاربران: {e}")

async def start_broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    user_states[chat_id] = "awaiting_broadcast_message"
    
    try:
        await update.message.reply_text(
            "📢 ارسال پیام همگانی\n\n"
            "💬 لطفاً متن پیامی که می‌خواهید برای تمام کاربران ارسال شود را وارد کنید:",
            reply_markup=ReplyKeyboardMarkup([[KeyboardButton("🔙 بازگشت به پنل ادمین")]], resize_keyboard=True)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام ارسال همگانی: {e}")

async def handle_broadcast_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    message_text = update.message.text
    
    if message_text == "🔙 بازگشت به پنل ادمین":
        user_states.pop(chat_id, None)
        await admin_panel(update, context)
        return
    
    users = get_all_users()
    total_users = len(users)
    successful_sends = 0
    failed_sends = 0
    
    try:
        await update.message.reply_text(
            f"📢 شروع ارسال پیام همگانی...\n👥 تعداد کاربران: {total_users} نفر"
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام شروع همگانی: {e}")
    
    for i, user_chat_id in enumerate(users, 1):
        try:
            await context.bot.send_message(
                chat_id=user_chat_id,
                text=f"📢 پیام همگانی:\n\n{message_text}"
            )
            successful_sends += 1
            
            if i % 50 == 0:
                try:
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=f"📊 پیشرفت ارسال: {i}/{total_users} کاربر"
                    )
                except Exception as e:
                    logger.error(f"خطا در ارسال پیام پیشرفت: {e}")
                    
        except Exception as e:
            failed_sends += 1
            logger.error(f"خطا در ارسال به کاربر {user_chat_id}: {e}")
    
    report_text = (
        f"✅ ارسال پیام همگانی تکمیل شد!\n\n"
        f"📊 گزارش نهایی:\n"
        f"👥 کل کاربران: {total_users}\n"
        f"✅ ارسال موفق: {successful_sends}\n"
        f"❌ ارسال ناموفق: {failed_sends}"
    )
    
    try:
        await update.message.reply_text(report_text, reply_markup=admin_keyboard)
    except Exception as e:
        logger.error(f"خطا در ارسال گزارش همگانی: {e}")
    user_states.pop(chat_id, None)

async def user_management_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    try:
        await update.message.reply_text(
            "👤 مدیریت کاربران\nلطفاً گزینه مورد نظر را انتخاب کنید:",
            reply_markup=user_management_keyboard
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام مدیریت کاربران: {e}")

async def start_ban_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    user_states[chat_id] = "awaiting_ban_user_id"
    
    try:
        await update.message.reply_text(
            "🚫 بن کاربر\n\nلطفاً آیدی عددی کاربر را ارسال کنید:",
            reply_markup=ReplyKeyboardMarkup([[KeyboardButton("🔙 بازگشت به مدیریت کاربران")]], resize_keyboard=True)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام بن کاربر: {e}")

async def handle_ban_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    text = update.message.text
    
    if text == "🔙 بازگشت به مدیریت کاربران":
        user_states.pop(chat_id, None)
        await user_management_panel(update, context)
        return
    
    if not text.isdigit():
        try:
            await update.message.reply_text("❌ آیدی کاربر باید عدد باشد. لطفاً مجدداً وارد کنید:")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام آیدی غیرعددی: {e}")
        return
    
    target_user_id = int(text)
    
    success = ban_user(target_user_id)
    if success:
        try:
            await context.bot.send_message(
                chat_id=target_user_id,
                text="🚫 حساب کاربری شما مسدود شده است.\n\nبرای اطلاعات بیشتر با پشتیبانی تماس بگیرید."
            )
        except Exception as e:
            logger.error(f"خطا در اطلاع به کاربر: {e}")
        
        try:
            await update.message.reply_text(
                f"✅ کاربر با آیدی {target_user_id} با موفقیت بن شد.",
                reply_markup=user_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام بن موفق: {e}")
    else:
        try:
            await update.message.reply_text(
                "❌ خطا در بن کردن کاربر!",
                reply_markup=user_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام بن ناموفق: {e}")
    
    user_states.pop(chat_id, None)

async def start_unban_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    user_states[chat_id] = "awaiting_unban_user_id"
    
    try:
        await update.message.reply_text(
            "✅ آن بن کاربر\n\nلطفاً آیدی عددی کاربر را ارسال کنید:",
            reply_markup=ReplyKeyboardMarkup([[KeyboardButton("🔙 بازگشت به مدیریت کاربران")]], resize_keyboard=True)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام آن بن: {e}")

async def handle_unban_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    text = update.message.text
    
    if text == "🔙 بازگشت به مدیریت کاربران":
        user_states.pop(chat_id, None)
        await user_management_panel(update, context)
        return
    
    if not text.isdigit():
        try:
            await update.message.reply_text("❌ آیدی کاربر باید عدد باشد. لطفاً مجدداً وارد کنید:")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام آیدی غیرعددی: {e}")
        return
    
    target_user_id = int(text)
    
    success = unban_user(target_user_id)
    if success:
        try:
            await context.bot.send_message(
                chat_id=target_user_id,
                text="✅ حساب کاربری شما آزاد شده است.\n\nاکنون می‌توانید از ربات استفاده کنید."
            )
        except Exception as e:
            logger.error(f"خطا در اطلاع به کاربر: {e}")

        try:
            await update.message.reply_text(
                f"✅ کاربر با آیدی {target_user_id} با موفقیت آن بن شد.",
                reply_markup=user_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام آن بن موفق: {e}")
    else:
        try:
            await update.message.reply_text(
                "❌ خطا در آن بن کردن کاربر!",
                reply_markup=user_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام آن بن ناموفق: {e}")
    
    user_states.pop(chat_id, None)

async def financial_management_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    try:
        await update.message.reply_text(
            "💰 مدیریت مالی\nلطفاً گزینه مورد نظر را انتخاب کنید:",
            reply_markup=financial_management_keyboard
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام مدیریت مالی: {e}")

async def show_pending_withdrawals_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    withdrawals = get_pending_withdrawals()
    
    if not withdrawals:
        try:
            await update.message.reply_text("📭 هیچ درخواست برداشت pendingی وجود ندارد.", reply_markup=financial_management_keyboard)
        except Exception as e:
            logger.error(f"خطا در ارسال پیام برداشت‌های خالی: {e}")
        return
    
    for withdrawal in withdrawals:
        withdrawal_id, user_id, amount, crypto_type, wallet_address, created_at = withdrawal
        
        withdrawal_info = (
            f"💸 درخواست برداشت #{withdrawal_id}\n\n"
            f"👤 کاربر: {user_id}\n"
            f"💰 مبلغ: ${amount:.2f}\n"
            f"💰 ارز: {crypto_type}\n"
            f"🔗 آدرس: {wallet_address}\n"
            f"🕒 زمان: {created_at[:16]}\n"
            f"📊 وضعیت: ⏳ pending"
        )
        
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ تسویه شد", callback_data=f"complete_withdrawal:{withdrawal_id}")],
            [InlineKeyboardButton("❌ رد درخواست", callback_data=f"reject_withdrawal:{withdrawal_id}")]
        ])
        
        try:
            await context.bot.send_message(
                chat_id=chat_id,
                text=withdrawal_info,
                reply_markup=kb
            )
        except Exception as e:
            logger.error(f"خطا در ارسال اطلاعات برداشت: {e}")

async def start_increase_balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    user_states[chat_id] = "awaiting_increase_balance_user_id"
    
    try:
        await update.message.reply_text(
            "➕ افزایش موجودی کاربر\n\nلطفاً آیدی عددی کاربر را ارسال کنید:",
            reply_markup=ReplyKeyboardMarkup([[KeyboardButton("🔙 بازگشت به پنل ادمین")]], resize_keyboard=True)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام افزایش موجودی: {e}")

async def handle_increase_balance_user_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    text = update.message.text
    
    if text == "🔙 بازگشت به پنل ادمین":
        user_states.pop(chat_id, None)
        await financial_management_panel(update, context)
        return
    
    if not text.isdigit():
        try:
            await update.message.reply_text("❌ آیدی کاربر باید عدد باشد. لطفاً مجدداً وارد کنید:")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام آیدی غیرعددی: {e}")
        return
    
    target_user_id = int(text)
    
    current_balance = get_user_balance(target_user_id)
    context.user_data['increase_balance_user_id'] = target_user_id
    user_states[chat_id] = "awaiting_increase_balance_amount"
    
    try:
        await update.message.reply_text(
            f"👤 کاربر: {target_user_id}\n💰 موجودی فعلی: ${current_balance:.2f}\n\n💸 لطفاً مبلغی که می‌خواهید به موجودی کاربر اضافه کنید را وارد کنید (دلار):"
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام اطلاعات کاربر: {e}")

async def handle_increase_balance_amount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    text = update.message.text
    
    if text == "🔙 بازگشت به پنل ادمین":
        user_states.pop(chat_id, None)
        context.user_data.pop('increase_balance_user_id', None)
        await financial_management_panel(update, context)
        return
    
    try:
        amount = float(text.replace(",", ""))
        if amount <= 0:
            try:
                await update.message.reply_text("❌ مبلغ باید بزرگتر از صفر باشد. لطفاً مجدداً وارد کنید:")
            except Exception as e:
                logger.error(f"خطا در ارسال پیام مبلغ صفر: {e}")
            return
    except:
        try:
            await update.message.reply_text("❌ مبلغ باید عدد باشد. لطفاً مجدداً وارد کنید:")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام عدد نامعتبر: {e}")
        return
    
    target_user_id = context.user_data.get('increase_balance_user_id')
    
    if not target_user_id:
        try:
            await update.message.reply_text("❌ خطا در دریافت اطلاعات کاربر. لطفاً مجدداً شروع کنید.")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام خطای اطلاعات: {e}")
        user_states.pop(chat_id, None)
        return
    
    success = increase_user_balance(target_user_id, amount)
    
    if success:
        try:
            await context.bot.send_message(
                chat_id=target_user_id,
                text=f"💰 موجودی شما افزایش یافت.\n\nمبلغ: ${amount:.2f}\nموجودی جدید: ${get_user_balance(target_user_id):.2f}"
            )
        except Exception:
            pass
        
        try:
            await update.message.reply_text(
                f"✅ موجودی کاربر {target_user_id} به میزان ${amount:.2f} افزایش یافت.",
                reply_markup=financial_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام افزایش موفق: {e}")
    else:
        try:
            await update.message.reply_text(
                f"❌ خطا در افزایش موجودی کاربر!",
                reply_markup=financial_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام افزایش ناموفق: {e}")
    
    user_states.pop(chat_id, None)
    context.user_data.pop('increase_balance_user_id', None)

async def start_decrease_balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    user_states[chat_id] = "awaiting_decrease_balance_user_id"
    
    try:
        await update.message.reply_text(
            "➖ کاهش موجودی کاربر\n\nلطفاً آیدی عددی کاربر را ارسال کنید:",
            reply_markup=ReplyKeyboardMarkup([[KeyboardButton("🔙 بازگشت به پنل ادمین")]], resize_keyboard=True)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام کاهش موجودی: {e}")

async def handle_decrease_balance_user_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    text = update.message.text
    
    if text == "🔙 بازگشت به پنل ادمین":
        user_states.pop(chat_id, None)
        await financial_management_panel(update, context)
        return
    
    if not text.isdigit():
        try:
            await update.message.reply_text("❌ آیدی کاربر باید عدد باشد. لطفاً مجدداً وارد کنید:")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام آیدی غیرعددی: {e}")
        return
    
    target_user_id = int(text)
    
    current_balance = get_user_balance(target_user_id)
    context.user_data['decrease_balance_user_id'] = target_user_id
    user_states[chat_id] = "awaiting_decrease_balance_amount"
    
    try:
        await update.message.reply_text(
            f"👤 کاربر: {target_user_id}\n💰 موجودی فعلی: ${current_balance:.2f}\n\n💸 لطفاً مبلغی که می‌خواهید از موجودی کاربر کم کنید را وارد کنید (دلار):"
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام اطلاعات کاربر: {e}")

async def handle_decrease_balance_amount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    text = update.message.text
    
    if text == "🔙 بازگشت به پنل ادمین":
        user_states.pop(chat_id, None)
        context.user_data.pop('decrease_balance_user_id', None)
        await financial_management_panel(update, context)
        return
    
    try:
        amount = float(text.replace(",", ""))
        if amount <= 0:
            try:
                await update.message.reply_text("❌ مبلغ باید بزرگتر از صفر باشد. لطفاً مجدداً وارد کنید:")
            except Exception as e:
                logger.error(f"خطا در ارسال پیام مبلغ صفر: {e}")
            return
    except:
        try:
            await update.message.reply_text("❌ مبلغ باید عدد باشد. لطفاً مجدداً وارد کنید:")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام عدد نامعتبر: {e}")
        return
    
    target_user_id = context.user_data.get('decrease_balance_user_id')
    
    if not target_user_id:
        try:
            await update.message.reply_text("❌ خطا در دریافت اطلاعات کاربر. لطفاً مجدداً شروع کنید.")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام خطای اطلاعات: {e}")
        user_states.pop(chat_id, None)
        return
    
    success, message = decrease_user_balance(target_user_id, amount)
    
    if success:
        try:
            await context.bot.send_message(
                chat_id=target_user_id,
                text=f"💰 موجودی شما کاهش یافت.\n\nمبلغ: ${amount:.2f}\nموجودی جدید: ${get_user_balance(target_user_id):.2f}"
            )
        except Exception:
            pass
        
        try:
            await update.message.reply_text(
                f"✅ موجودی کاربر {target_user_id} به میزان ${amount:.2f} کاهش یافت.",
                reply_markup=financial_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام کاهش موفق: {e}")
    else:
        try:
            await update.message.reply_text(
                f"❌ خطا در کاهش موجودی کاربر: {message}",
                reply_markup=financial_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام کاهش ناموفق: {e}")
    
    user_states.pop(chat_id, None)
    context.user_data.pop('decrease_balance_user_id', None)

async def rules_management_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    try:
        await update.message.reply_text(
            "📜 مدیریت قوانین\nلطفاً گزینه مورد نظر را انتخاب کنید:",
            reply_markup=rules_management_keyboard
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام مدیریت قوانین: {e}")

async def show_current_rules_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    rules_text, last_updated = get_rules()
    preview_text = f"📜 پیش‌نمایش قوانین فعلی:\n\n{rules_text}"
    if last_updated:
        preview_text += f"\n\n🕒 آخرین بروزرسانی: {last_updated.split()[0]}"
    
    try:
        await update.message.reply_text(
            preview_text[:4000],
            reply_markup=rules_management_keyboard
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیش‌نمایش قوانین: {e}")

async def start_edit_rules(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    user_states[chat_id] = "awaiting_new_rules"
    current_rules, _ = get_rules()
    
    try:
        await update.message.reply_text(
            "✏️ ویرایش قوانین\n\n"
            "💬 لطفاً متن جدید قوانین را ارسال کنید:\n\n"
            "📝 نکات:\n"
            "• قوانین باید کامل و شفاف باشند\n\n"
            "🔸 متن فعلی:\n" + current_rules[:500] + "...",
            reply_markup=ReplyKeyboardMarkup([[KeyboardButton("🔙 بازگشت به پنل ادمین")]], resize_keyboard=True)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام ویرایش قوانین: {e}")

async def handle_new_rules(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    text = update.message.text
    
    if text == "🔙 بازگشت به پنل ادمین":
        user_states.pop(chat_id, None)
        await rules_management_panel(update, context)
        return
        
    success = update_rules(text)
    if success:
        try:
            await update.message.reply_text(
                "✅ قوانین با موفقیت بروزرسانی شد!",
                reply_markup=rules_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام بروزرسانی قوانین: {e}")
    else:
        try:
            await update.message.reply_text(
                "❌ خطا در بروزرسانی قوانین!",
                reply_markup=rules_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام خطای بروزرسانی قوانین: {e}")
    
    user_states.pop(chat_id, None)

async def help_management_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    try:
        await update.message.reply_text(
            "ℹ️ مدیریت راهنما\nلطفاً گزینه مورد نظر را انتخاب کنید:",
            reply_markup=help_management_keyboard
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام مدیریت راهنما: {e}")

async def show_current_help_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    help_text, last_updated = get_help_text()
    preview_text = f"ℹ️ پیش‌نمایش راهنمای فعلی:\n\n{help_text}"
    if last_updated:
        preview_text += f"\n\n🕒 آخرین بروزرسانی: {last_updated.split()[0]}"
    
    try:
        await update.message.reply_text(
            preview_text[:4000],
            reply_markup=help_management_keyboard
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیش‌نمایش راهنما: {e}")

async def start_edit_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    user_states[chat_id] = "awaiting_new_help"
    current_help, _ = get_help_text()
    
    try:
        await update.message.reply_text(
            "✏️ ویرایش راهنما\n\n"
            "💬 لطفاً متن جدید راهنما را ارسال کنید:\n\n"
            "📝 نکات:\n"
            "• راهنما باید کامل و شفاف باشد\n\n"
            "🔸 متن فعلی:\n" + current_help[:500] + "...",
            reply_markup=ReplyKeyboardMarkup([[KeyboardButton("🔙 بازگشت به پنل ادمین")]], resize_keyboard=True)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام ویرایش راهنما: {e}")

async def handle_new_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    text = update.message.text
    
    if text == "🔙 بازگشت به پنل ادمین":
        user_states.pop(chat_id, None)
        await help_management_panel(update, context)
        return
        
    success = update_help_text(text)
    if success:
        try:
            await update.message.reply_text(
                "✅ راهنما با موفقیت بروزرسانی شد!",
                reply_markup=help_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام بروزرسانی راهنما: {e}")
    else:
        try:
            await update.message.reply_text(
                "❌ خطا در بروزرسانی راهنما!",
                reply_markup=help_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام خطای بروزرسانی راهنما: {e}")
    
    user_states.pop(chat_id, None)

async def forced_join_management_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    forced_chats = get_forced_join_chats()
    stats_text = f"📊 مدیریت عضویت اجباری\n\n🔗 تعداد چنل/گروه‌ها: {len(forced_chats)}\n\n"
    
    if forced_chats:
        stats_text += "📋 لیست فعلی:\n"
        for i, (chat_id_forced, chat_title, chat_type) in enumerate(forced_chats, 1):
            stats_text += f"{i}. {chat_title} ({chat_type})\n"
    
    try:
        await update.message.reply_text(
            stats_text,
            reply_markup=forced_join_management_keyboard
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام مدیریت عضویت اجباری: {e}")
    
async def start_add_forced_join(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    user_states[chat_id] = "awaiting_forced_join_chat_id"
    
    try:
        await update.message.reply_text(
            "➕ اضافه کردن چنل/گروه اجباری\n\n"
            "لطفاً آیدی چنل یا گروه را ارسال کنید:",
            reply_markup=ReplyKeyboardMarkup([[KeyboardButton("🔙 بازگشت به پنل ادمین")]], resize_keyboard=True)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام اضافه کردن چنل: {e}")

async def handle_forced_join_chat_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    text = update.message.text
    
    if text == "🔙 بازگشت به پنل ادمین":
        user_states.pop(chat_id, None)
        await forced_join_management_panel(update, context)
        return
    
    context.user_data['forced_join_chat_id'] = text
    user_states[chat_id] = "awaiting_forced_join_chat_type"
    
    try:
        await update.message.reply_text(
            "🎯 لطفاً نوع چت را انتخاب کنید:",
            reply_markup=ReplyKeyboardMarkup([
                [KeyboardButton("چنل"), KeyboardButton("گروه")],
                [KeyboardButton("🔙 بازگشت به پنل ادمین")]
            ], resize_keyboard=True)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام نوع چت: {e}")

async def handle_forced_join_chat_type(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    text = update.message.text
    
    if text == "🔙 بازگشت به پنل ادمین":
        user_states.pop(chat_id, None)
        context.user_data.pop('forced_join_chat_id', None)
        await forced_join_management_panel(update, context)
        return
    
    if text not in ["چنل", "گروه"]:
        try:
            await update.message.reply_text("❌ لطفاً از گزینه‌های معتبر انتخاب کنید:")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام انتخاب نوع: {e}")
        return
    
    forced_chat_id = context.user_data.get('forced_join_chat_id')
    if not forced_chat_id:
        try:
            await update.message.reply_text("❌ خطا در دریافت آیدی چت. لطفاً مجدداً شروع کنید.")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام خطای آیدی: {e}")
        user_states.pop(chat_id, None)
        return
    
    chat_type = "channel" if text == "چنل" else "group"
    
    existing_chat = get_forced_join_chat(forced_chat_id)
    if existing_chat:
        try:
            await update.message.reply_text(
                f"❌ این چنل/گروه قبلاً اضافه شده است!\n\n"
                f"📌 عنوان: {existing_chat[1]}",
                reply_markup=forced_join_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام چنل تکراری: {e}")
        user_states.pop(chat_id, None)
        context.user_data.pop('forced_join_chat_id', None)
        return
    
    success = add_forced_join_chat(forced_chat_id, "بدون عنوان", chat_type)
    if success:
        try:
            await update.message.reply_text(
                f"✅ چنل/گروه با موفقیت اضافه شد.\n\n"
                f"🔗 آیدی: {forced_chat_id}\n"
                f"🎯 نوع: {text}",
                reply_markup=forced_join_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام اضافه موفق: {e}")
    else:
        try:
            await update.message.reply_text(
                "❌ خطا در اضافه کردن چنل/گروه!",
                
                reply_markup=forced_join_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام اضافه ناموفق: {e}")
    
    user_states.pop(chat_id, None)
    context.user_data.pop('forced_join_chat_id', None)

async def start_remove_forced_join(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    user_states[chat_id] = "awaiting_remove_forced_join_chat_id"
    
    forced_chats = get_forced_join_chats()
    if not forced_chats:
        try:
            await update.message.reply_text(
                "📭 هیچ چنل/گروهی برای حذف کردن وجود ندارد.",
                reply_markup=forced_join_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام چنل‌های خالی: {e}")
        user_states.pop(chat_id, None)
        return
    
    message = "🗑 حذف چنل/گروه اجباری\n\n"
    message += "لیست چنل/گروه‌های اجباری:\n\n"
    for i, (chat_id_forced, chat_title, chat_type) in enumerate(forced_chats, 1):
        message += f"{i}. {chat_title} ({chat_type})\n   آیدی: {chat_id_forced}\n\n"
    
    message += "لطفاً آیدی چنل/گروهی که می‌خواهید حذف کنید را ارسال کنید:"
    
    try:
        await update.message.reply_text(
            message,
            reply_markup=ReplyKeyboardMarkup([[KeyboardButton("🔙 بازگشت به پنل ادمین")]], resize_keyboard=True)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام حذف چنل: {e}")

async def handle_remove_forced_join_chat_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    text = update.message.text
    
    if text == "🔙 بازگشت به پنل ادمین":
        user_states.pop(chat_id, None)
        await forced_join_management_panel(update, context)
        return
    
    forced_chats = get_forced_join_chats()
    found = False
    for chat in forced_chats:
        if chat[0] == text:
            found = True
            break
    
    if not found:
        try:
            await update.message.reply_text(
                "❌ چنل/گروهی با این آیدی یافت نشد. لطفاً آیدی را دقیق وارد کنید:"
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام چنل یافت نشد: {e}")
        return
    
    success = remove_forced_join_chat(text)
    if success:
        try:
            await update.message.reply_text(
                f"✅ چنل/گروه با آیدی {text} با موفقیت حذف شد.",
                reply_markup=forced_join_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام حذف موفق: {e}")
    else:
        try:
            await update.message.reply_text(
                "❌ خطا در حذف چنل/گروه!",
                reply_markup=forced_join_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام حذف ناموفق: {e}")
    
    user_states.pop(chat_id, None)

async def show_forced_join_chats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    forced_chats = get_forced_join_chats()
    
    if not forced_chats:
        try:
            await update.message.reply_text(
                "📭 هیچ چنل/گروه اجباری تنظیم نشده است.",
                reply_markup=forced_join_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام چنل‌های خالی: {e}")
        return
    
    message = "📋 لیست چنل/گروه‌های اجباری\n\n"
    for i, (chat_id_forced, chat_title, chat_type) in enumerate(forced_chats, 1):
        message += f"{i}. {chat_title} ({chat_type})\n   آیدی: {chat_id_forced}\n\n"
    
    try:
        await update.message.reply_text(
            message,
            reply_markup=forced_join_management_keyboard
        )
    except Exception as e:
        logger.error(f"خطا در ارسال لیست چنل‌ها: {e}")

# ===== مدیریت عکس بازی =====

async def photo_management_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    try:
        await update.message.reply_text(
            "🖼 مدیریت عکس بازی\n\n"
            "📸 در این بخش می‌توانید عکس‌های بازی را مدیریت کنید:\n\n"
            "• عکس شروع بازی: عکسی که هنگام ایجاد بازی نمایش داده می‌شود\n"
            "• عکس نتیجه بازی: عکسی که پس از اتمام بازی نمایش داده می‌شود\n\n"
            "لطفاً گزینه مورد نظر را انتخاب کنید:",
            reply_markup=photo_management_keyboard
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام مدیریت عکس: {e}")

async def start_set_start_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    user_states[chat_id] = "awaiting_start_photo"
    
    try:
        await update.message.reply_text(
            "🖼 تنظیم عکس شروع بازی\n\n"
            "📸 لطفاً عکس مورد نظر برای شروع بازی را ارسال کنید:\n\n"
            "⚠️ توجه:\n"
            "• عکس باید در فرمت JPG یا PNG باشد\n"
            "• سایز مناسب: 800x400 پیکسل\n"
            "• عکس باید مرتبط با موضوع بازی باشد",
            reply_markup=ReplyKeyboardMarkup([[KeyboardButton("🔙 بازگشت به مدیریت عکس")]], resize_keyboard=True)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام تنظیم عکس شروع: {e}")

async def start_set_result_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    user_states[chat_id] = "awaiting_result_photo"
    
    try:
        await update.message.reply_text(
            "🖼 تنظیم عکس نتیجه بازی\n\n"
            "📸 لطفاً عکس مورد نظر برای نتیجه بازی را ارسال کنید:\n\n"
            "⚠️ توجه:\n"
            "• عکس باید در فرمت JPG یا PNG باشد\n"
            "• سایز مناسب: 800x400 پیکسل\n"
            "• عکس باید مرتبط با موضوع بازی باشد",
            reply_markup=ReplyKeyboardMarkup([[KeyboardButton("🔙 بازگشت به مدیریت عکس")]], resize_keyboard=True)
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام تنظیم عکس نتیجه: {e}")

async def handle_start_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    if update.message.text == "🔙 بازگشت به مدیریت عکس":
        user_states.pop(chat_id, None)
        await photo_management_panel(update, context)
        return
    
    if not update.message.photo:
        try:
            await update.message.reply_text("❌ لطفاً یک عکس ارسال کنید:")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام عکس نامعتبر: {e}")
        return
    
    photo = update.message.photo[-1]
    file_id = photo.file_id
    file_unique_id = photo.file_unique_id
    
    success = update_game_photo('start', file_id, file_unique_id)
    
    if success:
        try:
            await update.message.reply_text(
                "✅ عکس شروع بازی با موفقیت ذخیره شد!\n\n"
                "📸 از این پس، بازی‌های جدید با این عکس نمایش داده می‌شوند.",
                reply_markup=photo_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام ذخیره عکس شروع: {e}")
    else:
        try:
            await update.message.reply_text(
                "❌ خطا در ذخیره عکس!",
                reply_markup=photo_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام خطای ذخیره عکس: {e}")
    
    user_states.pop(chat_id, None)

async def handle_result_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    if update.message.text == "🔙 بازگشت به مدیریت عکس":
        user_states.pop(chat_id, None)
        await photo_management_panel(update, context)
        return
    
    if not update.message.photo:
        try:
            await update.message.reply_text("❌ لطفاً یک عکس ارسال کنید:")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام عکس نامعتبر: {e}")
        return
    
    photo = update.message.photo[-1]
    file_id = photo.file_id
    file_unique_id = photo.file_unique_id
    
    success = update_game_photo('result', file_id, file_unique_id)
    
    if success:
        try:
            await update.message.reply_text(
                "✅ عکس نتیجه بازی با موفقیت ذخیره شد!\n\n"
                "📸 از این پس، نتایج بازی‌ها با این عکس نمایش داده می‌شوند.",
                reply_markup=photo_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام ذخیره عکس نتیجه: {e}")
    else:
        try:
            await update.message.reply_text(
                "❌ خطا در ذخیره عکس!",
                reply_markup=photo_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام خطای ذخیره عکس: {e}")
    
    user_states.pop(chat_id, None)

async def show_current_photos(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    start_photo_id = get_game_photo('start')
    result_photo_id = get_game_photo('result')
    
    message = "👀 عکس‌های فعلی بازی\n\n"
    
    if start_photo_id:
        message += "🖼 عکس شروع بازی: ✅ تنظیم شده\n"
        try:
            await context.bot.send_photo(
                chat_id=chat_id,
                photo=start_photo_id,
                caption="📸 عکس فعلی شروع بازی"
            )
        except Exception as e:
            message += f"⚠️ خطا در نمایش عکس شروع: {str(e)[:100]}\n"
    else:
        message += "🖼 عکس شروع بازی: ❌ تنظیم نشده\n"
    
    if result_photo_id:
        message += "\n🖼 عکس نتیجه بازی: ✅ تنظیم شده\n"
        try:
            await context.bot.send_photo(
                chat_id=chat_id,
                photo=result_photo_id,
                caption="📸 عکس فعلی نتیجه بازی"
            )
        except Exception as e:
            message += f"⚠️ خطا در نمایش عکس نتیجه: {str(e)[:100]}\n"
    else:
        message += "\n🖼 عکس نتیجه بازی: ❌ تنظیم نشده\n"
    
    if not start_photo_id and not result_photo_id:
        message += "\n⚠️ هشدار: هیچ عکسی تنظیم شده است. بازی‌ها به صورت متنی نمایش داده می‌شوند."
    
    try:
        await update.message.reply_text(
            message,
            reply_markup=photo_management_keyboard
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام عکس‌های فعلی: {e}")

# ===== مدیریت بازی‌ها =====

async def game_management_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    conn = get_db_connection()
    cur = conn.cursor()
    
    cur.execute("SELECT COUNT(*) FROM games")
    total_games = cur.fetchone()[0]
    
    cur.execute("SELECT COUNT(*) FROM games WHERE status = 'completed'")
    completed_games = cur.fetchone()[0]
    
    cur.execute("SELECT COUNT(*) FROM games WHERE status = 'pending'")
    pending_games = cur.fetchone()[0]
    
    cur.execute("SELECT SUM(amount * 2 * ?) FROM games WHERE status = 'completed'", (GAME_FEE_PERCENTAGE,))
    total_fee = cur.fetchone()[0] or 0
    
    conn.close()
    
    stats_text = (
        f"🎮 مدیریت بازی‌ها 🎮\n\n"
        f"📊 آمار کلی:\n"
        f"• 🎮 کل بازی‌ها: {total_games}\n"
        f"• ✅ بازی‌های تکمیل شده: {completed_games}\n"
        f"• ⏳ بازی‌های در انتظار: {pending_games}\n"
        f"• 💰 کل کارمزد دریافت شده: ${total_fee:.2f}\n\n"
        f"🎯 بازی‌های فعال: {len(active_games)}\n\n"
        f"💰 تنظیمات بازی:\n"
        f"• حداقل مبلغ: ${MIN_GAME_AMOUNT}\n"
        f"• حداکثر مبلغ: ${MAX_GAME_AMOUNT}\n"
        f"• کارمزد: {GAME_FEE_PERCENTAGE * 100}%\n\n"
        f"🔧 لطفاً گزینه مورد نظر را انتخاب کنید:"
    )
    
    try:
        await update.message.reply_text(
            stats_text,
            reply_markup=game_management_keyboard
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام مدیریت بازی‌ها: {e}")

async def show_game_stats_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    conn = get_db_connection()
    cur = conn.cursor()
    
    cur.execute("""
        SELECT COUNT(*) as total,
               SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) as completed,
               SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) as pending,
               SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) as cancelled,
               SUM(amount) as total_amount,
               SUM(amount * 2 * ?) as total_fee
        FROM games
    """, (GAME_FEE_PERCENTAGE,))
    
    row = cur.fetchone()
    total_games = row[0] or 0
    completed_games = row[1] or 0
    pending_games = row[2] or 0
    cancelled_games = row[3] or 0
    total_amount = row[4] or 0
    total_fee = row[5] or 0
    
    cur.execute("""
        SELECT game_id, creator_id, opponent_id, amount, winner_id, status, created_at
        FROM games
        ORDER BY created_at DESC
        LIMIT 10
    """)
    
    recent_games = cur.fetchall()
    
    conn.close()
    
    stats_text = (
        f"📊 آمار تفصیلی بازی‌ها 📊\n\n"
        f"🎮 آمار کلی:\n"
        f"• کل بازی‌ها: {total_games}\n"
        f"• بازی‌های تکمیل شده: {completed_games}\n"
        f"• بازی‌های در انتظار: {pending_games}\n"
        f"• بازی‌های لغو شده: {cancelled_games}\n"
        f"• کل مبلغ بازی‌ها: ${total_amount:.2f}\n"
        f"• کل کارمزد: ${total_fee:.2f}\n\n"
        f"🔥 بازی‌های فعال: {len(active_games)}\n\n"
        f"🕒 آخرین بازی‌ها:"
    )
    
    if recent_games:
        for i, game in enumerate(recent_games, 1):
            game_id, creator_id, opponent_id, amount, winner_id, status, created_at = game
            
            status_emoji = "✅" if status == "completed" else "⏳" if status == "pending" else "❌"
            status_text = "تکمیل شده" if status == "completed" else "در انتظار" if status == "pending" else "لغو شده"
            
            stats_text += f"\n{i}. {status_emoji} {game_id}\n"
            stats_text += f"   👤 سازنده: {creator_id}\n"
            stats_text += f"   👥 حریف: {opponent_id or 'ندارد'}\n"
            stats_text += f"   💰 مبلغ: ${amount:.2f}\n"
            stats_text += f"   🏆 برنده: {winner_id or 'ندارد'}\n"
            stats_text += f"   📊 وضعیت: {status_text}\n"
            stats_text += f"   🕒 زمان: {created_at[:16]}\n"
    else:
        stats_text += "\n📭 هیچ بازی‌ای ثبت نشده است.\n"
    
    try:
        await update.message.reply_text(
            stats_text,
            reply_markup=game_management_keyboard
        )
    except Exception as e:
        logger.error(f"خطا در ارسال آمار بازی‌ها: {e}")

async def cleanup_old_games_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    cleaned = cleanup_old_pending_games()
    
    try:
        await update.message.reply_text(
            f"🧹 پاکسازی بازی‌های قدیمی\n\n"
            f"✅ تعداد بازی‌های حذف شده: {cleaned}\n\n"
            f"📝 بازی‌های لغو شده قدیمی‌تر از 10 دقیقه حذف شدند.",
            reply_markup=game_management_keyboard
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام پاکسازی بازی‌ها: {e}")

async def cancel_all_pending_games_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """لغو تمام بازی‌های در انتظار توسط ادمین"""
    chat_id = update.effective_chat.id
    if chat_id not in ADMIN_CHAT_IDS:
        return
    
    # شمارش بازی‌های در انتظار
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM games WHERE status = 'pending'")
    pending_count = cur.fetchone()[0]
    
    if pending_count == 0:
        conn.close()
        try:
            await update.message.reply_text(
                "📭 هیچ بازی در انتظاری برای لغو وجود ندارد.",
                reply_markup=game_management_keyboard
            )
        except Exception as e:
            logger.error(f"خطا در ارسال پیام بازی‌های خالی: {e}")
        return
    
    # لغو بازی‌های در انتظار
    cur.execute("UPDATE games SET status = 'cancelled', ended_at = CURRENT_TIMESTAMP WHERE status = 'pending'")
    cancelled_count = cur.rowcount
    conn.commit()
    conn.close()
    
    # پاکسازی active_games
    for game_id in list(active_games.keys()):
        if active_games[game_id]['status'] == 'pending':
            del active_games[game_id]
    
    try:
        await update.message.reply_text(
            f"✅ تمام بازی‌های در انتظار لغو شدند.\n\n"
            f"📊 گزارش:\n"
            f"• بازی‌های یافت شده: {pending_count}\n"
            f"• بازی‌های لغو شده: {cancelled_count}\n\n"
            f"✅ عملیات با موفقیت انجام شد.",
            reply_markup=game_management_keyboard
        )
    except Exception as e:
        logger.error(f"خطا در ارسال پیام لغو همه بازی‌ها: {e}")

# ===== هندلر اصلی پیام‌ها =====

async def handle_private_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """مدیریت پیام‌های خصوصی"""
    chat_id = update.effective_chat.id
    text = update.message.text if update.message.text else ""
    
    if is_user_banned(chat_id):
        try:
            await update.message.reply_text("🚫 حساب کاربری شما مسدود شده است.")
        except Exception as e:
            logger.error(f"خطا در ارسال پیام بن: {e}")
        return
    
    ensure_user(chat_id)
    
    if chat_id in pending_crypto_topup:
        handled = await handle_crypto_amount(update, context)
        if handled:
            return
    
    state = user_states.get(chat_id)
    
    if state == "awaiting_crypto_hash":
        await handle_crypto_hash(update, context)
        return
        
    elif state == "awaiting_withdrawal_amount":
        await handle_withdrawal_amount(update, context)
        return
        
    elif state == "awaiting_wallet_address":
        await handle_wallet_address(update, context)
        return
        
    elif state == "awaiting_broadcast_message":
        await handle_broadcast_message(update, context)
        return
        
    elif state == "awaiting_ban_user_id":
        await handle_ban_user(update, context)
        return
        
    elif state == "awaiting_unban_user_id":
        await handle_unban_user(update, context)
        return
        
    elif state == "awaiting_increase_balance_user_id":
        await handle_increase_balance_user_id(update, context)
        return
        
    elif state == "awaiting_increase_balance_amount":
        await handle_increase_balance_amount(update, context)
        return
        
    elif state == "awaiting_decrease_balance_user_id":
        await handle_decrease_balance_user_id(update, context)
        return
        
    elif state == "awaiting_decrease_balance_amount":
        await handle_decrease_balance_amount(update, context)
        return
        
    elif state == "awaiting_new_rules":
        await handle_new_rules(update, context)
        return
        
    elif state == "awaiting_new_help":
        await handle_new_help(update, context)
        return
        
    elif state == "awaiting_forced_join_chat_id":
        await handle_forced_join_chat_id(update, context)
        return
        
    elif state == "awaiting_forced_join_chat_type":
        await handle_forced_join_chat_type(update, context)
        return
        
    elif state == "awaiting_remove_forced_join_chat_id":
        await handle_remove_forced_join_chat_id(update, context)
        return
    
    elif state == "awaiting_start_photo":
        await handle_start_photo(update, context)
        return
        
    elif state == "awaiting_result_photo":
        await handle_result_photo(update, context)
        return
    
    elif state == "awaiting_transfer_user_id":
        await handle_transfer_user_id(update, context)
        return
        
    elif state == "awaiting_transfer_amount":
        await handle_transfer_amount(update, context)
        return
    
    # دستورات اصلی کاربر
    if text == "💰 موجودی حساب":
        await show_balance(update, context)
        
    elif text == "💳 افزایش موجودی":
        await charge_account(update, context)
        
    elif text in ["💎 TON", "💠 TRON"]:
        await handle_crypto_choice(update, context)
        
    elif text == "💸 برداشت موجودی":
        await start_withdrawal(update, context)
        
    elif text in ["💎 برداشت با TON", "💠 برداشت با TRON"]:
        await handle_withdrawal_crypto_choice(update, context)
        
    elif text == "💸 انتقال موجودی":
        await start_transfer_balance(update, context)
        
    elif text == "🎮 آمار بازی‌ها":
        await show_game_stats(update, context)
        
    elif text == "👥 زیرمجموعه‌گیری":
        await show_referral_menu(update, context)
        
    elif text == "📤 اشتراک‌گذاری لینک":
        await share_referral_link(update, context)
        
    elif text == "📜 قوانین":
        await show_rules(update, context)
        
    elif text == "ℹ️ راهنما":
        await show_help(update, context)
        
    elif text == "📞 پشتیبانی":
        await show_support(update, context)
        
    elif text == "🛠️ پنل ادمین":
        await admin_panel(update, context)
        
    # دستورات ادمین
    elif chat_id in ADMIN_CHAT_IDS and text == "📊 آمار کاربران":
        await show_user_stats_admin(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "📢 پیام همگانی":
        await start_broadcast(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "👤 مدیریت کاربران":
        await user_management_panel(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "💰 مدیریت مالی":
        await financial_management_panel(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "📋 درخواست‌های برداشت":
        await show_pending_withdrawals_admin(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "➕ افزایش موجودی کاربر":
        await start_increase_balance(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "➖ کاهش موجودی کاربر":
        await start_decrease_balance(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "📜 مدیریت قوانین":
        await rules_management_panel(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "👀 مشاهده قوانین فعلی":
        await show_current_rules_admin(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "✏️ ویرایش قوانین":
        await start_edit_rules(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "ℹ️ مدیریت راهنما":
        await help_management_panel(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "👀 مشاهده راهنمای فعلی":
        await show_current_help_admin(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "✏️ ویرایش راهنما":
        await start_edit_help(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "🔗 مدیریت عضویت اجباری":
        await forced_join_management_panel(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "➕ اضافه کردن چنل/گروه":
        await start_add_forced_join(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "🗑 حذف کردن چنل/گروه":
        await start_remove_forced_join(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "📋 لیست چنل/گروه‌ها":
        await show_forced_join_chats(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "🎮 مدیریت بازی‌ها":
        await game_management_panel(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "📊 آمار بازی‌ها":
        await show_game_stats_admin(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "🗑 پاک کردن بازی‌های قدیمی":
        await cleanup_old_games_admin(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "❌ لغو همه بازی‌های انتظار":
        await cancel_all_pending_games_admin(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "🖼 مدیریت عکس بازی":
        await photo_management_panel(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "🖼 تنظیم عکس شروع بازی":
        await start_set_start_photo(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "🖼 تنظیم عکس نتیجه بازی":
        await start_set_result_photo(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "👀 مشاهده عکس‌های فعلی":
        await show_current_photos(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "🚫 بن کاربر":
        await start_ban_user(update, context)
        
    elif chat_id in ADMIN_CHAT_IDS and text == "✅ آن بن کاربر":
        await start_unban_user(update, context)
        
    elif text == "🔙 بازگشت":
        user_states.pop(chat_id, None)
        try:
            await update.message.reply_text("🔙 به منوی اصلی بازگشتید.", reply_markup=get_main_keyboard(chat_id))
        except Exception as e:
            logger.error(f"خطا در ارسال پیام بازگشت: {e}")
        
    elif text == "🔙 بازگشت به پنل ادمین":
        user_states.pop(chat_id, None)
        await admin_panel(update, context)
        
    elif text == "🔙 بازگشت به مدیریت کاربران":
        user_states.pop(chat_id, None)
        await user_management_panel(update, context)
        
    elif text == "🔙 بازگشت به مدیریت عکس":
        user_states.pop(chat_id, None)
        await photo_management_panel(update, context)
    
    elif text == "🔙 بازگشت به مدیریت مالی":
        user_states.pop(chat_id, None)
        await financial_management_panel(update, context)
        
    else:
        try:
            await update.message.reply_text("🎯 لطفاً از گزینه‌های منو استفاده کنید.", reply_markup=get_main_keyboard(chat_id))
        except Exception as e:
            logger.error(f"خطا در ارسال پیام گزینه منو: {e}")

# ===== هندلر کال‌بک‌ها =====

async def handle_check_membership_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        await query.answer()
    except Exception as e:
        logger.error(f"خطا در پاسخ به callback بررسی عضویت: {e}")
        return
    
    chat_id = query.from_user.id
    
    if query.data == "check_membership":
        forced_chats = get_forced_join_chats()
        if forced_chats:
            is_member, not_joined = await check_all_forced_joins(context, chat_id)
            if is_member:
                try:
                    await query.edit_message_text(
                        "✅ تبریک! شما در تمام چنل/گروه‌ها عضو هستید.\n\n"
                        "🎉 اکنون می‌توانید از ربات استفاده کنید.",
                        reply_markup=None
                    )
                except Exception as e:
                    logger.error(f"خطا در ویرایش پیام عضویت تأیید: {e}")
                
                welcome_text = (
                    "🎉 به ربات شرط‌بندی خوش آمدید! 🎉\n\n"
                    "💰 سیستم مالی دلاری:\n"
                    f"• تمام تراکنش‌ها به دلار انجام می‌شود\n"
                    f"• حداقل برداشت: {MIN_WITHDRAWAL} دلار\n\n"
                    "🎮 سیستم بازی:\n"
                    f"• حداقل مبلغ بازی: {MIN_GAME_AMOUNT} دلار\n"
                    f"• کارمزد بازی: {GAME_FEE_PERCENTAGE * 100}%\n"
                    "• برای شروع بازی در گروه: بازی 0.1\n\n"
                    "💳 روش‌های پرداخت:\n"
                    "• TON (Toncoin)\n"
                    "• TRON (TRX)\n\n"
                    "👥 سیستم زیرمجموعه‌گیری:\n"
                    f"• با دعوت هر دوست {REFERRAL_BONUS} دلار پاداش دریافت کنید\n\n"
                    "📜 برای مشاهده قوانین روی 📜 قوانین کلیک کنید.\n"
                    "ℹ️ برای راهنمایی روی ℹ️ راهنما کلیک کنید.\n"
                    "📞 برای پشتیبانی روی 📞 پشتیبانی کلیک کنید."
                )
                
                try:
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=welcome_text,
                        reply_markup=get_main_keyboard(chat_id)
                    )
                except Exception as e:
                    logger.error(f"خطا در ارسال پیام خوش آمدگویی پس از عضویت: {e}")
            else:
                message = "⛔️ هنوز در برخی چنل/گروه‌ها عضو نیستید:\n\n"
                for chat_title, chat_id_forced, chat_type in not_joined:
                    if chat_id_forced.startswith('@'):
                        link = f"https://t.me/{chat_id_forced[1:]}"
                    else:
                        link = f"https://t.me/c/{chat_id_forced[4:]}" if chat_id_forced.startswith('-100') else f"https://t.me/c/{chat_id_forced}"
                    
                    message += f"🔹 {chat_title}\n📎 {link}\n\n"
                
                message += "✅ پس از عضویت، دوباره روی بررسی مجدد عضویت کلیک کنید."
                
                keyboard_buttons = []
                for chat_title, chat_id_forced, chat_type in not_joined:
                    if chat_id_forced.startswith('@'):
                        link = f"https://t.me/{chat_id_forced[1:]}"
                    else:
                        link = f"https://t.me/c/{chat_id_forced[4:]}" if chat_id_forced.startswith('-100') else f"https://t.me/c/{chat_id_forced}"
                    
                    keyboard_buttons.append([InlineKeyboardButton(f"عضویت در {chat_title}", url=link)])
                
                keyboard_buttons.append([InlineKeyboardButton("✅ بررسی مجدد عضویت", callback_data="check_membership")])
                
                reply_markup = InlineKeyboardMarkup(keyboard_buttons)
                
                try:
                    await query.edit_message_text(message, reply_markup=reply_markup)
                except Exception as e:
                    logger.error(f"خطا در ویرایش پیام عضویت اجباری: {e}")

async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        await query.answer()
    except Exception as e:
        logger.error(f"خطا در پاسخ به callback: {e}")
        return
    
    data = query.data
    sender_id = query.from_user.id
    
    if is_user_banned(sender_id):
        return

    if data.startswith("approve_crypto:") or data.startswith("reject_crypto:"):
        await handle_crypto_callback(query, context, data)
        return

    if data.startswith("join_game:") or data.startswith("cancel_game:"):
        await handle_game_callback(update, context)
        return

    if data.startswith("complete_withdrawal:"):
        try:
            withdrawal_id = int(data.split(":")[1])
        except Exception:
            try:
                await query.message.reply_text("❌ داده نامعتبر.")
            except Exception as e:
                logger.error(f"خطا در ارسال پیام داده نامعتبر: {e}")
            return
        
        withdrawal = get_withdrawal_details(withdrawal_id)
        if not withdrawal:
            try:
                await query.message.reply_text("❌ درخواست برداشت یافت نشد.")
            except Exception as e:
                logger.error(f"خطا در ارسال پیام برداشت یافت نشد: {e}")
            return
        
        success = update_withdrawal_status(withdrawal_id, "completed", sender_id)
        if success:
            try:
                await query.edit_message_reply_markup(reply_markup=None)
                await query.message.reply_text(f"✅ درخواست برداشت #{withdrawal_id} با موفقیت پردازش شد.")
            except Exception as e:
                logger.error(f"خطا در ویرایش پیام پردازش برداشت: {e}")
            
            user_chat_id, amount, crypto_type, wallet_address = withdrawal
            
            # ارسال گزارش به چنل @tami_org
            try:
                channel_id = "@tami_org"
                report_message = (
                    f"✅ برداشت تکمیل شد\n\n"
                    f"👤 کاربر: {user_chat_id}\n"
                    f"💰 مبلغ: ${amount:.2f}\n"
                    f"💰 ارز: {crypto_type}\n"
                    f"🔗 آدرس: {wallet_address}\n"
                    f"🆔 شماره درخواست: #{withdrawal_id}\n"
                    f"🕒 زمان: {datetime.now().strftime('%Y-%m-%d %H:%M')}"
                )
                await context.bot.send_message(
                    chat_id=channel_id,
                    text=report_message
                )
            except Exception as e:
                logger.error(f"خطا در ارسال گزارش به چنل: {e}")
            
            try:
                await context.bot.send_message(
                    chat_id=user_chat_id,
                    text=f"✅ برداشت شما تکمیل شد!\n\n"
                         f"💰 مبلغ: ${amount:.2f}\n"
                         f"💰 ارز: {crypto_type}\n"
                         f"🔗 آدرس: {wallet_address}\n"
                         f"🆔 شماره درخواست: #{withdrawal_id}\n\n"
                         f"💸 مبلغ به کیف پول شما واریز شد."
                )
            except Exception:
                pass
        else:
            try:
                await query.message.reply_text("❌ خطا در پردازش درخواست برداشت!")
            except Exception as e:
                logger.error(f"خطا در ارسال پیام خطای پردازش برداشت: {e}")
        return

    if data.startswith("reject_withdrawal:"):
        try:
            withdrawal_id = int(data.split(":")[1])
        except Exception:
            try:
                await query.message.reply_text("❌ داده نامعتبر.")
            except Exception as e:
                logger.error(f"خطا در ارسال پیام داده نامعتبر: {e}")
            return
        
        withdrawal = get_withdrawal_details(withdrawal_id)
        if not withdrawal:
            try:
                await query.message.reply_text("❌ درخواست برداشت یافت نشد.")
            except Exception as e:
                logger.error(f"خطا در ارسال پیام برداشت یافت نشد: {e}")
            return
        
        user_chat_id, amount, crypto_type, wallet_address = withdrawal
        
        increase_user_balance(user_chat_id, amount)
        
        success = update_withdrawal_status(withdrawal_id, "rejected", sender_id)
        if success:
            try:
                await query.edit_message_reply_markup(reply_markup=None)
                await query.message.reply_text(f"❌ درخواست برداشت #{withdrawal_id} رد شد و مبلغ به کاربر برگشت داده شد.")
            except Exception as e:
                logger.error(f"خطا در ویرایش پیام رد برداشت: {e}")
            
            try:
                await context.bot.send_message(
                    chat_id=user_chat_id,
                    text=f"❌ درخواست برداشت شما رد شد.\n\n"
                         f"💰 مبلغ: ${amount:.2f}\n"
                         f"💰 ارز: {crypto_type}\n"
                         f"🔗 آدرس: {wallet_address}\n"
                         f"🆔 شماره درخواست: #{withdrawal_id}\n\n"
                         f"💸 مبلغ به حساب شما برگشت داده شد."
                )
            except Exception:
                pass
        else:
            try:
                await query.message.reply_text("❌ خطا در رد درخواست برداشت!")
            except Exception as e:
                logger.error(f"خطا در ارسال پیام خطای رد برداشت: {e}")
        return

# ===== Error Handler =====
# حل مشکل 2: اضافه کردن error_handler سراسری

async def error_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """هندلر خطاهای سراسری"""
    logger.error("Unhandled exception", exc_info=context.error)
    
    # حل مشکل 5: آزاد کردن بازی‌های قفل شده در صورت خطا
    if update and update.callback_query:
        query = update.callback_query
        data = query.data if query and query.data else ""
        
        if data.startswith("join_game:"):
            try:
                game_id = data.split(":")[1]
                # آزاد کردن بازی در صورت خطا
                unlock_game(game_id)
                logger.info(f"بازی {game_id} به دلیل خطا آزاد شد")
            except:
                pass
    
    try:
        if update and update.effective_chat:
            await context.bot.send_message(
                chat_id=update.effective_chat.id,
                text="⚠️ خطایی در سیستم رخ داده است. لطفاً دوباره تلاش کنید."
            )
    except:
        pass

# ===== تابع اصلی =====

def main():
    application = ApplicationBuilder().token(BOT_TOKEN).build()
    
    # حل مشکل 2: ثبت error handler
    application.add_error_handler(error_handler)
    
    # لود کردن بازی‌های pending از دیتابیس
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT game_id, creator_id, amount, status, chat_id, message_id FROM games WHERE status = 'pending'")
    pending_games = cur.fetchall()
    conn.close()
    
    for game in pending_games:
        game_id = game['game_id']
        active_games[game_id] = {
            'creator_id': game['creator_id'],
            'amount': game['amount'],
            'status': 'pending',
            'chat_id': game['chat_id'],
            'message_id': game['message_id']
        }
    logger.info(f"بارگذاری بازی‌های معلق: {len(pending_games)} بازی")
    
    application.add_handler(CommandHandler("start", start))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE, handle_private_message))
    application.add_handler(MessageHandler(filters.PHOTO & ~filters.COMMAND & filters.ChatType.PRIVATE, handle_private_message))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & (filters.ChatType.GROUP | filters.ChatType.SUPERGROUP), handle_group_message))
    application.add_handler(CallbackQueryHandler(handle_check_membership_callback, pattern="^check_membership$"))
    application.add_handler(CallbackQueryHandler(handle_callback))
    
    # اضافه کردن job برای ارسال موجودی هر 5 ساعت
    job_queue = application.job_queue
    job_queue.run_repeating(send_balances_to_channel, interval=5*60*60, first=10)
    
    # حل مشکل 8: cleanup بازی‌های locked ناقص
    job_queue.run_repeating(cleanup_old_games_job, interval=300, first=60)
    
    logger.info("ربات در حال اجراست...")
    application.run_polling()

if __name__ == "__main__":
    main()