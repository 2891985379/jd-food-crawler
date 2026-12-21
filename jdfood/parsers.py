import html
import json
import re
import statistics
from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Optional, Tuple


JSONP_PREFIX_RE = re.compile(r"^[^(]*\(")
IMAGE_URL_PATTERNS = [
    re.compile(r"background-image\s*:\s*url\(\s*['\"]?([^'\")]+)", re.I),
    re.compile(
        r"<img[^>]+(?:data-src|data-lazyload|src)=['\"]([^'\"]+)",
        re.I,
    ),
]
MINI_IMAGES_RE = re.compile(
    r"id=['\"]zbViewWeChatMiniImages['\"][^>]*value=['\"]([^'\"]+)", re.I
)


def parse_jsonp(text: str) -> Any:
    stripped = text.strip().lstrip("\ufeff")
    start = stripped.find("{")
    if start < 0:
        raise ValueError("JSONP payload does not contain an object")

    depth = 0
    quote = None
    escaped = False
    end = None
    for index in range(start, len(stripped)):
        char = stripped[index]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in "\"'":
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                end = index + 1
                break

    if end is None:
        raise ValueError("JSONP payload contains an incomplete object")
    return json.loads(stripped[start:end])


def normalize_image_url(url: str) -> str:
    value = html.unescape(url.strip().strip("'\""))
    if value.startswith("//"):
        return "https:" + value
    if value.startswith("/"):
        return "https://img30.360buyimg.com" + value
    if value.startswith("jfs/"):
        return "https://img30.360buyimg.com/sku/" + value
    if value.startswith("http://") or value.startswith("https://"):
        return value
    return "https://" + value


def extract_desc_image_urls(desc_html: str) -> List[str]:
    found: List[str] = []
    for pattern in IMAGE_URL_PATTERNS:
        for match in pattern.finditer(desc_html):
            found.append(match.group(1))

    mini_match = MINI_IMAGES_RE.search(desc_html)
    if mini_match:
        found.extend(part.strip() for part in mini_match.group(1).split(","))

    result: List[str] = []
    seen = set()
    for raw_url in found:
        if not raw_url:
            continue
        normalized = normalize_image_url(raw_url)
        if normalized not in seen:
            seen.add(normalized)
            result.append(normalized)
    return result


def compact_text(text: str) -> str:
    value = text.replace("\u3000", " ")
    value = re.sub(r"\s+", " ", value)
    value = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", value)
    value = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[，。；：、（）()])", "", value)
    value = re.sub(r"(?<=[，。；：、（）()])\s+(?=[\u4e00-\u9fff])", "", value)
    return value.strip()


def _flatten_words(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    words: List[Dict[str, Any]] = []
    for line in result.get("lines") or []:
        line_words = line.get("words") or []
        if line_words:
            words.extend(line_words)
        elif line.get("text"):
            words.append(
                {
                    "text": line["text"],
                    "x": 0.0,
                    "y": 0.0,
                    "width": float(result.get("width") or 1),
                    "height": 16.0,
                }
            )
    return words


def _cluster_rows(words: Iterable[Dict[str, Any]], tolerance: Optional[float] = None) -> List[Dict[str, Any]]:
    items = [word for word in words if str(word.get("text", "")).strip()]
    if not items:
        return []

    heights = [float(word.get("height") or 16.0) for word in items]
    row_tolerance = tolerance or max(6.0, statistics.median(heights) * 0.55)
    ordered = sorted(
        items,
        key=lambda word: (
            float(word.get("y") or 0.0) + float(word.get("height") or 16.0) / 2.0,
            float(word.get("x") or 0.0),
        ),
    )

    rows: List[Dict[str, Any]] = []
    for word in ordered:
        center_y = float(word.get("y") or 0.0) + float(word.get("height") or 16.0) / 2.0
        if not rows or abs(center_y - rows[-1]["center_y"]) > row_tolerance:
            rows.append({"center_y": center_y, "words": [word]})
        else:
            rows[-1]["words"].append(word)
            row_words = rows[-1]["words"]
            rows[-1]["center_y"] = statistics.mean(
                float(item.get("y") or 0.0) + float(item.get("height") or 16.0) / 2.0
                for item in row_words
            )

    for row in rows:
        row["words"].sort(key=lambda word: float(word.get("x") or 0.0))
        row["text"] = "".join(str(word.get("text", "")) for word in row["words"])
        row["min_x"] = min(float(word.get("x") or 0.0) for word in row["words"])
    rows.sort(key=lambda row: row["center_y"])
    return rows


INGREDIENT_STOP_WORDS = (
    "营养成分表",
    "产品标准",
    "执行标准",
    "生产许可",
    "贮存条件",
    "储存条件",
    "保质期",
    "净含量",
    "产地",
    "生产日期",
    "食用方法",
    "温馨提示",
    "注意事项",
)


def _normalize_ingredient_text(text: str) -> str:
    value = text.replace("．", ".").replace("％", "%")
    value = value.replace("冫", ">")
    replacements = [
        ("植物氵由", "植物油"),
        ("氵由", "油"),
        ("精炼子油", "精炼菜籽油"),
        ("白唐", "白砂糖"),
        ("宁蒙", "柠檬"),
        ("叔油", "藤椒油"),
        ("鸡精调嚇斗", "鸡精调味料"),
        ("鸡精调嚇料", "鸡精调味料"),
        ("嚇青", "味精"),
        ("香斗", "香辛料"),
        ("（冫90%）", "（>90%）"),
        ("（冫1%）", "（>1%）"),
        ("（>900/0)", "（>90%）"),
        ("(>900/0)", "(>90%)"),
    ]
    for source, target in replacements:
        value = value.replace(source, target)
    value = re.sub(r"白砂(?=[，,、。/])", "白砂糖", value)
    value = re.sub(r"鸡精调(?=[，,、。/]|$)", "鸡精调味料", value)
    return value


def extract_ingredients(result: Dict[str, Any]) -> Tuple[str, str]:
    rows = _cluster_rows(_flatten_words(result))
    for index, row in enumerate(rows):
        row_text = compact_text(row["text"])
        match = re.search(r"配料表|配料信息|配料(?=[：:])", row_text)
        if not match and row_text in ("配料", "配料表", "配料信息"):
            match = re.match(r"配料(?:表|信息)?", row_text)
        if not match:
            continue

        parts: List[str] = []
        first = row_text[match.end() :].lstrip(":：")
        if first:
            parts.append(first)
        for next_row in rows[index + 1 :]:
            next_text = compact_text(next_row["text"])
            if any(stop in next_text for stop in INGREDIENT_STOP_WORDS):
                break
            if next_text:
                parts.append(next_text)
            if len("".join(parts)) >= 500:
                break

        ingredients = _normalize_ingredient_text("".join(parts).strip(" :：,，;；"))
        if (
            ingredients
            and len(ingredients) <= 12
            and len(ingredients) % 2 == 0
            and ingredients[: len(ingredients) // 2] == ingredients[len(ingredients) // 2 :]
        ):
            ingredients = ingredients[: len(ingredients) // 2]
        if ingredients:
            return ingredients, str(result.get("source_image") or result.get("image") or "")

    raw = compact_text(str(result.get("text") or ""))
    match = re.search(r"(?:配料表|配料信息|配料[：:])(.{4,500})", raw)
    if match:
        value = match.group(1)
        cut_positions = [value.find(stop) for stop in INGREDIENT_STOP_WORDS if stop in value]
        if cut_positions:
            value = value[: min(cut_positions)]
        return _normalize_ingredient_text(value.strip(" :：,，;；")), str(
            result.get("source_image") or result.get("image") or ""
        )
    return "", ""


def _parse_number(text: str) -> Optional[float]:
    normalized = (
        text.replace("O", "0")
        .replace("o", "0")
        .replace("，", ".")
        .replace("．", ".")
        .replace("·", ".")
        .replace("•", ".")
        .replace(",", ".")
    )
    match = re.search(r"\d+(?:\.\d+)?", normalized)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def _parse_nutrition_value(text: str) -> Tuple[Optional[str], Optional[float]]:
    normalized = compact_text(text)
    if re.search(r"千焦|kJ|kj|k」|千卡|kcal", normalized, re.I):
        return "energy", _parse_number(normalized)
    if re.search(r"毫克|mg|亳克|毫克", normalized, re.I):
        return "mg", _parse_number(normalized)
    if re.search(r"克|g", normalized, re.I):
        return "g", _parse_number(normalized)
    return None, _parse_number(normalized)


def _normalize_label(text: str) -> str:
    value = compact_text(text)
    replacements = {
        "顺目": "项目",
        "舵量": "能量",
        "月旨肪": "脂肪",
        "脂防": "脂肪",
        "炭水化合物": "碳水化合物",
        "碳水化台物": "碳水化合物",
    }
    for source, target in replacements.items():
        value = value.replace(source, target)
    return value


def _nutrition_from_columns(result: Dict[str, Any]) -> Dict[str, Optional[float]]:
    words = _flatten_words(result)
    if not words:
        return {}

    header_row = None
    for row in _cluster_rows(words):
        row_text = compact_text(row["text"])
        if "每" in row_text and "100" in row_text:
            header_row = row
            break
    if header_row is None:
        return {}

    header_y = header_row["center_y"]
    header_words = header_row["words"]
    value_header_words = [
        word
        for word in header_words
        if "每" in compact_text(str(word.get("text") or ""))
        or "100" in compact_text(str(word.get("text") or ""))
    ]
    if not value_header_words:
        return {}
    value_x = min(float(word.get("x") or 0.0) for word in value_header_words)

    nrv_candidates = []
    for word in words:
        text = compact_text(str(word.get("text") or ""))
        center_y = float(word.get("y") or 0.0) + float(word.get("height") or 16.0) / 2.0
        center_x = float(word.get("x") or 0.0) + float(word.get("width") or 0.0) / 2.0
        if (
            abs(center_y - header_y) <= 25.0
            and center_x > value_x + 140.0
            and re.search(r"NRV|参考|营养|值", text, re.I)
        ):
            nrv_candidates.append(word)
    nrv_x = (
        min(float(word.get("x") or 0.0) for word in nrv_candidates)
        if nrv_candidates
        else value_x + 250.0
    )

    footnote_y = None
    for row in _cluster_rows(words):
        text = compact_text(row["text"])
        if row["center_y"] > header_y and any(
            marker in text for marker in ("儿童", "青少年", "盐油糖")
        ):
            footnote_y = row["center_y"]
            break
    max_y = (
        footnote_y - 5.0
        if footnote_y
        else max(
            float(word.get("y") or 0.0) + float(word.get("height") or 16.0) / 2.0
            for word in words
        )
        + 1.0
    )

    table_words = []
    for word in words:
        center_y = float(word.get("y") or 0.0) + float(word.get("height") or 16.0) / 2.0
        if header_y - 12.0 <= center_y <= max_y:
            table_words.append(word)

    value_boundary = value_x - max(35.0, (nrv_x - value_x) * 0.25)
    nrv_boundary = nrv_x - max(25.0, (nrv_x - value_x) * 0.15)

    value_words = []
    label_words = []
    for word in table_words:
        center_x = float(word.get("x") or 0.0) + float(word.get("width") or 0.0) / 2.0
        if center_x >= value_boundary and center_x < nrv_boundary:
            value_words.append(word)
        elif center_x < value_boundary:
            label_words.append(word)

    value_rows = _cluster_rows(value_words)
    parsed_values: List[Tuple[str, float]] = []
    for row in value_rows:
        row_text = row["text"]
        if re.search(r"每\s*100|项目|NRV", row_text, re.I):
            continue
        unit, number = _parse_nutrition_value(row_text)
        if number is not None and unit:
            parsed_values.append((unit, number))

    label_rows = _cluster_rows(label_words)
    labels = [_normalize_label(row["text"]) for row in label_rows]
    has_sugar = any(re.fullmatch(r"糖", label) or label.startswith("糖") for label in labels)

    nutrition: Dict[str, Optional[float]] = {}
    ordered_keys: List[str] = []
    if len(parsed_values) == 7 or has_sugar and len(parsed_values) >= 7:
        ordered_keys = [
            "energy_kj",
            "protein_g",
            "fat_g",
            "saturated_fat_g",
            "carbohydrate_g",
            "sugar_g",
            "sodium_mg",
        ]
    elif len(parsed_values) >= 6:
        ordered_keys = [
            "energy_kj",
            "protein_g",
            "fat_g",
            "saturated_fat_g",
            "carbohydrate_g",
            "sodium_mg",
        ]
    elif len(parsed_values) == 5:
        ordered_keys = ["energy_kj", "protein_g", "fat_g", "carbohydrate_g", "sodium_mg"]
    elif len(parsed_values) == 4:
        ordered_keys = ["energy_kj", "protein_g", "fat_g", "sodium_mg"]

    if ordered_keys:
        for key, (_, number) in zip(ordered_keys, parsed_values):
            nutrition[key] = number
    return nutrition


def _nutrition_from_regex(result: Dict[str, Any]) -> Dict[str, Optional[float]]:
    raw = compact_text(str(result.get("text") or ""))
    patterns = {
        "energy_kj": r"(?:能量|舵量)(?:(?!营养|蛋白|脂肪|碳水|钠).){0,16}?(\d+(?:[.．]\d+)?)\s*(?:千焦|kJ|kj|千卡|kcal)",
        "protein_g": r"蛋白质(?:(?!能量|脂肪|碳水|钠).){0,16}?(\d+(?:[.．]\d+)?)\s*(?:克|g)",
        "fat_g": r"(?<!饱和)脂肪(?:(?!能量|蛋白|碳水|钠).){0,16}?(\d+(?:[.．]\d+)?)\s*(?:克|g)",
        "saturated_fat_g": r"饱和脂肪(?:(?!能量|蛋白|碳水|钠).){0,16}?(\d+(?:[.．]\d+)?)\s*(?:克|g)",
        "carbohydrate_g": r"碳水化合物(?:(?!能量|蛋白|脂肪|钠).){0,16}?(\d+(?:[.．]\d+)?)\s*(?:克|g)",
        "sugar_g": r"(?:^|[^碳])糖(?:(?!能量|蛋白|脂肪|碳水|钠).){0,16}?(\d+(?:[.．]\d+)?)\s*(?:克|g)",
        "sodium_mg": r"钠(?:(?!能量|蛋白|脂肪|碳水).){0,16}?(\d+(?:[.．]\d+)?)\s*(?:毫克|mg|亳克)",
    }
    nutrition: Dict[str, Optional[float]] = {}
    for key, pattern in patterns.items():
        match = re.search(pattern, raw, re.I)
        if match:
            nutrition[key] = _parse_number(match.group(1))
    return nutrition


def _correct_nutrition_with_nrv(
    result: Dict[str, Any],
    nutrition: Dict[str, Optional[float]],
) -> Dict[str, Optional[float]]:
    corrected = dict(nutrition)
    specifications = [
        ("energy_kj", r"能量.*?(\d+(?:[.．·]\d+)?)\s*(?:千焦|kJ|kj).*?(\d+(?:[.．·]\d+)?)\s*[%％]", 8400.0),
        ("protein_g", r"蛋白质.*?(\d+(?:[.．·]\d+)?)\s*(?:克|g).*?(\d+(?:[.．·]\d+)?)\s*[%％]", 60.0),
        ("fat_g", r"(?<!饱和)脂肪.*?(\d+(?:[.．·]\d+)?)\s*(?:克|g).*?(\d+(?:[.．·]\d+)?)\s*[%％]", 60.0),
        ("saturated_fat_g", r"饱和脂肪.*?(\d+(?:[.．·]\d+)?)\s*(?:克|g).*?(\d+(?:[.．·]\d+)?)\s*[%％]", 20.0),
        ("carbohydrate_g", r"碳水化合物.*?(\d+(?:[.．·]\d+)?)\s*(?:克|g).*?(\d+(?:[.．·]\d+)?)\s*[%％]", 300.0),
        ("sodium_mg", r"钠.*?(\d+(?:[.．·]\d+)?)\s*(?:毫克|mg|亳克).*?(\d+(?:[.．·]\d+)?)\s*[%％]", 2000.0),
    ]

    for row in _cluster_rows(_flatten_words(result)):
        text = compact_text(row["text"])
        for key, pattern, reference in specifications:
            match = re.search(pattern, text, re.I)
            if not match:
                continue
            value = _parse_number(match.group(1))
            percent = _parse_number(match.group(2))
            if value is None or percent is None or percent <= 0:
                continue
            expected = reference * percent / 100.0
            if value <= 0:
                corrected[key] = None
                continue
            if expected > 0:
                ratio = value / expected
                for factor in (0.01, 0.1, 10.0, 100.0):
                    adjusted = value / factor
                    if abs(adjusted - expected) / expected <= 0.25:
                        corrected[key] = adjusted
                        break
    return corrected


def extract_nutrition(result: Dict[str, Any]) -> Tuple[Dict[str, Optional[float]], str]:
    nutrition = _nutrition_from_columns(result)
    fallback = _nutrition_from_regex(result)
    for key, value in fallback.items():
        if nutrition.get(key) is None and value is not None:
            nutrition[key] = value
    nutrition = _correct_nutrition_with_nrv(result, nutrition)

    rows = _cluster_rows(_flatten_words(result))
    start_index = None
    for index, row in enumerate(rows):
        text = compact_text(row["text"])
        if "营养成分表" in text or ("项目" in text and "NRV" in text.upper()):
            start_index = index
            break

    raw_parts: List[str] = []
    if start_index is not None:
        for row in rows[start_index:]:
            text = compact_text(row["text"])
            if any(marker in text for marker in ("儿童", "青少年", "盐油糖")) and len(raw_parts) > 1:
                break
            raw_parts.append(text)
            if len(raw_parts) >= 16:
                break
    elif nutrition:
        raw_parts = [compact_text(str(result.get("text") or ""))[:500]]

    return nutrition, " | ".join(part for part in raw_parts if part)


def ean_is_valid(value: str) -> bool:
    if not value.isdigit() or len(value) not in (8, 12, 13, 14):
        return False
    digits = [int(char) for char in value]
    body = digits[:-1]
    check = digits[-1]
    total = 0
    for index, digit in enumerate(reversed(body)):
        weight = 3 if index % 2 == 0 else 1
        total += digit * weight
    return (10 - total % 10) % 10 == check


def extract_ean13_barcodes(
    value: str,
    sku_id: str = "",
    require_china_prefix: bool = False,
) -> List[str]:
    barcodes: List[str] = []
    for part in re.split(r"[;,|\s]+", str(value or "").strip()):
        digits = "".join(char for char in part if char.isdigit())
        if (
            len(digits) != 13
            or (require_china_prefix and not digits.startswith("69"))
            or digits == str(sku_id)
            or len(set(digits)) == 1
            or not ean_is_valid(digits)
        ):
            continue
        if digits not in barcodes:
            barcodes.append(digits)
    return barcodes


def extract_69_barcodes(value: str, sku_id: str = "") -> List[str]:
    return extract_ean13_barcodes(
        value,
        sku_id=sku_id,
        require_china_prefix=True,
    )


def _extract_json_object_at(text: str, start: int) -> Dict[str, Any]:
    if start < 0 or start >= len(text) or text[start] != "{":
        return {}

    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                try:
                    value = json.loads(text[start : index + 1])
                except (TypeError, ValueError):
                    return {}
                return value if isinstance(value, dict) else {}
    return {}


def extract_jd_mobile_product(page_text: str, sku_id: str = "") -> Dict[str, Any]:
    marker_match = re.search(r"window\._itemInfo\s*=\s*\(", page_text)
    if not marker_match:
        return {}
    marker_pos = marker_match.start()
    product_pos = page_text.find('"product":', marker_pos)
    if product_pos < 0:
        return {}
    start = page_text.find("{", product_pos + len('"product":'))
    if start < 0:
        return {}

    product = _extract_json_object_at(page_text, start)
    if sku_id and str(product.get("skuId")) != str(sku_id):
        return {}
    return product


def extract_jd_mobile_item_only(
    page_text: str,
    sku_id: str = "",
) -> Dict[str, Any]:
    marker_match = re.search(r"window\._itemOnly\s*=\s*\(", page_text)
    if not marker_match:
        return {}
    start = page_text.find("{", marker_match.end())
    payload = _extract_json_object_at(page_text, start)
    item = payload.get("item")
    if not isinstance(item, dict):
        return {}
    if sku_id and str(item.get("skuId")) != str(sku_id):
        return {}
    return payload


def extract_jd_mobile_variants(
    page_text: str,
    sku_id: str = "",
) -> List[Dict[str, str]]:
    payload = extract_jd_mobile_item_only(page_text, sku_id=sku_id)
    item = payload.get("item") if payload else None
    if not isinstance(item, dict):
        return []

    base_name = str(item.get("skuName") or "").strip()
    variants: List[Dict[str, str]] = []
    seen = set()
    for entry in item.get("newColorSize") or []:
        if not isinstance(entry, dict):
            continue
        variant_sku = str(entry.get("skuId") or "").strip()
        if not variant_sku.isdigit() or variant_sku in seen:
            continue
        seen.add(variant_sku)

        labels: List[str] = []
        for key, value in entry.items():
            if key in {
                "imagePath",
                "skuId",
                "sizeSequence",
                "specSequence",
                "colorSequence",
                "sequenceNo1",
                "sequenceNo2",
                "sequenceNo3",
            }:
                continue
            text = str(value or "").strip()
            if text and text not in labels:
                labels.append(text)
        variants.append(
            {
                "sku_id": variant_sku,
                "name": base_name,
                "variant": " / ".join(labels),
            }
        )
    return variants


def extract_barcode(results: Iterable[Dict[str, Any]]) -> str:
    texts = [compact_text(str(result.get("text") or "")) for result in results]
    combined = " ".join(texts)

    keyword_pattern = re.compile(
        r"(?:商品条码|条形码|条码|EAN|GTIN)[^0-9]{0,16}([0-9][0-9\s-]{7,19}[0-9])",
        re.I,
    )
    for match in keyword_pattern.finditer(combined):
        candidate = re.sub(r"\D", "", match.group(1))
        if ean_is_valid(candidate):
            return candidate

    standalone_pattern = re.compile(r"(?<!\d)(69[0-9\s-]{10,18}[0-9])(?!\d)")
    for match in standalone_pattern.finditer(combined):
        candidate = re.sub(r"\D", "", match.group(1))
        if len(candidate) == 13 and ean_is_valid(candidate):
            return candidate
    return ""


def score_ocr_result(result: Dict[str, Any]) -> int:
    ingredients, _ = extract_ingredients(result)
    nutrition, _ = extract_nutrition(result)
    barcode = extract_barcode([result])
    score = 0
    if ingredients:
        score += min(len(ingredients), 160)
    score += _nutrition_quality(nutrition)
    if barcode:
        score += 200
    compact = compact_text(str(result.get("text") or ""))
    if "配料" in compact:
        score += 30
    if "营养成分表" in compact:
        score += 30
    return score


def _nutrition_quality(nutrition: Dict[str, Optional[float]]) -> int:
    score = 0
    required_positive = ("energy_kj", "protein_g", "fat_g", "carbohydrate_g", "sodium_mg")
    for key, value in nutrition.items():
        if value is None:
            continue
        score += 60
        if key in required_positive and value <= 0:
            score -= 180
        if key == "sodium_mg" and 0 < value < 10:
            score -= 120
    return score


def _merge_nutrition_results(results: List[Dict[str, Any]]) -> Dict[str, Optional[float]]:
    candidates: Dict[str, List[Tuple[float, int]]] = defaultdict(list)
    for result in results:
        nutrition, _ = extract_nutrition(result)
        quality = _nutrition_quality(nutrition)
        for key, value in nutrition.items():
            if value is not None:
                candidates[key].append((float(value), quality))

    merged: Dict[str, Optional[float]] = {}
    for key, values in candidates.items():
        usable = values
        if key == "sodium_mg":
            strong = [item for item in values if item[0] >= 10.0]
            if strong:
                usable = strong
        else:
            positive = [item for item in values if item[0] > 0]
            if positive:
                usable = positive

        if len(usable) > 1:
            numeric_values = [value for value, _ in usable]
            smallest = min(numeric_values)
            largest = max(numeric_values)
            if smallest > 0 and 8.0 <= largest / smallest <= 12.0:
                usable = [item for item in usable if item[0] <= smallest * 2.0]

        rounded = [round(value, 4) for value, _ in usable]
        counts = Counter(rounded)
        max_count = max(counts.values())
        best_value = None
        best_quality = -10**9
        for value, quality in usable:
            rounded_value = round(value, 4)
            if counts[rounded_value] == max_count and quality > best_quality:
                best_value = value
                best_quality = quality
        merged[key] = best_value
    return merged


def extract_fields_from_ocr(results: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    result_list = list(results)
    best_ingredients = ""
    ingredients_source = ""
    best_nutrition: Dict[str, Optional[float]] = {}
    nutrition_raw = ""
    best_score = -1
    best_image = ""

    for result in result_list:
        ingredients, source = extract_ingredients(result)
        if len(ingredients) > len(best_ingredients):
            best_ingredients = ingredients
            ingredients_source = source

        nutrition, raw = extract_nutrition(result)
        nutrition_quality = _nutrition_quality(nutrition)
        current_count = sum(1 for value in best_nutrition.values() if value is not None)
        current_quality = _nutrition_quality(best_nutrition)
        nutrition_count = sum(1 for value in nutrition.values() if value is not None)
        if (nutrition_count, nutrition_quality) > (current_count, current_quality) or (
            nutrition_count == current_count
            and nutrition_quality == current_quality
            and len(raw) > len(nutrition_raw)
        ):
            best_nutrition = nutrition
            nutrition_raw = raw

        score = score_ocr_result(result)
        if score > best_score:
            best_score = score
            best_image = str(result.get("source_image") or result.get("image") or "")

    merged_nutrition = _merge_nutrition_results(result_list)
    if merged_nutrition:
        best_nutrition = merged_nutrition

    return {
        "ingredients": best_ingredients,
        "ingredient_source_image": ingredients_source,
        "nutrition": best_nutrition,
        "nutrition_raw": nutrition_raw,
        "barcode": extract_barcode(result_list),
        "best_ocr_image": best_image,
        "ocr_score": best_score,
    }
