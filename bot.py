import asyncio
import logging
from contextlib import suppress

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from config import BOT_TOKEN
from bot.handlers.start import router as start_router
from bot.handlers.games import router as games_router
from funpay_parser.tracking import init_tracking_db, tracking_worker

async def main():
    logging.basicConfig(level=logging.INFO)
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(start_router)
    dp.include_router(games_router)
    await init_tracking_db()
    tracker_task = asyncio.create_task(tracking_worker(bot))
    try:
        await dp.start_polling(bot)
    finally:
        tracker_task.cancel()
        with suppress(asyncio.CancelledError):
            await tracker_task
        await bot.session.close()

if __name__ == "__main__":
    asyncio.run(main())
