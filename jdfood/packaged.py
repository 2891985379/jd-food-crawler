import argparse
import csv
import json
import logging
import os
import random
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin

from lxml import html

from .http import create_session, get_text
from .parsers import extract_69_barcodes, extract_jd_mobile_product


PACKAGED_FOOD_KEYWORDS = [
    "薯片",
    "饼干",
    "坚果",
    "牛肉干",
    "肉脯",
    "方便面",
    "自热",
    "辣条",
    "豆干",
    "鸭脖",
    "鸡翅",
    "鸡爪",
    "鱼豆腐",
    "糖果",
    "巧克力",
    "果冻",
    "罐头",
    "咖啡",
    "麦片",
    "奶粉",
    "面包",
    "蛋糕",
    "肉松",
    "火腿肠",
    "卤味",
    "熟食",
    "零食",
    "膨化",
    "速食",
    "冲泡",
    "即食",
    "蜜饯",
    "果干",
    "酸奶",
    "牛奶",
    "饮料",
    "肉制品",
    "鱼制品",
    "酸菜",
    "米线",
    "面条",
    "糕点",
]

PACKAGED_FOOD_RANKING_KEYS = [
    "13208a157d1e951389c0",
    "13205fcac2140d9f781a",
    "6196029c5e4dabd9ce7f",
    "1320e16dac83b57ac85f",
    "61962e031462d5ce544a",
    "13204509aa8f16b0a72f",
    "13203fa29aa32f127e1b",
    "1320b8b691380288a2b9",
    "6196b3f120fa2c769abc",
    "122183ba48ec8554a4bf7",
    "1320bf5d58a4b0fb4b9f",
    "13205b76f0b67f77f6ea",
    "1320fa5dd1ff75781882",
    "6196d30c7073335ffb3e",
    "13201073a9972d1a431c",
    "1320fbf0902c20b0d9ec",
    "13206734f2abe61400c4",
    "1320bbf81269238d006b",
    "6196eacae6868e95bc2d",
    "61976c8b0652a60a2d25",
    "13205c3d8a7a0e6d5db6",
    "1320c9f5748b6d3a1b80",
    "13206b90134eb99c809e",
    "132029449c4a714ac87c",
    "1320fbd603cc6d376eb2",
    "1320ed4daa99b02574e3",
    "13209fa4d231e0162a88",
    "1320f6b4b588e4a7da2b",
]

EXCLUDED_NAME_KEYWORDS = [
    "发圈",
    "发绳",
    "头绳",
    "皮筋",
    "橡皮筋",
    "发卡",
    "发饰",
    "图书",
    "画册",
    "绘本",
    "童书",
    "手机",
    "电脑",
    "耳机",
    "数据线",
    "充电器",
    "鞋",
    "服饰",
    "箱包",
    "登山包",
    "背包",
    "国药准字",
    "舌下片",
    "口含片",
    "药品",
    "精华",
    "发膜",
    "面霜",
    "口红",
    "灭火器",
    "五金",
    "家装",
    "工业",
    "工作服",
    "保温杯",
    "水杯",
    "咖啡杯",
    "马克杯",
    "杯子",
    "足银",
    "银碗",
    "学习椅",
    "儿童椅",
    "餐具",
    "粉色",
    "生鲜",
    "现摘",
    "现挖",
    "活蟹",
    "活鱼",
    "鲜肉",
    "新鲜蔬菜",
    "新鲜水果",
]

SKU_RE = re.compile(r"item\.jd\.com/(\d+)\.html")


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def _extract_anchor_name(anchor) -> str:
    name = _clean_text(" ".join(anchor.itertext()))
    if len(name) < 4 and anchor.getparent() is not None:
        name = _clean_text(" ".join(anchor.getparent().itertext()))
    return name


def discover_packaged_products(
    session,
    logger=None,
) -> List[Dict[str, Any]]:
    products: Dict[str, Dict[str, Any]] = {}

    for ranking_key in PACKAGED_FOOD_RANKING_KEYS:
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
                logger.warning("ranking page failed %s: %s", ranking_key, error)
            continue

        document = html.fromstring(page_text)
        title_nodes = document.xpath("//title")
        ranking_title = (
            _clean_text(" ".join(title_nodes[0].itertext()))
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
            keyword = next(
                (item for item in PACKAGED_FOOD_KEYWORDS if item in name),
                "",
            )
            if not keyword or sku_id in products:
                continue
            products[sku_id] = {
                "sku_id": sku_id,
                "name": name[:160],
                "keyword": keyword,
                "ranking_title": ranking_title,
            }

    result = list(products.values())
    if logger:
        logger.info("discovered %s packaged food candidates", len(result))
    return result


def select_random_products(
    candidates: List[Dict[str, Any]],
    limit: int,
    seed: int,
) -> List[Dict[str, Any]]:
    if limit <= 0 or limit >= len(candidates):
        ordered = list(candidates)
        random.Random(seed).shuffle(ordered)
        return ordered

    rng = random.Random(seed)
    by_keyword: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for product in candidates:
        by_keyword[product["keyword"]].append(product)

    selected: List[Dict[str, Any]] = []
    selected_skus = set()
    for keyword in sorted(by_keyword):
        group = list(by_keyword[keyword])
        rng.shuffle(group)
        if len(selected) >= limit:
            break
        selected.append(group[0])
        selected_skus.add(group[0]["sku_id"])

    remaining = [
        product for product in candidates if product["sku_id"] not in selected_skus
    ]
    rng.shuffle(remaining)
    selected.extend(remaining[: max(0, limit - len(selected))])
    selected_skus = {product["sku_id"] for product in selected}
    selected.extend(
        product for product in remaining if product["sku_id"] not in selected_skus
    )
    return selected


def _fetch_packaged_product(
    session,
    candidate: Dict[str, Any],
) -> Dict[str, Any]:
    sku_id = candidate["sku_id"]
    page_url = "https://item.m.jd.com/product/{}.html".format(sku_id)
    page_text = get_text(
        session,
        page_url,
        referer="https://www.jd.com/",
        mobile=True,
        retries=1,
        timeout=30,
    )
    product = extract_jd_mobile_product(page_text, sku_id=sku_id)
    if not product:
        raise RuntimeError("embedded _itemInfo.product not found")

    upc_raw = str(product.get("upc") or "").strip()
    barcodes = extract_69_barcodes(upc_raw, sku_id=sku_id)
    is_pop = product.get("pop")
    if is_pop is None:
        is_pop = product.get("isPop")

    return {
        "sku_id": sku_id,
        "keyword": candidate.get("keyword") or "",
        "ranking_title": candidate.get("ranking_title") or "",
        "name": str(product.get("skuName") or candidate.get("name") or "").strip(),
        "brand": str(product.get("brandName") or "").strip(),
        "barcode": ";".join(barcodes),
        "barcode_candidates": barcodes,
        "barcode_source": "jd_mobile_item_info.upc" if barcodes else "",
        "upc_raw": upc_raw,
        "has_69_barcode": bool(barcodes),
        "category": product.get("category") or [],
        "vender_id": str(product.get("venderId") or "").strip(),
        "is_pop": is_pop,
        "sku_status": product.get("skuStatus"),
        "model": str(product.get("model") or "").strip(),
        "product_id": str(product.get("productId") or "").strip(),
        "real_spu_id": str(product.get("realSpuId") or "").strip(),
        "page_url": page_url,
        "captured_at": _now_iso(),
        "status": "ok",
        "errors": [],
        "raw_product": product,
    }


def crawl_packaged_foods(
    output_prefix: str = "data/packaged_foods_100",
    limit: int = 100,
    seed: int = 20261220,
    delay: float = 0.2,
    logger=None,
) -> List[Dict[str, Any]]:
    session = create_session()
    candidates = discover_packaged_products(session, logger=logger)
    ordered_candidates = select_random_products(candidates, limit, seed)

    records: List[Dict[str, Any]] = []
    failures: List[Dict[str, str]] = []
    attempted = 0

    for candidate in ordered_candidates:
        if len(records) >= limit:
            break
        attempted += 1
        sku_id = candidate["sku_id"]
        if logger:
            logger.info(
                "[%s/%s] collecting %s",
                attempted,
                limit,
                sku_id,
            )
        try:
            record = _fetch_packaged_product(session, candidate)
            records.append(record)
        except Exception as error:
            failures.append({"sku_id": sku_id, "error": str(error)})
            if logger:
                logger.warning("item failed %s: %s", sku_id, error)
        if delay > 0 and len(records) < limit:
            time.sleep(delay + random.uniform(0, min(delay, 0.15)))

    export_packaged_foods(
        records,
        output_prefix=output_prefix,
        metadata={
            "candidate_pool": len(candidates),
            "selected": len(ordered_candidates),
            "attempted": attempted,
            "failures": failures,
            "seed": seed,
        },
    )
    return records


def export_packaged_foods(
    records: List[Dict[str, Any]],
    output_prefix: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    metadata = metadata or {}
    os.makedirs(os.path.dirname(os.path.abspath(output_prefix)), exist_ok=True)
    json_path = output_prefix + ".json"
    csv_path = output_prefix + ".csv"
    summary_path = output_prefix + "_summary.md"

    with open(json_path, "w", encoding="utf-8") as output:
        json.dump(records, output, ensure_ascii=False, indent=2)

    columns = [
        ("sku_id", "京东SKU"),
        ("keyword", "命中关键字"),
        ("name", "商品名称"),
        ("brand", "品牌"),
        ("barcode", "有效69码"),
        ("upc_raw", "JD原始UPC"),
        ("has_69_barcode", "是否有69码"),
        ("barcode_candidates", "69码候选"),
        ("category", "类目"),
        ("vender_id", "商家ID"),
        ("is_pop", "是否POP"),
        ("sku_status", "SKU状态"),
        ("ranking_title", "来源榜单"),
        ("page_url", "商品链接"),
        ("captured_at", "采集时间"),
        ("status", "采集状态"),
        ("errors", "错误信息"),
    ]

    def csv_safe(value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, (list, tuple)):
            text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        elif isinstance(value, dict):
            text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        else:
            text = str(value)
        if text and text[0] in ("=", "+", "-", "@"):
            return "'" + text
        return text

    with open(csv_path, "w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=[label for _, label in columns])
        writer.writeheader()
        for record in records:
            writer.writerow(
                {
                    label: csv_safe(record.get(key))
                    for key, label in columns
                }
            )

    total = len(records)
    with_barcode = [record for record in records if record.get("has_69_barcode")]
    with_raw_upc = [record for record in records if record.get("upc_raw")]
    invalid_raw_upc = [
        record
        for record in records
        if record.get("upc_raw") and not record.get("has_69_barcode")
    ]
    empty_upc = [
        record for record in records if not record.get("upc_raw")
    ]
    multi_barcode = [
        record
        for record in records
        if len(record.get("barcode_candidates") or []) > 1
    ]

    by_keyword: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for record in records:
        by_keyword[record.get("keyword") or "未分类"].append(record)

    lines = [
        "# 京东包装食品随机样本采集摘要",
        "",
        "- 候选商品池：{}".format(metadata.get("candidate_pool", 0)),
        "- 成功采集：{}".format(total),
        "- 请求商品数：{}".format(metadata.get("attempted", total)),
        "- 请求失败：{}".format(len(metadata.get("failures") or [])),
        "- 随机种子：{}".format(metadata.get("seed", "")),
        "",
        "## 69 码覆盖",
        "",
        "- 有有效 69 码：{} / {}（{}）".format(
            len(with_barcode),
            total,
            "{:.1f}%".format(len(with_barcode) * 100.0 / total) if total else "0.0%",
        ),
        "- 有 JD 原始 upc：{}".format(len(with_raw_upc)),
        "- upc 为空：{}".format(len(empty_upc)),
        "- upc 非空但没有有效 69 码：{}".format(len(invalid_raw_upc)),
        "- 多个有效 69 码的商品：{}".format(len(multi_barcode)),
        "",
        "## 按关键字统计",
        "",
        "| 关键字 | 商品数 | 有 69 码 | 覆盖率 |",
        "|---|---:|---:|---:|",
    ]
    for keyword, rows in sorted(
        by_keyword.items(),
        key=lambda item: (-len(item[1]), item[0]),
    ):
        hit_count = sum(1 for row in rows if row.get("has_69_barcode"))
        rate = hit_count * 100.0 / len(rows) if rows else 0.0
        lines.append(
            "| {} | {} | {} | {:.1f}% |".format(
                keyword,
                len(rows),
                hit_count,
                rate,
            )
        )

    if invalid_raw_upc:
        lines.extend(
            [
                "",
                "## 非空但未识别到有效 69 码的样例",
                "",
            ]
        )
        for record in invalid_raw_upc[:15]:
            lines.append(
                "- {}：upc=`{}`，{}".format(
                    record.get("sku_id"),
                    record.get("upc_raw"),
                    record.get("name", "")[:60],
                )
            )

    if metadata.get("failures"):
        lines.extend(["", "## 请求失败", ""])
        for failure in metadata["failures"]:
            lines.append(
                "- {}：{}".format(failure.get("sku_id"), failure.get("error"))
            )

    lines.extend(
        [
            "",
            "## 说明",
            "",
            "- 商品来源为京东公开食品榜单页，按包装食品关键字筛选后随机抽样。",
            "- 条码取自 `window._itemInfo.product.upc`，仅保留通过 EAN-13 校验的 69 开头条码。",
            "- 京东 SKU、全零编码、非 69 编码和校验失败编码不会写入 `barcode`。",
            "- JSON：`{}`".format(json_path),
            "- CSV：`{}`".format(csv_path),
            "",
        ]
    )
    with open(summary_path, "w", encoding="utf-8") as output:
        output.write("\n".join(lines))

    return {
        "json": json_path,
        "csv": csv_path,
        "summary": summary_path,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Crawl a random sample of JD packaged foods and measure 69-barcode coverage."
    )
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--seed", type=int, default=20261220)
    parser.add_argument("--delay", type=float, default=0.2)
    parser.add_argument(
        "--output-prefix",
        default="data/packaged_foods_100",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    logger = logging.getLogger("jdfood.packaged")
    records = crawl_packaged_foods(
        output_prefix=args.output_prefix,
        limit=max(args.limit, 1),
        seed=args.seed,
        delay=max(args.delay, 0.0),
        logger=logger,
    )
    with_barcode = sum(1 for record in records if record.get("has_69_barcode"))
    rate = with_barcode * 100.0 / len(records) if records else 0.0
    print(
        "采集完成：{} 个商品，有效 69 码 {} 个（{:.1f}%）".format(
            len(records),
            with_barcode,
            rate,
        )
    )
    print("结果前缀：{}".format(args.output_prefix))
    return 0 if records else 1


if __name__ == "__main__":
    sys.exit(main())
