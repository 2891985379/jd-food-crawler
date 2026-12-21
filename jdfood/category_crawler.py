import argparse
import csv
import json
import logging
import os
import random
import re
import sys
import time
from collections import defaultdict, deque
from datetime import datetime
from typing import Any, Dict, List, Optional

from lxml import html

from .http import create_session, get_text
from .packaged import EXCLUDED_NAME_KEYWORDS, SKU_RE, _extract_anchor_name
from .parsers import (
    extract_69_barcodes,
    extract_ean13_barcodes,
    extract_jd_mobile_item_only,
    extract_jd_mobile_product,
    extract_jd_mobile_variants,
)


CATEGORY_ORDER = ["方便面", "饼干", "坚果", "零食"]
MAX_QUEUE_PER_CATEGORY = 4000


CATEGORY_RANKING_KEYS = {
    "方便面": [
        "13201073a9972d1a431c",
        "13204a61f54379465c51",
        "1320bbf81269238d006b",
        "1320e2d26c6c23cca487",
        "132085e433c6be350f04",
        "1320fbf0902c20b0d9ec",
        "13206734f2abe61400c4",
        "6196eacae6868e95bc2d",
        "13209ef8b6eb62c96e51",
        "1320d6eed5d8f0e652bc",
        "1320e880a45d584a4467",
        "13206dea3f9ef123e32a",
        "1320329bd961a88f2b76",
        "1320feb4c2065e6d5c62",
        "13205ef7c1a55986f257",
        "13209faed3a3d956d21d",
        "132053097117537a02ec",
        "1320d490dc3183d04c5e",
    ],
    "饼干": [
        "13208a157d1e951389c0",
        "13205fcac2140d9f781a",
        "6196029c5e4dabd9ce7f",
        "1320e16dac83b57ac85f",
        "61962e031462d5ce544a",
        "132071a200cf10c85757",
        "1320d1e557c827abc3d1",
        "13209146cb263eab6c4e",
        "1320f03031b84fceef3f",
        "1320df100f5d08e976cb",
        "1320e69c43e4d324ea59",
        "13201c0a8b52ffa53c21",
        "1320fcb6a11e0090b3a0",
        "619601f31585aa9ebeff",
    ],
    "坚果": [
        "13204509aa8f16b0a72f",
        "13203fa29aa32f127e1b",
        "1320b8b691380288a2b9",
        "6196b3f120fa2c769abc",
        "122183ba48ec8554a4bf7",
        "1320e90bb2cf06430f62",
        "132080fce23ffdee4c41",
        "1320200d000424e05fba",
        "1320f21e921b24afd2c6",
        "1320078d8c371a62f10b",
        "132093725598bdea39da",
        "1320ed52fffa4818d94e",
    ],
    "零食": [
        "13206b90134eb99c809e",
        "13209fa4d231e0162a88",
        "1320ed4daa99b02574e3",
        "132029449c4a714ac87c",
        "1320fbd603cc6d376eb2",
        "1320c9f5748b6d3a1b80",
        "1320f6b4b588e4a7da2b",
        "1320abd6c40fbd9a3605",
        "132057111c1a6b70de3b",
        "13206103e1723e85b56c",
        "1320be398f70f79a7748",
        "1320cdf87a5f5f4c98af",
        "1320d89f48de70d2f095",
        "132093f1f7114e4898ba",
        "1320142a0245137f5811",
        "1320f064057798e82e5d",
    ],
}

CATEGORY_KEYWORDS = {
    "方便面": [
        "方便面",
        "泡面",
        "桶面",
        "杯面",
        "碗面",
        "拌面",
        "拉面",
        "火鸡面",
        "牛肉面",
        "面块",
        "干拌面",
        "面皮",
        "面饼",
        "热干面",
        "酸辣粉",
        "米线",
        "河粉",
    ],
    "饼干": [
        "饼干",
        "曲奇",
        "威化",
        "苏打",
        "馍片",
        "烤馍",
        "蛋卷",
        "仙贝",
        "雪饼",
        "夹心",
    ],
    "坚果": [
        "坚果",
        "腰果",
        "开心果",
        "核桃",
        "夏威夷果",
        "碧根果",
        "巴旦木",
        "松子",
        "扁桃仁",
        "榛子",
    ],
    "零食": [
        "零食",
        "休闲食品",
        "大礼包",
        "解馋",
        "虾条",
        "膨化",
        "锅巴",
        "麻花",
        "果干",
        "蜜饯",
        "海苔",
        "肉干",
        "鱼豆腐",
        "鸭脖",
        "鸡翅",
        "鸡爪",
        "豆干",
        "腐竹",
        "辣条",
        "辣片",
        "薯片",
        "糖果",
        "巧克力",
        "果冻",
        "糕点",
        "火腿肠",
        "卤味",
        "熟食",
    ],
}

NON_FOOD_NAME_KEYWORDS = [
    "收纳盒",
    "收纳筐",
    "收纳箱",
    "收纳篮",
    "整理盒",
    "整理筐",
    "储物盒",
    "置物架",
    "桌面收纳",
    "杂物收纳",
    "宠物零食",
    "狗狗零食",
    "猫粮",
    "狗粮",
    "猫砂",
]


def classify_category(name: str) -> str:
    if any(keyword in name for keyword in NON_FOOD_NAME_KEYWORDS):
        return ""
    for category, keywords in CATEGORY_KEYWORDS.items():
        if not any(keyword in name for keyword in keywords):
            continue
        if category == "方便面":
            has_noodle = any(
                keyword in name
                for keyword in ("方便面", "面条", "面饼", "桶面", "杯面", "碗面")
            )
            blocked_sauce = any(
                keyword in name
                for keyword in ("拌面酱", "调味酱", "酱料", "调味料")
            )
            blocked_non_noodle = any(
                keyword in name
                for keyword in ("泡面搭档", "馅饼", "面点", "水饺", "包子", "馒头")
            )
            if (blocked_sauce or blocked_non_noodle) and not has_noodle:
                continue
        return category
    return ""


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def _jd_category_ids(product: Dict[str, Any]) -> List[str]:
    value = product.get("category")
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return []


def _main_image_urls(payload: Dict[str, Any], product: Dict[str, Any]) -> List[str]:
    item = payload.get("item") if isinstance(payload, dict) else None
    raw_paths: List[Any] = []
    if isinstance(item, dict):
        value = item.get("image")
        if isinstance(value, list):
            raw_paths.extend(value)
        elif isinstance(value, str) and value:
            raw_paths.append(value)
    image_url = product.get("imageurl")
    if isinstance(image_url, str) and image_url:
        raw_paths.append(image_url)

    urls: List[str] = []
    seen = set()
    for raw_path in raw_paths:
        path = str(raw_path or "").strip()
        if not path:
            continue
        if path.startswith("//"):
            url = "https:" + path
        elif path.startswith("http://") or path.startswith("https://"):
            url = path
        else:
            url = "https://img10.360buyimg.com/n1/" + path.lstrip("/")
        if url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def _variant_label(
    variants: List[Dict[str, str]],
    sku_id: str,
    product: Dict[str, Any],
) -> str:
    for variant in variants:
        if variant.get("sku_id") == str(sku_id) and variant.get("variant"):
            return variant["variant"]

    labels: List[str] = []
    for key in ("color", "spec"):
        value = str(product.get(key) or "").strip()
        if value and value not in labels:
            labels.append(value)
    return " / ".join(labels)


def discover_category_pools(
    session,
    logger=None,
) -> Dict[str, List[Dict[str, Any]]]:
    pools: Dict[str, Dict[str, Dict[str, Any]]] = defaultdict(dict)

    for source_category, ranking_keys in CATEGORY_RANKING_KEYS.items():
        for ranking_key in ranking_keys:
            url = "https://www.jd.com/phb/key_{}.html".format(ranking_key)
            try:
                page_text = get_text(
                    session,
                    url,
                    referer="https://www.jd.com/",
                    mobile=False,
                    retries=0,
                    timeout=25,
                )
            except Exception as error:
                if logger:
                    logger.warning(
                        "ranking page failed %s %s: %s",
                        source_category,
                        ranking_key,
                        error,
                    )
                continue

            document = html.fromstring(page_text)
            title_nodes = document.xpath("//title")
            ranking_title = (
                " ".join(title_nodes[0].itertext()).strip()
                if title_nodes
                else ranking_key
            )

            for anchor in document.xpath('//a[contains(@href,"item.jd.com/")]'):
                match = SKU_RE.search(anchor.get("href", ""))
                if not match:
                    continue
                sku_id = match.group(1)
                name = _extract_anchor_name(anchor)
                if len(name) < 4:
                    continue
                if any(blocked in name for blocked in EXCLUDED_NAME_KEYWORDS):
                    continue
                category = classify_category(name)
                if not category:
                    continue
                if sku_id in pools[category]:
                    continue
                pools[category][sku_id] = {
                    "sku_id": sku_id,
                    "name": name[:160],
                    "category": category,
                    "source_category": source_category,
                    "ranking_title": ranking_title,
                }

    result = {
        category: list(products.values())
        for category, products in pools.items()
    }
    if logger:
        for category in CATEGORY_RANKING_KEYS:
            logger.info(
                "category pool %s: %s",
                category,
                len(result.get(category, [])),
            )
    return result


def _fetch_category_product(
    session,
    candidate: Dict[str, Any],
) -> tuple:
    sku_id = str(candidate["sku_id"])
    page_url = "https://item.m.jd.com/product/{}.html".format(sku_id)
    page_text = ""
    product: Dict[str, Any] = {}
    last_error = ""
    for attempt in range(2):
        try:
            page_text = get_text(
                session,
                page_url,
                referer="https://www.jd.com/",
                mobile=True,
                retries=0,
                timeout=30,
            )
        except Exception as error:
            last_error = str(error)
            if attempt == 0:
                time.sleep(2.0)
                continue
            raise RuntimeError(last_error)

        product = extract_jd_mobile_product(page_text, sku_id=sku_id)
        if product:
            break
        if "京东验证" in page_text:
            last_error = "JD risk verification page returned"
            if attempt == 0:
                time.sleep(4.0)
                continue
        else:
            last_error = "embedded _itemInfo.product not found"
    if not product:
        raise RuntimeError(last_error)

    payload = extract_jd_mobile_item_only(page_text, sku_id=sku_id)
    variants = extract_jd_mobile_variants(page_text, sku_id=sku_id)
    name = str(product.get("skuName") or candidate.get("name") or "").strip()
    upc_raw = str(product.get("upc") or "").strip()
    barcodes = extract_69_barcodes(upc_raw, sku_id=sku_id)
    all_eans = extract_ean13_barcodes(upc_raw, sku_id=sku_id)
    non_69_eans = [value for value in all_eans if value not in barcodes]
    is_pop = product.get("pop")
    if is_pop is None:
        is_pop = product.get("isPop")

    if barcodes:
        barcode_source = "jd_mobile_item_info.upc"
    elif all_eans:
        barcode_source = "jd_mobile_item_info.upc(non_69)"
    else:
        barcode_source = ""

    record = {
        "category": str(candidate.get("category") or ""),
        "detected_category": classify_category(name),
        "sku_id": sku_id,
        "name": name,
        "brand": str(product.get("brandName") or "").strip(),
        "specification": _variant_label(variants, sku_id, product),
        "barcode": ";".join(barcodes),
        "barcode_candidates": barcodes,
        "barcode_source": barcode_source,
        "upc_raw": upc_raw,
        "has_69_barcode": bool(barcodes),
        "all_ean_barcodes": all_eans,
        "non_69_ean_barcodes": non_69_eans,
        "has_any_valid_ean": bool(all_eans),
        "main_image_urls": _main_image_urls(payload, product),
        "jd_category_ids": _jd_category_ids(product),
        "vender_id": str(product.get("venderId") or "").strip(),
        "is_pop": is_pop,
        "sku_status": product.get("skuStatus"),
        "model": str(product.get("model") or "").strip(),
        "product_id": str(product.get("productId") or "").strip(),
        "real_spu_id": str(product.get("realSpuId") or "").strip(),
        "source_type": str(candidate.get("source_type") or "ranking"),
        "parent_sku_id": str(candidate.get("parent_sku_id") or ""),
        "source_category": str(candidate.get("source_category") or ""),
        "ranking_title": str(candidate.get("ranking_title") or ""),
        "page_url": page_url,
        "captured_at": _now_iso(),
        "status": "ok",
        "errors": [],
        "raw_product": product,
    }
    return record, variants


def crawl_category_foods(
    output_prefix: str = "data/category_foods_100",
    limit_per_category: int = 100,
    seed: int = 20261220,
    delay: float = 0.6,
    resume: bool = False,
    logger=None,
) -> List[Dict[str, Any]]:
    if limit_per_category <= 0:
        raise ValueError("limit_per_category must be positive")

    session = create_session()
    pools = discover_category_pools(session, logger=logger)
    rng = random.Random(seed)
    json_path = output_prefix + ".json"
    existing_records: List[Dict[str, Any]] = []
    loaded_count = 0
    if resume and os.path.exists(json_path):
        with open(json_path, "r", encoding="utf-8") as source:
            loaded = json.load(source)
        if isinstance(loaded, list):
            loaded_records = [
                record for record in loaded if isinstance(record, dict)
            ]
            loaded_count = len(loaded_records)
            existing_records = [
                record
                for record in loaded_records
                if record.get("sku_id")
                and classify_category(str(record.get("name") or ""))
                == record.get("category")
            ]

    records: List[Dict[str, Any]] = list(existing_records)
    accepted_skus = {
        str(record.get("sku_id") or "")
        for record in existing_records
        if record.get("sku_id")
    }
    attempted_by_category: Dict[str, int] = {}
    failures: List[Dict[str, str]] = []
    mismatches: List[Dict[str, str]] = []

    for category in CATEGORY_ORDER:
        category_count = sum(
            1 for record in records if record.get("category") == category
        )
        if category_count >= limit_per_category:
            attempted_by_category[category] = 0
            continue

        base_candidates = []
        for candidate in pools.get(category, []):
            item = dict(candidate)
            item["source_type"] = "ranking"
            base_candidates.append(item)
        rng.shuffle(base_candidates)

        queue = deque(base_candidates)
        queued_skus = {str(item["sku_id"]) for item in base_candidates}
        attempted_skus = set()
        category_attempts = 0
        target = limit_per_category

        while queue and category_count < target:
            candidate = queue.popleft()
            sku_id = str(candidate["sku_id"])
            if sku_id in attempted_skus:
                continue

            attempted_skus.add(sku_id)
            if sku_id in accepted_skus:
                if resume and candidate.get("source_type") == "ranking":
                    category_attempts += 1
                    try:
                        _, variants = _fetch_category_product(
                            session,
                            candidate,
                        )
                    except Exception:
                        variants = []
                    shuffled_variants = list(variants)
                    rng.shuffle(shuffled_variants)
                    for variant in shuffled_variants:
                        variant_sku = str(variant.get("sku_id") or "")
                        if (
                            not variant_sku
                            or variant_sku in queued_skus
                            or variant_sku in accepted_skus
                            or len(queue) >= MAX_QUEUE_PER_CATEGORY
                        ):
                            continue
                        queued_skus.add(variant_sku)
                        queue.append(
                            {
                                "sku_id": variant_sku,
                                "name": variant.get("name") or "",
                                "variant_name": variant.get("variant") or "",
                                "category": category,
                                "source_category": category,
                                "ranking_title": candidate.get(
                                    "ranking_title"
                                )
                                or "",
                                "source_type": "variant",
                                "parent_sku_id": sku_id,
                            }
                        )
                    if delay > 0 and category_count < target:
                        time.sleep(
                            delay + random.uniform(0, min(delay, 0.15))
                        )
                continue

            category_attempts += 1
            if logger:
                logger.info(
                    "%s [%s/%s] collecting %s (%s)",
                    category,
                    category_count + 1,
                    target,
                    sku_id,
                    candidate.get("source_type") or "ranking",
                )

            try:
                record, variants = _fetch_category_product(session, candidate)
            except Exception as error:
                failures.append(
                    {
                        "category": category,
                        "sku_id": sku_id,
                        "error": str(error),
                    }
                )
                if logger:
                    logger.warning("item failed %s: %s", sku_id, error)
                if delay > 0:
                    time.sleep(delay + random.uniform(0, min(delay, 0.15)))
                continue

            if record.get("detected_category") != category:
                mismatches.append(
                    {
                        "expected_category": category,
                        "detected_category": str(
                            record.get("detected_category") or ""
                        ),
                        "sku_id": sku_id,
                        "name": str(record.get("name") or "")[:120],
                    }
                )
                if delay > 0:
                    time.sleep(delay + random.uniform(0, min(delay, 0.15)))
                continue

            accepted_skus.add(sku_id)
            records.append(record)
            category_count += 1

            shuffled_variants = list(variants)
            rng.shuffle(shuffled_variants)
            for variant in shuffled_variants:
                variant_sku = str(variant.get("sku_id") or "")
                if (
                    not variant_sku
                    or variant_sku in queued_skus
                    or variant_sku in accepted_skus
                    or len(queue) >= MAX_QUEUE_PER_CATEGORY
                ):
                    continue
                queued_skus.add(variant_sku)
                queue.append(
                    {
                        "sku_id": variant_sku,
                        "name": variant.get("name") or "",
                        "variant_name": variant.get("variant") or "",
                        "category": category,
                        "source_category": category,
                        "ranking_title": candidate.get("ranking_title") or "",
                        "source_type": "variant",
                        "parent_sku_id": sku_id,
                    }
                )

            if delay > 0 and category_count < target and queue:
                time.sleep(delay + random.uniform(0, min(delay, 0.15)))

        attempted_by_category[category] = category_attempts
        if logger:
            logger.info(
                "%s completed: %s/%s, queue_remaining=%s",
                category,
                category_count,
                target,
                len(queue),
            )

    metadata = {
        "seed": seed,
        "limit_per_category": limit_per_category,
        "resume": resume,
        "loaded_records": loaded_count,
        "preexisting_records": len(existing_records),
        "discarded_on_resume": max(0, loaded_count - len(existing_records)),
        "candidate_pools": {
            category: len(pools.get(category, []))
            for category in CATEGORY_ORDER
        },
        "attempted_by_category": attempted_by_category,
        "failures": failures,
        "mismatches": mismatches,
    }
    export_category_foods(
        records,
        output_prefix=output_prefix,
        metadata=metadata,
    )
    return records


def _rate(count: int, total: int) -> str:
    return "{:.1f}%".format(count * 100.0 / total) if total else "0.0%"


def _record_has_value(record: Dict[str, Any], key: str) -> bool:
    value = record.get(key)
    if isinstance(value, (list, tuple, dict)):
        return bool(value)
    return bool(str(value or "").strip())


def export_category_foods(
    records: List[Dict[str, Any]],
    output_prefix: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    metadata = metadata or {}
    output_dir = os.path.dirname(os.path.abspath(output_prefix))
    os.makedirs(output_dir, exist_ok=True)
    json_path = output_prefix + ".json"
    csv_path = output_prefix + ".csv"
    summary_path = output_prefix + "_summary.md"
    metadata_path = output_prefix + "_metadata.json"

    with open(json_path, "w", encoding="utf-8") as output:
        json.dump(records, output, ensure_ascii=False, indent=2)
    with open(metadata_path, "w", encoding="utf-8") as output:
        json.dump(metadata, output, ensure_ascii=False, indent=2)

    columns = [
        ("category", "食品类别"),
        ("sku_id", "京东SKU"),
        ("name", "商品名称"),
        ("brand", "品牌"),
        ("specification", "规格"),
        ("barcode", "有效69码"),
        ("barcode_candidates", "69码候选"),
        ("barcode_source", "条码来源"),
        ("upc_raw", "JD原始UPC"),
        ("has_69_barcode", "是否有69码"),
        ("all_ean_barcodes", "全部有效EAN"),
        ("non_69_ean_barcodes", "有效非69 EAN"),
        ("has_any_valid_ean", "是否有有效EAN"),
        ("main_image_urls", "商品图片"),
        ("jd_category_ids", "京东类目ID"),
        ("vender_id", "商家ID"),
        ("is_pop", "是否POP"),
        ("sku_status", "SKU状态"),
        ("source_type", "候选来源"),
        ("parent_sku_id", "父SKU"),
        ("ranking_title", "来源榜单"),
        ("page_url", "商品链接"),
        ("captured_at", "采集时间"),
        ("status", "采集状态"),
        ("errors", "错误信息"),
    ]

    def csv_safe(value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, (list, tuple, dict)):
            text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        else:
            text = str(value)
        if text and text[0] in ("=", "+", "-", "@"):
            return "'" + text
        return text

    with open(csv_path, "w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(
            output,
            fieldnames=[label for _, label in columns],
        )
        writer.writeheader()
        for record in records:
            writer.writerow(
                {
                    label: csv_safe(record.get(key))
                    for key, label in columns
                }
            )

    by_category: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for record in records:
        by_category[str(record.get("category") or "未分类")].append(record)

    target = int(metadata.get("limit_per_category") or 0)
    total = len(records)
    total_with_69 = sum(
        1 for record in records if record.get("has_69_barcode")
    )
    total_with_any_ean = sum(
        1 for record in records if record.get("has_any_valid_ean")
    )
    total_with_images = sum(
        1 for record in records if record.get("main_image_urls")
    )

    lines = [
        "# 京东包装食品分类样本采集摘要",
        "",
        "- 每类目标：{}".format(target),
        "- 成功采集：{}".format(total),
        "- 随机种子：{}".format(metadata.get("seed", "")),
        "- 断点续采：{}".format(
            "是（读取 {} 条，保留 {} 条，剔除 {} 条）".format(
                metadata.get("loaded_records", 0),
                metadata.get("preexisting_records", 0),
                metadata.get("discarded_on_resume", 0),
            )
            if metadata.get("resume")
            else "否"
        ),
        "- 有效 69 码：{} / {}（{}）".format(
            total_with_69,
            total,
            _rate(total_with_69, total),
        ),
        "- 有任意有效 EAN（含进口非 69 码）：{} / {}（{}）".format(
            total_with_any_ean,
            total,
            _rate(total_with_any_ean, total),
        ),
        "- 有商品主图 URL：{} / {}（{}）".format(
            total_with_images,
            total,
            _rate(total_with_images, total),
        ),
        "",
        "## 分类条码覆盖",
        "",
        "| 类别 | 成功 | 目标 | 有效69码 | 69码覆盖率 | 原始upc非空 | upc为空 | upc非空但无69码 | 多69码商品 | 任意有效EAN | 仅非69 EAN |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    for category in CATEGORY_ORDER:
        rows = by_category.get(category, [])
        count = len(rows)
        with_69 = sum(1 for row in rows if row.get("has_69_barcode"))
        with_raw = sum(1 for row in rows if row.get("upc_raw"))
        empty_upc = count - with_raw
        raw_without_69 = sum(
            1
            for row in rows
            if row.get("upc_raw") and not row.get("has_69_barcode")
        )
        multi_69 = sum(
            1
            for row in rows
            if len(row.get("barcode_candidates") or []) > 1
        )
        with_any_ean = sum(
            1 for row in rows if row.get("has_any_valid_ean")
        )
        non_69_only = sum(
            1
            for row in rows
            if not row.get("has_69_barcode")
            and row.get("non_69_ean_barcodes")
        )
        lines.append(
            "| {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
                category,
                count,
                target,
                with_69,
                _rate(with_69, count),
                with_raw,
                empty_upc,
                raw_without_69,
                multi_69,
                with_any_ean,
                non_69_only,
            )
        )

    lines.extend(
        [
            "",
            "## 指标可得率",
            "",
            "| 指标 | 有值商品数 | 占比 |",
            "|---|---:|---:|",
        ]
    )
    field_labels = [
        ("name", "商品名称"),
        ("brand", "品牌"),
        ("upc_raw", "JD 原始 upc"),
        ("barcode", "有效 69 码"),
        ("all_ean_barcodes", "任意有效 EAN"),
        ("main_image_urls", "商品主图 URL"),
        ("jd_category_ids", "京东类目 ID"),
        ("vender_id", "商家 ID"),
        ("sku_status", "SKU 状态"),
    ]
    for key, label in field_labels:
        count = sum(1 for record in records if _record_has_value(record, key))
        lines.append("| {} | {} | {} |".format(label, count, _rate(count, total)))

    lines.extend(
        [
            "",
            "## 请求概况",
            "",
            "| 类别 | 榜单候选池 | 本次实际请求 |",
            "|---|---:|---:|",
        ]
    )
    for category in CATEGORY_ORDER:
        lines.append(
            "| {} | {} | {} |".format(
                category,
                (metadata.get("candidate_pools") or {}).get(category, 0),
                (metadata.get("attempted_by_category") or {}).get(
                    category,
                    0,
                ),
            )
        )

    failures = metadata.get("failures") or []
    if failures:
        lines.extend(["", "## 请求失败样例", ""])
        for failure in failures[:20]:
            lines.append(
                "- {} / {}：{}".format(
                    failure.get("category", ""),
                    failure.get("sku_id", ""),
                    failure.get("error", ""),
                )
            )

    mismatches = metadata.get("mismatches") or []
    if mismatches:
        lines.extend(["", "## 分类不一致样例", ""])
        for mismatch in mismatches[:20]:
            lines.append(
                "- 期望 {}，实际 {}，SKU {}：{}".format(
                    mismatch.get("expected_category", ""),
                    mismatch.get("detected_category", ""),
                    mismatch.get("sku_id", ""),
                    mismatch.get("name", ""),
                )
            )

    lines.extend(
        [
            "",
            "## 说明",
            "",
            "- 仅访问京东公开榜单页、公开移动端商品页及其同款 SKU 变体，不绕过登录或验证码。",
            "- 核心覆盖率按京东移动端 `window._itemInfo.product.upc` 中的 13 位有效 EAN-13 计算。",
            "- `有效69码` 仅保留 69 开头且校验位正确的条码；全零编码、SKU、校验失败和非 69 编码不计入。",
            "- `任意有效EAN` 额外统计 489、880、955 等合法进口条码，便于区分“无条码”和“非中国 69 码”。",
            "- 商品图片为移动端内嵌主图 URL，本轮不下载详情图，也不执行配料表/营养成分表 OCR。",
            "- JSON：`{}`".format(json_path),
            "- CSV：`{}`".format(csv_path),
            "- 元数据：`{}`".format(metadata_path),
        ]
    )

    with open(summary_path, "w", encoding="utf-8") as output:
        output.write("\n".join(lines) + "\n")

    return {
        "json": json_path,
        "csv": csv_path,
        "summary": summary_path,
        "metadata": metadata_path,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--discover-only", action="store_true")
    parser.add_argument("--limit-per-category", type=int, default=100)
    parser.add_argument("--seed", type=int, default=20261220)
    parser.add_argument("--delay", type=float, default=0.6)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument(
        "--output-prefix",
        default="data/category_foods_100",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    if args.discover_only:
        session = create_session()
        pools = discover_category_pools(
            session,
            logger=logging.getLogger("jdfood.categories"),
        )
        print(
            json.dumps(
                {
                    category: len(pools.get(category, []))
                    for category in CATEGORY_ORDER
                },
                ensure_ascii=False,
            )
        )
        return 0

    records = crawl_category_foods(
        output_prefix=args.output_prefix,
        limit_per_category=args.limit_per_category,
        seed=args.seed,
        delay=args.delay,
        resume=args.resume,
        logger=logging.getLogger("jdfood.categories"),
    )
    counts: Dict[str, int] = {}
    for category in CATEGORY_ORDER:
        counts[category] = sum(
            1 for record in records if record.get("category") == category
        )
    print(
        json.dumps(
            {
                "counts": counts,
                "records": len(records),
                "output_prefix": args.output_prefix,
            },
            ensure_ascii=False,
        )
    )
    return 0 if all(
        counts.get(category) == args.limit_per_category
        for category in CATEGORY_ORDER
    ) else 2


if __name__ == "__main__":
    sys.exit(main())
