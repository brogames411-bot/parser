from aiogram import F, Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

router = Router()

@router.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    kb = InlineKeyboardBuilder()
    kb.button(text="🔎 Начать поиск", callback_data="games:0")
    kb.button(text="🔔 Мои отслеживания", callback_data="watch:list")
    kb.button(text="ℹ️ О проекте", callback_data="about")
    kb.adjust(1)
    await message.answer(
        "👋 <b>FunPay Parser</b>\n\n"
        "Ищи предложения на FunPay по играм, категориям, фильтрам и цене.\n"
        "Нажми кнопку ниже, чтобы начать.",
        reply_markup=kb.as_markup()
    )


@router.callback_query(F.data == "about")
async def about(call: CallbackQuery):
    await call.answer()
    kb = InlineKeyboardBuilder()
    kb.button(text="⬅️ Назад", callback_data="home")
    await call.message.edit_text(
        "ℹ️ <b>О проекте</b>\n\n"
        "Бот ищет публичные предложения на FunPay. "
        "Можно искать игру, настраивать фильтры, смотреть цены в рублях и отслеживать новые объявления.",
        reply_markup=kb.as_markup(),
    )


@router.callback_query(F.data == "home")
async def back_to_start(call: CallbackQuery, state: FSMContext):
    await call.answer()
    await state.clear()
    kb = InlineKeyboardBuilder()
    kb.button(text="🔎 Начать поиск", callback_data="games:0")
    kb.button(text="🔔 Мои отслеживания", callback_data="watch:list")
    kb.button(text="ℹ️ О проекте", callback_data="about")
    kb.adjust(1)
    await call.message.edit_text(
        "👋 <b>FunPay Parser</b>\n\n"
        "Ищи предложения на FunPay по играм, категориям, фильтрам и цене.\n"
        "Нажми кнопку ниже, чтобы начать.",
        reply_markup=kb.as_markup(),
    )
