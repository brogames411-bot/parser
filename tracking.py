import asyncio
import json
import logging
import os
import time
import uuid
from collections import defaultdict
from html import escape
from pathlib import Path

import aiosqlite
from aiogram.utils.keyboard import InlineKeyboardBuilder

from funpay_parser.offers import apply_offer_filters, get_offers


logger = logging.getLogger(__name__)
DATA_DIR = Path(
    os.getenv("DATA_DIR") or (Path(__file__).resolve().parent.parent / "data")
)
DATABASE_PATH = DATA_DIR / "funpay_parser.sqlite3"
CHECK_INTERVAL_SECONDS = 2 * 60
MAX_WATCHES_PER_USER = 10
MAX_NEW_OFFERS_PER_CHECK = 10
PENDING_TTL_SECONDS = 30 * 60
_pending_watches = {}


async def init_tracking_db():
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        await db.execute("PRAGMA foreign_keys = ON")
        await db.executescript(
            """
            CREATE TABLE IF NOT EXISTS watches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                route TEXT NOT NULL,
                criteria_json TEXT NOT NULL,
                created_at REAL NOT NULL,
                active INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS seen_offers (
                watch_id INTEGER NOT NULL,
                offer_url TEXT NOT NULL,
                PRIMARY KEY (watch_id, offer_url),
                FOREIGN KEY (watch_id) REFERENCES watches(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_watches_active_route
                ON watches(active, route);
            """
        )
        await db.commit()


def create_pending_watch(user_id, route, criteria, offers):
    now = time.time()
    for token, pending in list(_pending_watches.items()):
        if now - pending["created_at"] > PENDING_TTL_SECONDS:
            _pending_watches.pop(token, None)

    while len(_pending_watches) >= 100:
        oldest = min(_pending_watches, key=lambda key: _pending_watches[key]["created_at"])
        _pending_watches.pop(oldest, None)

    token = uuid.uuid4().hex
    clean_criteria = {
        "max_price": str(criteria["max_price"]) if criteria.get("max_price") is not None else None,
        "online_only": bool(criteria.get("online_only")),
        "auto_only": bool(criteria.get("auto_only")),
        "text_query": str(criteria.get("text_query", "")),
        "lot_filters": dict(criteria.get("lot_filters", {})),
    }
    _pending_watches[token] = {
        "user_id": int(user_id),
        "route": route,
        "criteria": clean_criteria,
        "seen_urls": [str(offer["url"]) for offer in offers],
        "created_at": now,
    }
    return token


async def activate_pending_watch(token, user_id):
    pending = _pending_watches.pop(token, None)
    if not pending or pending["user_id"] != int(user_id):
        return "expired", None

    criteria_json = json.dumps(pending["criteria"], sort_keys=True, ensure_ascii=False)
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        await db.execute("PRAGMA foreign_keys = ON")
        cursor = await db.execute(
            "SELECT id FROM watches WHERE user_id = ? AND route = ? AND criteria_json = ? AND active = 1",
            (int(user_id), pending["route"], criteria_json),
        )
        existing = await cursor.fetchone()
        if existing:
            return "exists", existing[0]

        cursor = await db.execute(
            "SELECT COUNT(*) FROM watches WHERE user_id = ? AND active = 1",
            (int(user_id),),
        )
        count = (await cursor.fetchone())[0]
        if count >= MAX_WATCHES_PER_USER:
            return "limit", None

        cursor = await db.execute(
            "INSERT INTO watches (user_id, route, criteria_json, created_at) VALUES (?, ?, ?, ?)",
            (int(user_id), pending["route"], criteria_json, time.time()),
        )
        watch_id = cursor.lastrowid
        await db.executemany(
            "INSERT OR IGNORE INTO seen_offers (watch_id, offer_url) VALUES (?, ?)",
            [(watch_id, url) for url in pending["seen_urls"]],
        )
        await db.commit()
    return "created", watch_id


async def list_user_watches(user_id):
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT id, route, criteria_json FROM watches WHERE user_id = ? AND active = 1 ORDER BY id",
            (int(user_id),),
        )
        rows = await cursor.fetchall()
    return [
        {
            "id": row["id"],
            "route": row["route"],
            "criteria": json.loads(row["criteria_json"]),
        }
        for row in rows
    ]


async def remove_user_watch(user_id, watch_id):
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        await db.execute("PRAGMA foreign_keys = ON")
        cursor = await db.execute(
            "DELETE FROM watches WHERE id = ? AND user_id = ?",
            (int(watch_id), int(user_id)),
        )
        await db.commit()
    return cursor.rowcount > 0


async def _load_active_watches():
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT id, user_id, route, criteria_json FROM watches WHERE active = 1 ORDER BY route, id"
        )
        rows = await cursor.fetchall()
    return [
        {
            "id": row["id"],
            "user_id": row["user_id"],
            "route": row["route"],
            "criteria": json.loads(row["criteria_json"]),
        }
        for row in rows
    ]


async def _load_seen_urls(watch_id):
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        cursor = await db.execute(
            "SELECT offer_url FROM seen_offers WHERE watch_id = ?",
            (int(watch_id),),
        )
        return {row[0] for row in await cursor.fetchall()}


async def _mark_seen(watch_id, offers):
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        await db.executemany(
            "INSERT OR IGNORE INTO seen_offers (watch_id, offer_url) VALUES (?, ?)",
            [(int(watch_id), str(offer["url"])) for offer in offers],
        )
        await db.commit()


def _notification_text(watch, offers):
    criteria = watch["criteria"]
    max_price = criteria.get("max_price")
    limit = "без лимита" if max_price is None else "до {} ₽".format(escape(max_price))
    lines = ["🔔 <b>Новые объявления {} появились в FunPay</b>".format(limit)]
    for index, offer in enumerate(offers, 1):
        title = str(offer["title"]).strip()
        if len(title) > 90:
            title = title[:87] + "..."
        link = escape(str(offer["url"]), quote=True)
        title = escape(title)
        price = escape(str(offer["price_text"]))
        seller = escape(str(offer["seller"]))
        line = "{}. <a href=\"{}\">{}</a> — <b>{}</b>".format(
            index, link, title, price
        )
        if seller:
            line += "\n   👤 {}".format(seller)
        lines.append(line)
    return "\n\n".join(lines)


async def tracking_worker(bot):
    while True:
        try:
            watches = await _load_active_watches()
        except Exception:
            # A temporary SQLite error should not permanently stop tracking.
            logger.exception("Could not load active FunPay watches")
            await asyncio.sleep(CHECK_INTERVAL_SECONDS)
            continue
        grouped = defaultdict(list)
        for watch in watches:
            grouped[watch["route"]].append(watch)

        for route, route_watches in grouped.items():
            try:
                offers = await get_offers(route)
            except Exception:
                logger.exception("Could not fetch FunPay offers for %s", route)
                continue
            logger.info(
                "FunPay tracking: route %s returned %d offers for %d watches",
                route,
                len(offers),
                len(route_watches),
            )

            for watch in route_watches:
                try:
                    matches = apply_offer_filters(offers, watch["criteria"])
                    seen = await _load_seen_urls(watch["id"])
                    new_offers = [offer for offer in matches if offer["url"] not in seen]
                    batch = new_offers[:MAX_NEW_OFFERS_PER_CHECK]
                    logger.info(
                        "FunPay tracking: watch #%s has %d matches, %d unseen",
                        watch["id"],
                        len(matches),
                        len(new_offers),
                    )
                    if not batch:
                        continue

                    await bot.send_message(
                        watch["user_id"],
                        _notification_text(watch, batch),
                        reply_markup=_notification_keyboard(batch),
                        disable_web_page_preview=True,
                    )
                    await _mark_seen(watch["id"], batch)
                except Exception:
                    logger.exception("Не удалось отправить обновление по подписке %s", watch["id"])

        await asyncio.sleep(CHECK_INTERVAL_SECONDS)


def _notification_keyboard(offers):
    keyboard = InlineKeyboardBuilder()
    for index, offer in enumerate(offers, 1):
        seller_url = offer.get("seller_url")
        url = seller_url or offer.get("url")
        if not url:
            continue
        label = "💬 Написать продавцу #{}".format(index) if seller_url else "Открыть объявление #{}".format(index)
        keyboard.button(text=label, url=url)
    keyboard.adjust(1)
    return keyboard.as_markup() if keyboard.buttons else None
