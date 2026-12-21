import csv
import json
import os
from collections import Counter
from typing import Any, Dict, List


CSV_COLUMNS = [
    ("sku_id", "京东SKU"),
    ("barcode", "商品条码"),
    ("name", "商品名称"),
    ("brand", "品牌"),
    ("specification", "规格"),
    ("specs", "规格参数"),
    ("ingredients", "配料表"),
    ("nutrition_raw", "营养成分表(OCR原文)"),
    ("energy_kj", "能量(kJ/100g)"),
    ("protein_g", "蛋白质(g/100g)"),
    ("fat_g", "脂肪(g/100g)"),
    ("saturated_fat_g", "饱和脂肪(g/100g)"),
    ("carbohydrate_g", "碳水化合物(g/100g)"),
    ("sugar_g", "糖(g/100g)"),
    ("sodium_mg", "钠(mg/100g)"),
    ("main_image_urls", "主图URL"),
    ("detail_image_urls", "详情图URL"),
    ("main_image_files", "主图文件"),
    ("detail_image_files", "详情图文件"),
    ("page_url", "商品链接"),
    ("rankings", "来源榜单"),
    ("captured_at", "采集时间"),
    ("ingredient_source_image", "配料表来源图"),
    ("best_ocr_image", "OCR最佳图片"),
    ("status", "采集状态"),
    ("errors", "错误信息"),
]


def _csv_safe(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        text = " | ".join(str(item) for item in value)
    elif isinstance(value, dict):
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    else:
        text = str(value)
    if text and text[0] in ("=", "+", "-", "@"):
        return "'" + text
    return text


def _flatten_record(record: Dict[str, Any]) -> Dict[str, Any]:
    nutrition = record.get("nutrition") or {}
    flat = dict(record)
    for key in (
        "energy_kj",
        "protein_g",
        "fat_g",
        "saturated_fat_g",
        "carbohydrate_g",
        "sugar_g",
        "sodium_mg",
    ):
        flat[key] = nutrition.get(key)
    return flat


def export_records(records: List[Dict[str, Any]], output_dir: str) -> Dict[str, str]:
    os.makedirs(output_dir, exist_ok=True)
    json_path = os.path.join(output_dir, "jd_chicken_feet.json")
    csv_path = os.path.join(output_dir, "jd_chicken_feet.csv")
    summary_path = os.path.join(output_dir, "summary.md")

    with open(json_path, "w", encoding="utf-8") as output:
        json.dump(records, output, ensure_ascii=False, indent=2)

    with open(csv_path, "w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=[label for _, label in CSV_COLUMNS])
        writer.writeheader()
        for record in records:
            flat = _flatten_record(record)
            writer.writerow(
                {
                    label: _csv_safe(flat.get(key))
                    for key, label in CSV_COLUMNS
                }
            )

    total = len(records)
    ok_records = [record for record in records if record.get("status") == "ok"]
    barcode_count = sum(1 for record in records if record.get("barcode"))
    ingredient_count = sum(1 for record in records if record.get("ingredients"))
    nutrition_count = sum(
        1
        for record in records
        if any(value is not None for value in (record.get("nutrition") or {}).values())
    )
    main_image_count = sum(len(record.get("main_image_files") or []) for record in records)
    detail_image_count = sum(len(record.get("detail_image_files") or []) for record in records)
    failures = [record for record in records if record.get("status") != "ok"]
    partial_records = [
        record
        for record in records
        if record.get("status") == "ok" and record.get("errors")
    ]
    ranking_counter = Counter()
    for record in records:
        for ranking in record.get("rankings") or []:
            ranking_counter[ranking] += 1

    lines = [
        "# 京东鸡爪食品采集摘要",
        "",
        "- 商品记录数：{}".format(total),
        "- 基础详情页采集成功：{}".format(len(ok_records)),
        "- 存在图片/OCR告警：{}".format(len(partial_records)),
        "- 识别到商品条码：{}".format(barcode_count),
        "- 提取到配料表：{}".format(ingredient_count),
        "- 提取到营养成分：{}".format(nutrition_count),
        "- 已下载主图：{}".format(main_image_count),
        "- 已下载详情图：{}".format(detail_image_count),
        "",
        "## 来源榜单",
        "",
    ]
    for ranking, count in ranking_counter.most_common():
        lines.append("- {}：{}".format(ranking, count))
    if failures:
        lines.extend(["", "## 未完整采集", ""])
        for record in failures:
            lines.append(
                "- {}：{}".format(
                    record.get("sku_id") or "unknown",
                    "；".join(record.get("errors") or []) or "未知错误",
                )
            )
    if partial_records:
        lines.extend(["", "## 部分字段或图片未采集", ""])
        for record in partial_records:
            lines.append(
                "- {}：{}".format(
                    record.get("sku_id") or "unknown",
                    "；".join(record.get("errors") or []),
                )
            )
    lines.extend(
        [
            "",
            "## 字段说明",
            "",
            "- `京东SKU` 是京东商品编号，不等同于商品包装上的 EAN/GTIN 条码。",
            "- 商品条码优先取自京东移动端页面内嵌的 `upc` 字段，并校验为 69 开头的 EAN-13；配料表和营养成分表仍由详情图 OCR 提取，请以来源图片复核。",
            "- 空白字段表示京东公开页面和已下载图片中未识别到该信息。",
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
