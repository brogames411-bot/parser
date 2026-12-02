import re
from typing import Dict, List
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from funpay_parser.client import FunPayClient


def parse_categories(html: str) -> List[Dict[str, str]]:
    """Разбирает категории из вкладок counter-item на странице FunPay."""
    soup = BeautifulSoup(html, "lxml")
    found = {}

    for node in soup.select(
        'a.counter-item[href*="/lots/"], a.counter-item[href*="/chips/"]'
    ):
        path = urlparse(node.get("href", "")).path
        match = re.fullmatch(r"/(lots|chips)/(\d+)/?", path)
        name_node = node.select_one(".counter-param")
        count_node = node.select_one(".counter-value")

        if not match or not name_node:
            continue

        route_type = match.group(1)
        category_id = match.group(2)
        name = name_node.get_text(" ", strip=True)
        count = count_node.get_text(" ", strip=True) if count_node else ""
        if name:
            route = "/{}/{}/".format(route_type, category_id)
            found[route] = {
                "id": category_id,
                "route": route,
                "route_type": route_type,
                "name": name,
                "count": count,
            }

    return list(found.values())


async def get_categories(route: str) -> List[Dict[str, str]]:
    """Загружает категории игры по маршруту её первой категории FunPay."""
    if not re.fullmatch(r"/(lots|chips)/\d+/?", route):
        raise ValueError("Некорректный маршрут игры")

    async with FunPayClient() as client:
        html = await client.get_text(route)

    return parse_categories(html)
