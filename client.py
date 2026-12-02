import aiohttp

BASE_URL = "https://funpay.com/"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}

class FunPayClient:
    def __init__(self, total_timeout=25):
        self.timeout = aiohttp.ClientTimeout(total=total_timeout)
        self.session = None

    async def __aenter__(self):
        self.session = aiohttp.ClientSession(
            headers=HEADERS,
            cookies={"locale": "ru", "cy": "rub"},
            timeout=self.timeout,
        )
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if self.session:
            await self.session.close()

    async def get_text(self, path=""):
        url = path if path.startswith("http") else BASE_URL.rstrip("/") + "/" + path.lstrip("/")
        async with self.session.get(url) as response:
            response.raise_for_status()
            return await response.text()
