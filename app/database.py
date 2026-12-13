import os
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("TCA_DATA_DIR", str(BASE_DIR / "data")))
SCREENSHOT_DIR = DATA_DIR / "screenshots"
DB_PATH = DATA_DIR / "journal.db"

DEFAULT_SETTINGS = {
    "max_daily_loss": "-600",
    "daily_profit_goal": "1200",
    "max_consecutive_losses": "3",
    "micro_unlock_pnl": "200",
    "mini_fee_rt": "5.74",
    "micro_fee_rt": "1.24",
    "timezone": "America/Chicago",
}


def get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    conn = get_conn()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sessions (
                session_date TEXT PRIMARY KEY,
                account_name TEXT DEFAULT '',
                premarket_notes TEXT DEFAULT '',
                sleep_score INTEGER DEFAULT 8,
                focus_score INTEGER DEFAULT 8,
                news_events TEXT DEFAULT '',
                updated_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS levels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_date TEXT NOT NULL,
                symbol TEXT NOT NULL,
                price REAL NOT NULL,
                pillar TEXT NOT NULL,
                label TEXT DEFAULT '',
                is_ntz INTEGER DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_date TEXT NOT NULL,
                source TEXT NOT NULL,
                account TEXT DEFAULT '',
                contract TEXT NOT NULL,
                root_sym TEXT NOT NULL,
                is_micro INTEGER DEFAULT 0,
                dir TEXT NOT NULL,
                qty INTEGER DEFAULT 1,
                entry_ts TEXT NOT NULL,
                exit_ts TEXT NOT NULL,
                hold_sec INTEGER DEFAULT 0,
                entry_px REAL NOT NULL,
                exit_px REAL NOT NULL,
                pts REAL DEFAULT 0,
                gross_pnl REAL NOT NULL,
                fee REAL DEFAULT 0,
                net_pnl REAL NOT NULL,
                entry_type TEXT DEFAULT 'Limit',
                tp_px REAL,
                sl_px REAL,
                exit_reason TEXT DEFAULT 'CSV Fill',
                slip_pts REAL DEFAULT 0,
                slip_usd REAL DEFAULT 0,
                concurrent_open INTEGER DEFAULT 0,
                setup_tag TEXT DEFAULT '',
                mm_context TEXT DEFAULT '',
                psych_grade TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                dedup_hash TEXT UNIQUE
            );

            CREATE TABLE IF NOT EXISTS screenshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_date TEXT NOT NULL,
                trade_id INTEGER,
                filename TEXT NOT NULL,
                caption TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now')),
                FOREIGN KEY (trade_id) REFERENCES trades(id) ON DELETE SET NULL
            );
            """
        )
        for k, v in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v)
            )
        conn.commit()
    finally:
        conn.close()
