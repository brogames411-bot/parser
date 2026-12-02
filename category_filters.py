import re
from typing import Dict, List

from bs4 import BeautifulSoup

from funpay_parser.client import FunPayClient


def _label_for_control(control, group, name):
    if group:
        label = group.select_one("label, .lot-field-title, .control-label")
        if label:
            text = label.get_text(" ", strip=True)
            if text:
                return text

        clone = BeautifulSoup(str(group), "lxml")
        for node in clone.select(
            ".lot-field-range-box, .lot-field-radio-box, select, input, button"
        ):
            node.decompose()
        text = clone.get_text(" ", strip=True)
        if text:
            return text

    if control.name == "select":
        first = control.select_one("option")
        if first:
            text = first.get_text(" ", strip=True)
            if text:
                return text

    key = name[2:] if name.startswith("f-") else name
    labels = {"type": "Тип предложения", "server": "Сервер"}
    return labels.get(key, key.replace("-", " ").capitalize())


def parse_category_filters(html: str) -> List[Dict[str, object]]:
    """Parses category-specific filters from the public FunPay page."""
    soup = BeautifulSoup(html, "lxml")
    container = soup.select_one(".showcase-filters")
    if not container:
        return []

    filters = []
    seen_names = set()

    for control in container.select(
        "input.lot-field-input[name], select[name]"
    ):
        name = control.get("name", "").strip()
        if not name or name in seen_names or control.has_attr("disabled"):
            continue

        group = control.find_parent(class_="lot-field")
        if not group:
            group = control.find_parent(class_="form-group")

        classes = control.get("class", [])
        field = {
            "name": name,
            "label": _label_for_control(control, group, name),
            "options": [],
        }

        if "range-value" in classes:
            field["kind"] = "range"
        elif "radio-box-value" in classes:
            field["kind"] = "choice"
            box = control.find_parent(class_="lot-field-radio-box")
            if box:
                for button in box.select("button[value]"):
                    value = str(button.get("value", ""))
                    label = button.get_text(" ", strip=True)
                    if value:
                        field["options"].append({"value": value, "label": label})
        elif control.name == "select":
            field["kind"] = "select"
            for option in control.select("option[value]"):
                value = str(option.get("value", ""))
                if not value or option.has_attr("disabled") or option.has_attr("data-url"):
                    continue
                field["options"].append(
                    {"value": value, "label": option.get_text(" ", strip=True)}
                )
        elif control.get("type") == "checkbox":
            field["kind"] = "boolean"
        else:
            field["kind"] = "text"

        if field["kind"] in ("range", "choice", "boolean", "text") or field["options"]:
            filters.append(field)
            seen_names.add(name)

    return filters


async def get_category_filters(route: str) -> List[Dict[str, object]]:
    if not re.fullmatch(r"/(lots|chips)/\d+/?", route):
        raise ValueError("Некорректный маршрут категории")

    async with FunPayClient(total_timeout=60) as client:
        html = await client.get_text(route)
    return parse_category_filters(html)
