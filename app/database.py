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

            CREATE TABLE IF NOT EXISTS prop_plans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT UNIQUE NOT NULL,
                firm TEXT NOT NULL,
                name TEXT NOT NULL,
                account_size REAL NOT NULL,
                eval_cost REAL NOT NULL,
                activation_fee REAL DEFAULT 0,
                reset_cost REAL DEFAULT 0,
                profit_target REAL NOT NULL,
                max_drawdown REAL NOT NULL,
                drawdown_type TEXT NOT NULL,
                daily_loss_limit REAL DEFAULT 0,
                consistency_pct REAL DEFAULT 0,
                min_days INTEGER DEFAULT 0,
                max_contracts TEXT DEFAULT '',
                payout_split_pct REAL DEFAULT 80,
                buffer_amount REAL DEFAULT 0,
                payout_rules TEXT DEFAULT '',
                extra_rules TEXT DEFAULT '',
                recommended_daily_stop REAL DEFAULT -600,
                recommended_daily_goal REAL DEFAULT 1200,
                is_custom INTEGER DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS prop_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                plan_id INTEGER NOT NULL,
                label TEXT NOT NULL,
                purchase_date TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'EVALUATION',
                eval_cost_paid REAL NOT NULL DEFAULT 0,
                resets_count INTEGER NOT NULL DEFAULT 0,
                resets_cost REAL NOT NULL DEFAULT 0,
                rebills_cost REAL NOT NULL DEFAULT 0,
                activation_fee_paid REAL NOT NULL DEFAULT 0,
                payouts_received REAL NOT NULL DEFAULT 0,
                notes TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now')),
                FOREIGN KEY (plan_id) REFERENCES prop_plans(id) ON DELETE RESTRICT
            );
            """
        )
        for k, v in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v)
            )

        default_plans = [
            (
                "tpt-eod-25k",
                "Take Profit Trader",
                "TPT EOD 25K",
                25000,
                102,
                0,
                99,
                1500,
                1500,
                "EOD Trailing (Test, PRO & PRO+; locks at $25,000)",
                500,
                50,
                3,
                "3 Minis / 30 Micros",
                80,
                1500,
                "Daily payouts from Day 1 above $26,500 buffer (80% split PRO, 90% PRO+). Free >$250 ($50 fee <=$250). PRO daily profit pause at $5,000.",
                "DLL $500 is soft breach if balance >= $25k, HARD BREACH if below $25k. Test 50% consistency ($750 max/day); none in PRO. Auto-flat 4:55 PM ET; flat on prohibited news in PRO. Use code NOFEE40 for $0 activation.",
                -450,
                700,
                0,
            ),
            (
                "topstep-combine-50k-std",
                "Topstep",
                "Topstep 50K Combine (Standard)",
                50000,
                49,
                149,
                49,
                3000,
                2000,
                "EOD Trailing MLL (locks at $50,000; enforced real-time on unrealized P&L)",
                1000,
                55,
                2,
                "5 Minis / 50 Micros (scaling plan in XFA)",
                90,
                0,
                "90% split. Standard XFA: 5 winning days >=$150 (max $2K/req, 50% balance cap). Consistency XFA: 3 days <=40% best day (max $3K/req).",
                "Combine 55% consistency ($1,650 max best day; exceeding raises target = Best Day / 0.55). DLL $1,000 optional soft breach. Close all positions before 3:10 PM CT; 30-day inactivity limit.",
                -600,
                1200,
                0,
            ),
            (
                "topstep-combine-50k-noact",
                "Topstep",
                "Topstep 50K Combine (No Activation Fee)",
                50000,
                95,
                0,
                95,
                3000,
                2000,
                "EOD Trailing MLL (locks at $50,000; enforced real-time on unrealized P&L)",
                1000,
                55,
                2,
                "5 Minis / 50 Micros (scaling plan in XFA)",
                90,
                0,
                "90% split. $0 activation fee upon passing. Standard XFA: 5 winning days >=$150; Consistency XFA: 3 days <=40% best day.",
                "Combine 55% consistency ($1,650 max best day). Optional $1,000 checkout DLL saves $10/mo ($85/mo). No overnight holds.",
                -600,
                1200,
                0,
            ),
            (
                "topstep-combine-100k",
                "Topstep",
                "Topstep 100K Combine",
                100000,
                99,
                149,
                99,
                6000,
                3000,
                "EOD Trailing MLL (locks at $100,000; enforced real-time on unrealized P&L)",
                2000,
                55,
                2,
                "10 Minis / 100 Micros (scaling plan in XFA)",
                90,
                0,
                "90% split. Max payout/req $3,000 (Standard) or $4,000 (Consistency), capped at 50% of balance.",
                "Combine 55% consistency ($3,300 max best day). Optional $2,000 DLL soft breach. No overnight holds.",
                -600,
                1200,
                0,
            ),
            (
                "topstep-combine-150k",
                "Topstep",
                "Topstep 150K Combine",
                150000,
                199,
                149,
                199,
                9000,
                4500,
                "EOD Trailing MLL (locks at $150,000; enforced real-time on unrealized P&L)",
                3000,
                55,
                2,
                "15 Minis / 150 Micros (scaling plan in XFA)",
                90,
                0,
                "90% split. Max payout/req $5,000 (Standard) or $6,000 (Consistency), capped at 50% of balance.",
                "Combine 55% consistency ($4,950 max best day). Optional $3,000 DLL soft breach. No overnight holds.",
                -600,
                1200,
                0,
            ),
        ]

        for p in default_plans:
            conn.execute(
                """
                INSERT OR IGNORE INTO prop_plans (
                    slug, firm, name, account_size, eval_cost, activation_fee, reset_cost,
                    profit_target, max_drawdown, drawdown_type, daily_loss_limit,
                    consistency_pct, min_days, max_contracts, payout_split_pct,
                    buffer_amount, payout_rules, extra_rules,
                    recommended_daily_stop, recommended_daily_goal, is_custom
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                p,
            )

        conn.commit()
    finally:
        conn.close()

