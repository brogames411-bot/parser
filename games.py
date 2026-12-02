import re
from decimal import Decimal, InvalidOperation
from html import escape

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from funpay_parser.categories import get_categories
from funpay_parser.category_filters import get_category_filters
from funpay_parser.games import get_games
from funpay_parser.offers import apply_offer_filters, get_offers
from funpay_parser.tracking import (
    activate_pending_watch,
    create_pending_watch,
    list_user_watches,
    remove_user_watch,
)


router = Router()
GAMES_PER_PAGE = 30
MAX_SEARCH_RESULTS = 50
MAX_OFFERS_TO_SHOW = 10


class GameSearch(StatesGroup):
    waiting_for_query = State()


class OfferSearch(StatesGroup):
    waiting_for_max_price = State()
    configuring_filters = State()
    waiting_for_filter_text = State()
    waiting_for_lot_range = State()
    waiting_for_lot_text = State()


@router.callback_query(F.data == "games:search")
async def request_game_search(call: CallbackQuery, state: FSMContext):
    await call.answer()
    await state.set_state(GameSearch.waiting_for_query)

    kb = InlineKeyboardBuilder()
    kb.button(text="Отмена", callback_data="games:0")
    await call.message.edit_text(
        "🔎 Напиши название игры. Например: <b>gta</b>, <b>minecraft</b> или <b>valorant</b>.",
        reply_markup=kb.as_markup(),
    )


@router.callback_query(F.data.startswith("games:"))
async def show_games(call: CallbackQuery, state: FSMContext):
    await call.answer()
    await state.clear()

    try:
        page = max(0, int((call.data or "games:0").split(":", 1)[1]))
        games = await get_games()
    except Exception as exc:
        await call.message.edit_text(
            "Не удалось загрузить каталог FunPay: "
            f"<code>{type(exc).__name__}</code>"
        )
        return

    if not games:
        await call.message.edit_text(
            "FunPay открыл страницу, но список игр не найден. "
            "Возможно, сайт изменил разметку."
        )
        return

    page_count = (len(games) + GAMES_PER_PAGE - 1) // GAMES_PER_PAGE
    page = min(page, page_count - 1)
    page_games = games[page * GAMES_PER_PAGE:(page + 1) * GAMES_PER_PAGE]

    kb = InlineKeyboardBuilder()
    for game in page_games:
        kb.button(
            text=game["name"][:60],
            callback_data="game:{}:{}".format(
                game["route_type"], game["route_id"]
            ),
        )
    kb.adjust(2)
    kb.row(
        InlineKeyboardButton(text="🔎 Найти игру", callback_data="games:search"),
        width=1,
    )

    navigation = []
    if page > 0:
        navigation.append(
            InlineKeyboardButton(
                text="⬅️ Назад",
                callback_data="games:{}".format(page - 1),
            )
        )
    if page < page_count - 1:
        navigation.append(
            InlineKeyboardButton(
                text="Дальше ➡️",
                callback_data="games:{}".format(page + 1),
            )
        )
    if navigation:
        kb.row(*navigation, width=len(navigation))

    await call.message.edit_text(
        "🎮 <b>Выбери игру</b>\n"
        "Страница {} из {} · игр в каталоге: {}".format(
            page + 1, page_count, len(games)
        ),
        reply_markup=kb.as_markup(),
    )


@router.message(GameSearch.waiting_for_query)
async def search_games(message: Message, state: FSMContext):
    query = (message.text or "").strip()
    if not query:
        await message.answer("Пришли название игры обычным текстом.")
        return

    query = " ".join(query.split())
    if len(query) > 80:
        await message.answer("Слишком длинный запрос. Напиши покороче, например: gta.")
        return

    try:
        games = await get_games()
    except Exception as exc:
        await state.clear()
        await message.answer(
            "Не удалось загрузить каталог FunPay: "
            f"<code>{type(exc).__name__}</code>",
            reply_markup=_search_actions_keyboard(),
        )
        return

    matches = [game for game in games if _matches_game(game["name"], query)]
    await state.clear()

    if not matches:
        await message.answer(
            "Не нашёл игры по запросу «<b>{}</b>». Попробуй другое название.".format(
                escape(query)
            ),
            reply_markup=_search_actions_keyboard(),
        )
        return

    shown_games = matches[:MAX_SEARCH_RESULTS]
    kb = InlineKeyboardBuilder()
    for game in shown_games:
        kb.button(
            text=game["name"][:60],
            callback_data="game:{}:{}".format(
                game["route_type"], game["route_id"]
            ),
        )
    kb.adjust(1)
    kb.row(
        InlineKeyboardButton(text="🔎 Новый поиск", callback_data="games:search"),
        InlineKeyboardButton(text="📚 Весь каталог", callback_data="games:0"),
        width=2,
    )

    text = "Нашёл совпадений по запросу «<b>{}</b>»: {}.".format(
        escape(query), len(matches)
    )
    if len(matches) > len(shown_games):
        text += "\nПоказаны первые {} результатов.".format(len(shown_games))
    await message.answer(text, reply_markup=kb.as_markup())


@router.message(OfferSearch.waiting_for_max_price)
async def search_offers_by_price(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Напиши максимальную цену в рублях числом, например 500 или 1200,50.")
        return

    raw_price = "".join(message.text.split()).replace(",", ".")
    try:
        max_price = Decimal(raw_price)
    except InvalidOperation:
        await message.answer("Не понял цену. Введи число, например 500 или 1200,50.")
        return

    if not max_price.is_finite() or max_price < 0:
        await message.answer("Цена должна быть неотрицательным числом.")
        return
    if max_price == 0:
        max_price = None

    data = await state.get_data()
    if not data.get("category_route"):
        await state.clear()
        await message.answer(
            "Не нашёл выбранную категорию. Начни заново через /start.",
            reply_markup=_back_to_games_keyboard(),
        )
        return

    await state.update_data(
        max_price=str(max_price) if max_price is not None else None
    )
    await state.set_state(OfferSearch.configuring_filters)
    data = await state.get_data()
    await message.answer(
        _filter_menu_text(data),
        reply_markup=_filter_menu_keyboard(data),
    )


@router.message(OfferSearch.waiting_for_filter_text)
async def set_text_filter(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Напиши слово для поиска по серверу или описанию, либо 0, чтобы очистить.")
        return

    query = " ".join(message.text.strip().split())
    if len(query) > 80:
        await message.answer("Слишком длинный фильтр. Напиши не больше 80 символов.")
        return
    if query == "0":
        query = ""

    data = await state.get_data()
    if not data.get("category_route"):
        await state.clear()
        await message.answer("Категория потеряна. Начни заново через /start.")
        return

    await state.update_data(text_query=query)
    await state.set_state(OfferSearch.configuring_filters)
    data = await state.get_data()
    await message.answer(
        _filter_menu_text(data),
        reply_markup=_filter_menu_keyboard(data),
    )


@router.message(OfferSearch.waiting_for_lot_range)
async def set_lot_range_filter(message: Message, state: FSMContext):
    data = await state.get_data()
    definitions = data.get("category_filters", [])
    try:
        index = int(data.get("active_lot_filter_index", -1))
        definition = definitions[index]
    except (ValueError, IndexError, TypeError):
        await state.set_state(OfferSearch.configuring_filters)
        await message.answer("Не нашёл это поле. Вернись к меню фильтров.")
        return

    raw = " ".join((message.text or "").split())
    if not raw:
        await message.answer("Введи одно число или границы через пробел, например: 10 500. Введи 0, чтобы сбросить фильтр.")
        return

    if raw == "0":
        bounds = None
    else:
        parts = raw.split()
        if len(parts) == 1:
            parts = [parts[0], "-"]
        if len(parts) != 2:
            await message.answer("Формат: минимум максимум, например 10 500. Для одной границы используй знак -, для сброса введи 0.")
            return

        try:
            parsed = []
            for part in parts:
                if part == "-":
                    parsed.append(None)
                    continue
                number = Decimal(part.replace(",", "."))
                if not number.is_finite() or number < 0:
                    raise InvalidOperation
                parsed.append(str(number))
        except InvalidOperation:
            await message.answer("Границы должны быть неотрицательными числами. Пример: 10 500.")
            return

        lower, upper = parsed
        if lower is not None and upper is not None and Decimal(lower) > Decimal(upper):
            await message.answer("Минимум не может быть больше максимума. Введи границы ещё раз.")
            return
        bounds = {"kind": "range", "min": lower, "max": upper, "label": definition["label"]}

    lot_filters = dict(data.get("lot_filters", {}))
    if bounds is None:
        lot_filters.pop(definition["name"], None)
    else:
        lot_filters[definition["name"]] = bounds
    await state.update_data(lot_filters=lot_filters)
    await state.set_state(OfferSearch.configuring_filters)
    data = await state.get_data()
    await message.answer(_filter_menu_text(data), reply_markup=_filter_menu_keyboard(data))


@router.message(OfferSearch.waiting_for_lot_text)
async def set_lot_text_filter(message: Message, state: FSMContext):
    data = await state.get_data()
    definitions = data.get("category_filters", [])
    try:
        index = int(data.get("active_lot_filter_index", -1))
        definition = definitions[index]
    except (ValueError, IndexError, TypeError):
        await state.set_state(OfferSearch.configuring_filters)
        await message.answer("Не нашёл это поле. Вернись к меню фильтров.")
        return

    query = " ".join((message.text or "").split())
    if len(query) > 80:
        await message.answer("Слишком длинное значение. Введи не больше 80 символов.")
        return

    lot_filters = dict(data.get("lot_filters", {}))
    if not query or query == "0":
        lot_filters.pop(definition["name"], None)
    else:
        lot_filters[definition["name"]] = {
            "kind": "text",
            "value": query,
            "label": definition["label"],
        }
    await state.update_data(lot_filters=lot_filters)
    await state.set_state(OfferSearch.configuring_filters)
    data = await state.get_data()
    await message.answer(_filter_menu_text(data), reply_markup=_filter_menu_keyboard(data))


@router.callback_query(F.data.startswith("lotfilter:"))
async def open_lot_filter(call: CallbackQuery, state: FSMContext):
    await call.answer()
    data = await state.get_data()
    try:
        index = int((call.data or "").split(":", 1)[1])
        definition = data.get("category_filters", [])[index]
    except (ValueError, IndexError, TypeError):
        return

    kind = definition.get("kind")
    if kind == "range":
        await state.update_data(active_lot_filter_index=index)
        await state.set_state(OfferSearch.waiting_for_lot_range)
        kb = InlineKeyboardBuilder()
        kb.button(text="Назад к фильтрам", callback_data="filters:menu")
        await call.message.edit_text(
            "<b>{}</b>\nВведи одно число для нижней границы или две границы через пробел (минимум максимум).\n"
            "Примеры: <code>100</code>, <code>100 500</code>, <code>- 500</code>.\n"
            "Введи <code>0</code>, чтобы убрать фильтр.".format(escape(definition["label"])),
            reply_markup=kb.as_markup(),
        )
        return

    if kind == "text":
        await state.update_data(active_lot_filter_index=index)
        await state.set_state(OfferSearch.waiting_for_lot_text)
        kb = InlineKeyboardBuilder()
        kb.button(text="Назад к фильтрам", callback_data="filters:menu")
        await call.message.edit_text(
            "Введи значение для фильтра <b>{}</b>. Введи <code>0</code>, чтобы убрать ограничение.".format(
                escape(definition["label"])
            ),
            reply_markup=kb.as_markup(),
        )
        return

    if kind == "boolean":
        lot_filters = dict(data.get("lot_filters", {}))
        if definition["name"] in lot_filters:
            lot_filters.pop(definition["name"], None)
        else:
            lot_filters[definition["name"]] = {
                "kind": "boolean",
                "value": "1",
                "label": definition["label"],
            }
        await state.update_data(lot_filters=lot_filters)
        await state.set_state(OfferSearch.configuring_filters)
        data = await state.get_data()
        await call.message.edit_text(_filter_menu_text(data), reply_markup=_filter_menu_keyboard(data))
        return

    await _show_lot_filter_options(call.message, state, data, index, page=0)


@router.callback_query(F.data.startswith("lotpage:"))
async def page_lot_filter_options(call: CallbackQuery, state: FSMContext):
    await call.answer()
    data = await state.get_data()
    try:
        _, index_text, page_text = (call.data or "").split(":", 2)
        index, page = int(index_text), int(page_text)
    except ValueError:
        return
    await _show_lot_filter_options(call.message, state, data, index, page)


@router.callback_query(F.data.startswith("lotoption:"))
async def choose_lot_filter_option(call: CallbackQuery, state: FSMContext):
    await call.answer()
    data = await state.get_data()
    try:
        _, index_text, option_text = (call.data or "").split(":", 2)
        index = int(index_text)
        definition = data.get("category_filters", [])[index]
    except (ValueError, IndexError, TypeError):
        return

    lot_filters = dict(data.get("lot_filters", {}))
    if option_text == "clear":
        lot_filters.pop(definition["name"], None)
    else:
        try:
            option = definition.get("options", [])[int(option_text)]
        except (ValueError, IndexError, TypeError):
            return
        lot_filters[definition["name"]] = {
            "kind": definition["kind"],
            "value": option["value"],
            "label": definition["label"],
            "option_label": option["label"],
        }

    await state.update_data(lot_filters=lot_filters)
    await state.set_state(OfferSearch.configuring_filters)
    data = await state.get_data()
    await call.message.edit_text(_filter_menu_text(data), reply_markup=_filter_menu_keyboard(data))


async def _show_lot_filter_options(message, state: FSMContext, data, index, page):
    definitions = data.get("category_filters", [])
    try:
        definition = definitions[index]
    except (IndexError, TypeError):
        return

    options = definition.get("options", [])
    if not options:
        return

    per_page = 12
    page_count = (len(options) + per_page - 1) // per_page
    page = max(0, min(page, page_count - 1))
    start = page * per_page
    kb = InlineKeyboardBuilder()
    current = (data.get("lot_filters") or {}).get(definition["name"])
    for offset, option in enumerate(options[start:start + per_page], start):
        label = option.get("label") or option.get("value")
        if current and current.get("value") == option.get("value"):
            label = "✓ " + label
        kb.button(text=str(label)[:60], callback_data="lotoption:{}:{}".format(index, offset))
    kb.adjust(1)
    kb.button(text="Сбросить", callback_data="lotoption:{}:clear".format(index))
    navigation = []
    if page > 0:
        navigation.append(
            InlineKeyboardButton(text="◀ Назад", callback_data="lotpage:{}:{}".format(index, page - 1))
        )
    if page < page_count - 1:
        navigation.append(
            InlineKeyboardButton(text="Дальше ▶", callback_data="lotpage:{}:{}".format(index, page + 1))
        )
    if navigation:
        kb.row(*navigation, width=len(navigation))
    kb.button(text="К меню фильтров", callback_data="filters:menu")
    await state.set_state(OfferSearch.configuring_filters)
    await message.edit_text(
        "<b>{}</b> — выбери значение (страница {} из {}).".format(
            escape(definition["label"]), page + 1, page_count
        ),
        reply_markup=kb.as_markup(),
    )


@router.callback_query(F.data.startswith("filters:"))
async def configure_offer_filters(call: CallbackQuery, state: FSMContext):
    await call.answer()
    data = await state.get_data()
    if not data.get("category_route"):
        await call.message.edit_text(
            "Настройки поиска устарели. Начни заново через /start.",
            reply_markup=_back_to_games_keyboard(),
        )
        return

    action = (call.data or "").split(":", 1)[1]
    if action == "price":
        await state.set_state(OfferSearch.waiting_for_max_price)
        kb = InlineKeyboardBuilder()
        kb.button(text="⬅️ Назад к фильтрам", callback_data="filters:menu")
        await call.message.edit_text(
            "Напиши максимальную цену в <b>рублях</b>. Введи 0, чтобы снять ограничение.",
            reply_markup=kb.as_markup(),
        )
        return

    if action == "text":
        await state.set_state(OfferSearch.waiting_for_filter_text)
        kb = InlineKeyboardBuilder()
        kb.button(text="⬅️ Назад к фильтрам", callback_data="filters:menu")
        await call.message.edit_text(
            "Напиши сервер или слово из описания объявления. Введи 0, чтобы очистить фильтр.",
            reply_markup=kb.as_markup(),
        )
        return

    if action == "online":
        await state.update_data(online_only=not bool(data.get("online_only")))
    elif action == "auto":
        await state.update_data(auto_only=not bool(data.get("auto_only")))
    elif action == "menu":
        pass
    elif action == "apply":
        await _apply_offer_filters(call, state, data)
        return
    else:
        return

    await state.set_state(OfferSearch.configuring_filters)
    data = await state.get_data()
    await call.message.edit_text(
        _filter_menu_text(data),
        reply_markup=_filter_menu_keyboard(data),
    )


async def _apply_offer_filters(call: CallbackQuery, state: FSMContext, data):
    route = data.get("category_route")
    if not route:
        await state.clear()
        await call.message.edit_text(
            "Не нашёл выбранную категорию. Начни заново через /start.",
            reply_markup=_back_to_games_keyboard(),
        )
        return

    criteria = {
        "max_price": data.get("max_price"),
        "online_only": bool(data.get("online_only")),
        "auto_only": bool(data.get("auto_only")),
        "text_query": str(data.get("text_query", "")),
        "lot_filters": dict(data.get("lot_filters", {})),
    }
    max_price = Decimal(criteria["max_price"]) if criteria["max_price"] else None
    await call.message.edit_text(
        "⏳ Загружаю объявления в рублях и применяю фильтры. "
        "В большой категории это может занять до минуты."
    )

    try:
        offers = await get_offers(route, max_price=max_price)
        matches = apply_offer_filters(offers, criteria)
    except Exception as exc:
        await state.clear()
        await call.message.edit_text(
            "Не удалось загрузить объявления: "
            f"<code>{type(exc).__name__}</code>",
            reply_markup=_back_to_games_keyboard(),
        )
        return

    token = create_pending_watch(
        user_id=call.from_user.id,
        route=route,
        criteria=criteria,
        offers=matches,
    )
    await state.clear()

    watch_kb = InlineKeyboardBuilder()
    watch_kb.button(
        text="🔔 Следить за новыми подходящими",
        callback_data="watch:add:{}".format(token),
    )
    watch_kb.button(text="📚 К списку игр", callback_data="games:0")
    watch_kb.adjust(1)

    if not matches:
        await call.message.edit_text(
            "Подходящих объявлений сейчас нет.\n"
            "Могу отслеживать категорию и присылать новые объявления, "
            "которые пройдут эти фильтры.",
            reply_markup=watch_kb.as_markup(),
        )
        return

    shown_offers = matches[:MAX_OFFERS_TO_SHOW]
    result_kb = InlineKeyboardBuilder()
    for index, offer in enumerate(shown_offers, 1):
        seller_url = offer.get("seller_url")
        button_url = seller_url or offer["url"]
        button_text = (
            "💬 Написать продавцу #{}".format(index)
            if seller_url
            else "Открыть объявление #{}".format(index)
        )
        result_kb.button(text=button_text, url=button_url)
    result_kb.button(
        text="🔔 Следить за новыми подходящими",
        callback_data="watch:add:{}".format(token),
    )
    result_kb.button(text="📚 К списку игр", callback_data="games:0")
    result_kb.adjust(1)
    price_label = "без верхней границы" if max_price is None else "до {} ₽".format(max_price)
    lines = [
        "✅ <b>Подходящие объявления в рублях</b>",
        "Найдено: {} · цена {} · показываю до {} самых дешёвых.".format(
            len(matches), price_label, len(shown_offers)
        ),
    ]
    for index, offer in enumerate(shown_offers, 1):
        title = str(offer["title"]).strip()
        if len(title) > 100:
            title = title[:97] + "..."
        link = escape(str(offer["url"]), quote=True)
        title = escape(title)
        price_text = escape(str(offer["price_text"]))
        seller = escape(str(offer["seller"]))
        line = "{}. <a href=\"{}\">{}</a> — <b>{}</b>".format(
            index, link, title, price_text
        )
        if seller:
            line += "\n   👤 {}".format(seller)
        lines.append(line)

    await call.message.edit_text(
        "\n\n".join(lines),
        reply_markup=result_kb.as_markup(),
        disable_web_page_preview=True,
    )


@router.callback_query(F.data.startswith("game:"))
async def select_game(call: CallbackQuery, state: FSMContext):
    await call.answer()
    await state.clear()
    parts = (call.data or "").split(":")
    route = None
    game = None

    try:
        games = await get_games()
        if (
            len(parts) == 3
            and parts[1] in ("lots", "chips")
            and parts[2].isdigit()
        ):
            route = "/{}/{}/".format(parts[1], parts[2])
            game = next((item for item in games if item["route"] == route), None)
        elif len(parts) == 2 and parts[1].isdigit():
            # Поддержка старых кнопок game:<id>, созданных до обновления.
            game = next(
                (item for item in games if item["category_id"] == parts[1]),
                None,
            )
            route = game["route"] if game else None

        if not route or not game:
            await call.message.edit_text(
                "Не нашёл эту игру в каталоге. Вернись к списку и выбери её снова.",
                reply_markup=_back_to_games_keyboard(),
            )
            return

        await call.message.edit_text("⏳ Загружаю категории игры...")
        categories = await get_categories(route)
    except Exception as exc:
        await call.message.edit_text(
            "Не удалось загрузить категории: "
            f"<code>{type(exc).__name__}</code>",
            reply_markup=_back_to_games_keyboard(),
        )
        return

    if not categories:
        await call.message.edit_text(
            "Категории не найдены. Возможно, FunPay изменил разметку страницы.",
            reply_markup=_back_to_games_keyboard(),
        )
        return

    kb = InlineKeyboardBuilder()
    for category in categories[:80]:
        label = category["name"]
        if category["count"]:
            label = "{} · {}".format(label, category["count"])
        kb.button(
            text=label[:60],
            callback_data="category:{}:{}".format(
                category["route_type"], category["id"]
            ),
        )
    kb.adjust(2)
    kb.row(
        InlineKeyboardButton(text="⬅️ К списку игр", callback_data="games:0"),
        width=1,
    )

    await call.message.edit_text(
        "🎮 <b>{}</b>\nВыбери категорию:".format(escape(game["name"])),
        reply_markup=kb.as_markup(),
    )


@router.callback_query(F.data.startswith("category:"))
async def select_category(call: CallbackQuery, state: FSMContext):
    await call.answer()
    await state.clear()
    parts = (call.data or "").split(":")
    if len(parts) == 3 and parts[1] in ("lots", "chips") and parts[2].isdigit():
        route_type, category_id = parts[1], parts[2]
    elif len(parts) == 2 and parts[1].isdigit():
        # Поддержка старых кнопок category:<id>.
        route_type, category_id = "lots", parts[1]
    else:
        await call.message.edit_text("Некорректная кнопка категории. Нажми /start.")
        return

    route = "/{}/{}/".format(route_type, category_id)
    await call.message.edit_text("⏳ Загружаю фильтры этой категории FunPay...")
    try:
        category_filters = await get_category_filters(route)
    except Exception as exc:
        await call.message.edit_text(
            "Не удалось загрузить фильтры категории: "
            f"<code>{type(exc).__name__}</code>",
            reply_markup=_back_to_games_keyboard(),
        )
        return

    await state.update_data(
        category_route=route,
        max_price=None,
        online_only=False,
        auto_only=False,
        text_query="",
        category_filters=category_filters,
        lot_filters={},
    )
    await state.set_state(OfferSearch.waiting_for_max_price)

    kb = InlineKeyboardBuilder()
    kb.button(text="⬅️ Отмена", callback_data="games:0")
    await call.message.edit_text(
        "✅ Категория выбрана. Дополнительных фильтров FunPay: <b>{}</b>.\n\n".format(len(category_filters)) +
        "Напиши максимальную цену в <b>рублях</b>, например <b>500</b> или <b>1200,50</b>.\n"
        "Введи <b>0</b>, чтобы не ограничивать цену.\n"
        "После этого настроишь фильтры перед показом объявлений.",
        reply_markup=kb.as_markup(),
    )


@router.callback_query(F.data.startswith("watch:add:"))
async def add_watch(call: CallbackQuery):
    await call.answer()
    token = (call.data or "").split(":", 2)[2]
    status, watch_id = await activate_pending_watch(token, call.from_user.id)

    if status == "created":
        text = (
            "✅ Отслеживание включено. Новые подходящие объявления буду проверять "
            "примерно раз в 2 минуты. Управление — в разделе «Мои отслеживания»."
        )
    elif status == "exists":
        text = "Это условие уже отслеживается. Управление — в разделе «Мои отслеживания»."
    elif status == "limit":
        text = "У тебя уже 10 отслеживаний. Удали одно в разделе «Мои отслеживания» и попробуй снова."
    else:
        text = "Кнопка устарела. Повтори поиск, чтобы включить отслеживание."

    await call.message.answer(text)


@router.callback_query(F.data == "watch:list")
async def show_watches(call: CallbackQuery):
    await call.answer()
    watches = await list_user_watches(call.from_user.id)
    if not watches:
        await call.message.edit_text(
            "Активных отслеживаний пока нет.",
            reply_markup=_watch_list_back_keyboard(),
        )
        return

    kb = InlineKeyboardBuilder()
    lines = ["🔔 <b>Мои отслеживания</b>"]
    for watch in watches[:30]:
        criteria = watch["criteria"]
        price = criteria.get("max_price")
        limit = "без лимита" if price is None else "до {} ₽".format(price)
        lines.append("#{} · {} · {}".format(watch["id"], watch["route"], limit))
        lot_summary = _stored_lot_filters_summary(criteria.get("lot_filters", {}))
        if lot_summary:
            lines.append("  Доп. фильтры: {}".format(escape(lot_summary)))
        kb.button(
            text="Остановить #{}".format(watch["id"]),
            callback_data="watch:stop:{}".format(watch["id"]),
        )
    kb.adjust(1)
    kb.row(InlineKeyboardButton(text="⬅️ К каталогу", callback_data="games:0"), width=1)
    if len(watches) > 30:
        lines.append("Показаны первые 30 условий.")
    await call.message.edit_text("\n".join(lines), reply_markup=kb.as_markup())


@router.callback_query(F.data.startswith("watch:stop:"))
async def stop_watch(call: CallbackQuery):
    await call.answer()
    try:
        watch_id = int((call.data or "").split(":", 2)[2])
    except (IndexError, ValueError):
        await call.message.edit_text("Не понял номер отслеживания.")
        return

    removed = await remove_user_watch(call.from_user.id, watch_id)
    if removed:
        await call.message.edit_text(
            "✅ Отслеживание #{} остановлено.".format(watch_id),
            reply_markup=_watch_list_back_keyboard(),
        )
    else:
        await call.message.edit_text(
            "Это отслеживание уже удалено.",
            reply_markup=_watch_list_back_keyboard(),
        )


def _normalize_search_text(value):
    return " ".join(value.casefold().split())


def _search_terms(query):
    normalized = _normalize_search_text(query)
    terms = [normalized]

    gta_match = re.match(r"^gta\s*(.*)$", normalized)
    if gta_match:
        suffix = gta_match.group(1).strip()
        if suffix:
            terms.append("grand theft auto " + suffix)
            version_aliases = {"5": "v", "v": "5", "6": "vi", "vi": "6"}
            first, separator, remainder = suffix.partition(" ")
            alias = version_aliases.get(first)
            if alias:
                alternative = alias + (separator + remainder if separator else "")
                terms.append("gta " + alternative)
                terms.append("grand theft auto " + alternative)
        else:
            terms.append("grand theft auto")

    return list(dict.fromkeys(terms))


def _matches_game(game_name, query):
    normalized_name = _normalize_search_text(game_name)
    return any(term in normalized_name for term in _search_terms(query))


def _search_actions_keyboard():
    kb = InlineKeyboardBuilder()
    kb.button(text="🔎 Новый поиск", callback_data="games:search")
    kb.button(text="📚 Весь каталог", callback_data="games:0")
    kb.adjust(2)
    return kb.as_markup()


def _filter_menu_text(data):
    max_price = data.get("max_price")
    price_label = "без ограничения" if max_price is None else "{} ₽".format(max_price)
    text_query = data.get("text_query") or "не задан"
    text = (
        "🔧 <b>Фильтры перед показом</b>\n\n"
        "Максимальная цена: <b>{}</b>\n"
        "Только онлайн-продавцы: <b>{}</b>\n"
        "Только автоматическая выдача: <b>{}</b>\n"
        "Сервер/текст в описании: <b>{}</b>\n\n"
        "Включи нужные условия и нажми «Применить фильтры»."
    ).format(
        escape(price_label),
        "да" if data.get("online_only") else "нет",
        "да" if data.get("auto_only") else "нет",
        escape(str(text_query)),
    )

    definitions = data.get("category_filters", [])
    if definitions:
        text += "\n\n<b>Фильтры выбранной категории:</b>"
        for definition in definitions:
            value = (data.get("lot_filters") or {}).get(definition["name"])
            text += "\n• <b>{}</b>: {}".format(
                escape(str(definition["label"])),
                escape(_category_filter_summary(definition, value)),
            )
    else:
        text += "\n\nУ этой категории нет дополнительных фильтров FunPay."
    return text


def _filter_menu_keyboard(data):
    kb = InlineKeyboardBuilder()
    price = data.get("max_price")
    price_text = "Без ограничения" if price is None else "до {} ₽".format(price)
    kb.button(text="💰 Цена: {}".format(price_text), callback_data="filters:price")
    kb.button(
        text="👤 Онлайн: {}".format("да" if data.get("online_only") else "нет"),
        callback_data="filters:online",
    )
    kb.button(
        text="⚡ Авто-выдача: {}".format("да" if data.get("auto_only") else "нет"),
        callback_data="filters:auto",
    )
    kb.button(
        text="🔎 Сервер/описание: {}".format(
            str(data.get("text_query") or "не задан")[:30]
        ),
        callback_data="filters:text",
    )
    for index, definition in enumerate(data.get("category_filters", [])):
        selected = (data.get("lot_filters") or {}).get(definition["name"])
        label = "{}: {}".format(
            definition["label"],
            _category_filter_summary(definition, selected),
        )
        kb.button(text="🎮 {}".format(label[:56]), callback_data="lotfilter:{}".format(index))
    kb.button(text="✅ Применить фильтры", callback_data="filters:apply")
    kb.button(text="⬅️ Отмена", callback_data="games:0")
    kb.adjust(1)
    return kb.as_markup()


def _category_filter_summary(definition, selected):
    if not selected:
        return "не задан"
    kind = selected.get("kind")
    if kind == "range":
        lower = selected.get("min")
        upper = selected.get("max")
        if lower is not None and upper is not None:
            return "{}–{}".format(lower, upper)
        if lower is not None:
            return "от {}".format(lower)
        if upper is not None:
            return "до {}".format(upper)
        return "не задан"
    if kind == "boolean":
        return "да"
    return str(selected.get("option_label") or selected.get("value") or "не задан")


def _stored_lot_filters_summary(lot_filters):
    parts = []
    for selected in lot_filters.values():
        if not isinstance(selected, dict):
            continue
        label = str(selected.get("label", "Фильтр"))
        kind = selected.get("kind")
        if kind == "range":
            lower, upper = selected.get("min"), selected.get("max")
            value = "{}–{}".format(lower if lower is not None else "…", upper if upper is not None else "…")
        elif kind == "boolean":
            value = "да"
        else:
            value = str(selected.get("option_label") or selected.get("value") or "")
        parts.append("{}: {}".format(label, value))
    return "; ".join(parts)[:180]


def _watch_list_back_keyboard():
    kb = InlineKeyboardBuilder()
    kb.button(text="🔔 Мои отслеживания", callback_data="watch:list")
    kb.button(text="📚 К списку игр", callback_data="games:0")
    kb.adjust(1)
    return kb.as_markup()


def _back_to_games_keyboard():
    kb = InlineKeyboardBuilder()
    kb.button(text="⬅️ К списку игр", callback_data="games:0")
    return kb.as_markup()
