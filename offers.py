import re
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from funpay_parser.client import FunPayClient


BASE_URL = "https://funpay.com/"


def _parse_price(value: str) -> Optional[Decimal]:
    value = value.replace("\xa0", " ").replace("\u202f", " ")
    match = re.search(r"\d[\d\s.,]*", value)
    if not match:
        return None

    number = match.group(0).replace(" ", "")
    if "," in number and "." in number:
        if number.rfind(",") > number.rfind("."):
            number = number.replace(".", "").replace(",", ".")
        else:
            number = number.replace(",", "")
    elif "," in number:
        number = number.replace(",", ".")

    try:
        price = Decimal(number)
    except InvalidOperation:
        return None
    return price if price.is_finite() and price >= 0 else None


def parse_offers(
    html: str,
) -> List[Dict[str, object]]:
    """Reads public offer rows, including fields used by category filters."""
    soup = BeautifulSoup(html, "lxml")
    found = {}

    for row in soup.select(".tc-item[href]"):
        price_node = row.select_one(".tc-price")
        if not price_node:
            continue

        price_text = price_node.get_text(" ", strip=True)
        price = _parse_price(price_text)
        if price is None:
            continue

        unit_node = price_node.select_one(".unit")
        currency = unit_node.get_text(" ", strip=True) if unit_node else ""
        if not currency:
            for symbol in ("₽", "€", "$", "£"):
                if symbol in price_text:
                    currency = symbol
                    break

        href = urljoin(BASE_URL, row.get("href", ""))
        if urlparse(href).hostname not in ("funpay.com", "www.funpay.com"):
            continue

        title_node = row.select_one(".tc-desc-text")
        seller_node = row.select_one(".media-user-name")
        server_node = row.select_one(".tc-server")
        amount_node = row.select_one(".tc-amount")

        title = title_node.get_text(" ", strip=True) if title_node else ""
        if not title:
            details = []
            if amount_node:
                details.append(amount_node.get_text(" ", strip=True))
            if server_node:
                details.append(server_node.get_text(" ", strip=True))
            title = " · ".join(details) or "Предложение FunPay"

        seller = seller_node.get_text(" ", strip=True) if seller_node else ""
        server = server_node.get_text(" ", strip=True) if server_node else ""
        seller_id = str(row.get("data-user", ""))
        if not seller_id.isdigit():
            seller_link = row.select_one('a[href*="/users/"]')
            match = re.search(r"/users/(\d+)/?", seller_link.get("href", "")) if seller_link else None
            seller_id = match.group(1) if match else ""
        found[href] = {
            "title": title,
            "seller": seller,
            "seller_id": seller_id,
            "seller_url": "{}users/{}/".format(BASE_URL, seller_id) if seller_id else "",
            "server": server,
            "price": price,
            "price_text": price_text,
            "currency": currency,
            "online": row.get("data-online") == "1"
            or row.select_one(".media-user.online") is not None,
            "auto_delivery": row.get("data-auto") == "1"
            or row.select_one(".auto-dlv-icon") is not None
            or "offer-auto" in row.get("class", []),
            "fields": {
                key[5:]: str(value)
                for key, value in row.attrs.items()
                if key.startswith("data-f-") or key == "data-server"
            },
            "url": href,
        }

    return sorted(found.values(), key=lambda offer: offer["price"])


async def get_offers(
    route: str,
    max_price: Optional[Decimal] = None,
) -> List[Dict[str, object]]:
    """Downloads public offers for one category and applies the price limit."""
    if not re.fullmatch(r"/(lots|chips)/\d+/?", route):
        raise ValueError("Некорректный маршрут категории")

    # Some FunPay categories contain thousands of offers and return large HTML.
    async with FunPayClient(total_timeout=60) as client:
        html = await client.get_text(route)

    offers = parse_offers(html)
    currencies = {offer["currency"] for offer in offers if offer["currency"]}
    # Fail closed if the page does not confirm the currency: comparing a RUB
    # ceiling against an unknown currency could hide or show the wrong offers.
    if offers and currencies != {"₽"}:
        raise RuntimeError("FunPay не показал цены в рублях")

    if max_price is not None:
        offers = [offer for offer in offers if offer["price"] <= max_price]
    return offers


def apply_offer_filters(offers, filters):
    max_price_text = filters.get("max_price")
    max_price = Decimal(max_price_text) if max_price_text else None
    text_query = _normalize_filter_text(filters.get("text_query", ""))
    online_only = bool(filters.get("online_only"))
    auto_only = bool(filters.get("auto_only"))
    lot_filters = filters.get("lot_filters") or {}

    selected = []
    for offer in offers:
        if max_price is not None and offer["price"] > max_price:
            continue
        if online_only and not offer["online"]:
            continue
        if auto_only and not offer["auto_delivery"]:
            continue
        if not _matches_lot_filters(offer.get("fields", {}), lot_filters):
            continue
        haystack = _normalize_filter_text(" ".join(
            str(offer.get(key, ""))
            for key in ("title", "server", "seller")
        ))
        if text_query and text_query not in haystack:
            continue
        selected.append(offer)

    return selected


def _matches_lot_filters(field_values, lot_filters):
    for name, selected in lot_filters.items():
        if not isinstance(selected, dict):
            continue
        actual = field_values.get(name)
        if actual is None:
            return False

        kind = selected.get("kind")
        if kind == "range":
            try:
                number = Decimal(str(actual).replace(",", "."))
                lower = selected.get("min")
                upper = selected.get("max")
                if lower is not None and number < Decimal(str(lower)):
                    return False
                if upper is not None and number > Decimal(str(upper)):
                    return False
            except (InvalidOperation, ValueError):
                return False
        elif kind == "boolean":
            if str(actual).casefold() not in ("1", "true", "*"):
                return False
        elif kind == "text":
            query = _normalize_filter_text(selected.get("value", ""))
            if query and query not in _normalize_filter_text(actual):
                return False
        else:
            expected = str(selected.get("value", "")).casefold()
            if str(actual).casefold() not in (expected, "*"):
                return False

    return True


def _normalize_filter_text(value):
    return "".join(char for char in str(value).casefold() if char.isalnum())
