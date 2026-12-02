import re
import time
from typing import Dict, List, Optional
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from funpay_parser.client import FunPayClient


_GAMES_CACHE: Optional[List[Dict[str, str]]] = None
_GAMES_CACHE_TIME = 0.0
_GAMES_CACHE_TTL = 300


def _route_from_href(href: str) -> Optional[str]:
    path = urlparse(href).path
    match = re.fullmatch(r"/(lots|chips)/(\d+)/?", path)
    if not match:
        return None
    return "/{}/{}/".format(match.group(1), match.group(2))


def parse_games(html: str) -> List[Dict[str, str]]:
    """Извлекает игры и маршрут первой категории на FunPay."""
    soup = BeautifulSoup(html, "lxml")
    found = {}

    for node in soup.select(".game-title[data-id]"):
        game_id = node.get("data-id", "").strip()
        link = node.select_one('a[href*="/lots/"], a[href*="/chips/"]')
        if not link:
            continue

        route = _route_from_href(link.get("href", ""))
        name = link.get_text(" ", strip=True)
        if game_id.isdigit() and route and name:
            route_type, route_id = route.strip("/").split("/", 1)
            found[game_id] = {
                "id": game_id,
                "category_id": route_id,
                "route": route,
                "route_type": route_type,
                "route_id": route_id,
                "name": name,
            }

    return list(found.values())


async def get_games() -> List[Dict[str, str]]:
    """Загружает каталог игр; кэш снижает число повторных запросов к FunPay."""
    global _GAMES_CACHE, _GAMES_CACHE_TIME

    now = time.time()
    if _GAMES_CACHE is not None and now - _GAMES_CACHE_TIME < _GAMES_CACHE_TTL:
        return [dict(game) for game in _GAMES_CACHE]

    async with FunPayClient() as client:
        html = await client.get_text("/")

    games = parse_games(html)
    if games:
        _GAMES_CACHE = games
        _GAMES_CACHE_TIME = now
    return [dict(game) for game in games]
