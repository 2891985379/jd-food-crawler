import argparse
import csv
import json
import os
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, Iterable, List


def _load_records(path: str) -> List[Dict[str, Any]]:
    with open(path, "r", encoding="utf-8") as source:
        loaded = json.load(source)
    if not isinstance(loaded, list):
        raise ValueError("JSON must contain a list of records: {}".format(path))
    return [record for record in loaded if isinstance(record, dict)]


def _index_by_sku(records: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    return {
        str(record.get("sku_id") or ""): record
        for record in records
        if record.get("sku_id")
    }


def _rate(count: int, total: int) -> str:
    return "{:.1f}%".format(count * 100.0 / total) if total else "0.0%"


def _nonempty(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, (list, tuple, dict, str)):
        return bool(value)
    return True


def _detail_complete(record: Dict[str, Any]) -> bool:
    url_count = int(record.get("detail_image_url_count") or 0)
    files = record.get("detail_image_files") or []
    errors = record.get("detail_image_errors") or []
    return (
        record.get("detail_image_fetch_status") in ("ok", "empty")
        and len(files) == url_count
        and not errors
    )


def _build_rows(
    products: List[Dict[str, Any]],
    details_by_sku: Dict[str, Dict[str, Any]],
    ocr_by_sku: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for product in products:
        sku_id = str(product.get("sku_id") or "")
        detail = details_by_sku.get(sku_id, {})
        ocr = ocr_by_sku.get(sku_id, {})
        merged = dict(product)
        merged.update(detail)
        merged.update(ocr)
        merged["_sku_id"] = sku_id
        merged["_detail_url_count"] = int(
            detail.get("detail_image_url_count") or 0
        )
        merged["_detail_file_count"] = len(
            detail.get("detail_image_files") or []
        )
        merged["_detail_complete"] = _detail_complete(detail) if detail else False
        merged["_ocr_image_count"] = int(ocr.get("ocr_images_processed") or 0)
        rows.append(merged)
    return rows


def _public_row(row: Dict[str, Any]) -> Dict[str, Any]:
    public = {
        key: value
        for key, value in row.items()
        if not key.startswith("_")
    }
    public["detail_image_file_count"] = row.get("_detail_file_count", 0)
    public["detail_images_complete"] = bool(row.get("_detail_complete"))
    return public


def _metric_counts(rows: List[Dict[str, Any]]) -> List[tuple]:
    return [
        (
            "商品名称",
            sum(1 for row in rows if _nonempty(row.get("name"))),
        ),
        (
            "品牌",
            sum(1 for row in rows if _nonempty(row.get("brand"))),
        ),
        (
            "规格",
            sum(1 for row in rows if _nonempty(row.get("specification"))),
        ),
        (
            "JD 原始 upc",
            sum(1 for row in rows if _nonempty(row.get("upc_raw"))),
        ),
        (
            "有效 69 码",
            sum(1 for row in rows if row.get("has_69_barcode")),
        ),
        (
            "任意有效 EAN",
            sum(1 for row in rows if row.get("has_any_valid_ean")),
        ),
        (
            "商品主图 URL",
            sum(1 for row in rows if _nonempty(row.get("main_image_urls"))),
        ),
        (
            "详情图 URL",
            sum(1 for row in rows if row.get("_detail_url_count", 0) > 0),
        ),
        (
            "详情图完整下载",
            sum(1 for row in rows if row.get("_detail_complete")),
        ),
        (
            "OCR 覆盖商品",
            sum(1 for row in rows if row.get("_ocr_image_count", 0) > 0),
        ),
        (
            "识别到配料表关键词",
            sum(
                1
                for row in rows
                if row.get("ocr_has_ingredient_label_text")
            ),
        ),
        (
            "提取到配料文本",
            sum(1 for row in rows if row.get("ocr_has_ingredients")),
        ),
        (
            "识别到营养成分表关键词",
            sum(
                1
                for row in rows
                if row.get("ocr_has_nutrition_label_text")
            ),
        ),
        (
            "提取到营养成分",
            sum(1 for row in rows if row.get("ocr_has_nutrition")),
        ),
        (
            "营养数值范围通过",
            sum(1 for row in rows if row.get("ocr_has_plausible_nutrition")),
        ),
        (
            "至少提取配料或营养之一",
            sum(
                1
                for row in rows
                if row.get("ocr_has_ingredients")
                or row.get("ocr_has_nutrition")
            ),
        ),
        (
            "OCR 补回有效条码",
            sum(1 for row in rows if row.get("ocr_barcode_recovered")),
        ),
    ]


def export_complete_report(
    category_path: str,
    detail_path: str,
    ocr_path: str,
    output_path: str,
    combined_json_path: str = "",
    combined_csv_path: str = "",
) -> Dict[str, Any]:
    products = _load_records(category_path)
    details_by_sku = _index_by_sku(_load_records(detail_path))
    ocr_by_sku = _index_by_sku(_load_records(ocr_path))
    rows = _build_rows(products, details_by_sku, ocr_by_sku)

    total = len(rows)
    total_detail_urls = sum(row.get("_detail_url_count", 0) for row in rows)
    total_detail_files = sum(row.get("_detail_file_count", 0) for row in rows)
    total_ocr_images = sum(row.get("_ocr_image_count", 0) for row in rows)
    detail_errors = sum(
        len(row.get("detail_image_errors") or []) for row in rows
    )
    ocr_errors = sum(len(row.get("ocr_errors") or []) for row in rows)

    by_category: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_category[str(row.get("category") or "未分类")].append(row)

    public_rows = [_public_row(row) for row in rows]

    if combined_json_path:
        os.makedirs(
            os.path.dirname(os.path.abspath(combined_json_path)),
            exist_ok=True,
        )
        with open(combined_json_path, "w", encoding="utf-8") as output:
            json.dump(public_rows, output, ensure_ascii=False, indent=2)

    if combined_csv_path:
        columns = [
            ("category", "食品类别"),
            ("sku_id", "京东SKU"),
            ("name", "商品名称"),
            ("brand", "品牌"),
            ("specification", "规格"),
            ("upc_raw", "JD原始upc"),
            ("barcode", "有效69码"),
            ("all_ean_barcodes", "任意有效EAN"),
            ("main_image_urls", "商品主图URL"),
            ("detail_image_url_count", "详情图URL数"),
            ("detail_image_file_count", "已下载详情图数"),
            ("detail_images_complete", "详情图完整下载"),
            ("detail_image_files", "详情图文件"),
            ("detail_image_errors", "详情图错误"),
            ("ocr_images_processed", "OCR图片数"),
            ("ocr_has_ingredient_label_text", "识别到配料关键词"),
            ("ingredients", "OCR配料表"),
            ("ingredient_source_image", "配料来源图片"),
            ("ocr_has_ingredients", "提取到配料"),
            ("ocr_has_nutrition_label_text", "识别到营养关键词"),
            ("nutrition", "OCR营养成分"),
            ("ocr_has_nutrition", "提取到营养成分"),
            ("ocr_has_plausible_nutrition", "营养数值范围通过"),
            ("nutrition_raw", "营养成分OCR原文"),
            ("barcode_ocr", "图片OCR条码"),
            ("ocr_barcode_recovered", "OCR补回条码"),
            ("best_ocr_image", "最佳OCR图片"),
            ("ocr_score", "OCR质量分"),
            ("ocr_errors", "OCR错误"),
            ("page_url", "商品链接"),
        ]

        def csv_safe(value: Any) -> str:
            if value is None:
                return ""
            if isinstance(value, (list, tuple, dict)):
                text = json.dumps(
                    value,
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            else:
                text = str(value)
            if text and text[0] in ("=", "+", "-", "@"):
                return "'" + text
            return text

        os.makedirs(
            os.path.dirname(os.path.abspath(combined_csv_path)),
            exist_ok=True,
        )
        with open(
            combined_csv_path,
            "w",
            encoding="utf-8-sig",
            newline="",
        ) as output:
            writer = csv.DictWriter(
                output,
                fieldnames=[label for _, label in columns],
            )
            writer.writeheader()
            for row in public_rows:
                writer.writerow(
                    {
                        label: csv_safe(row.get(key))
                        for key, label in columns
                    }
                )

    lines = [
        "# 京东包装食品 {} 样本完整数据报告".format(total),
        "",
        "- 生成日期：{}".format(datetime.now().strftime("%Y-%m-%d")),
        "- 样本规模：{} 个唯一 SKU".format(total),
        "- 商品基础数据：`{}`".format(category_path),
        "- 详情图索引：`{}`".format(detail_path),
        "- OCR 结果：`{}`".format(ocr_path),
        "",
        "## 数据完整度总览",
        "",
        "| 指标 | 有值商品数 | 覆盖率 |",
        "|---|---:|---:|",
    ]

    for label, count in _metric_counts(rows):
        lines.append(
            "| {} | {} / {} | {} |".format(
                label,
                count,
                total,
                _rate(count, total),
            )
        )

    lines.extend(
        [
            "",
            "## 详情图与 OCR 完整性",
            "",
            "- 详情图 URL 总数：{}".format(total_detail_urls),
            "- 已下载详情图文件：{} / {}（{}）".format(
                total_detail_files,
                total_detail_urls,
                _rate(total_detail_files, total_detail_urls),
            ),
            "- 详情图下载错误：{}".format(detail_errors),
            "- 已 OCR 详情图：{} / {}（{}）".format(
                total_ocr_images,
                total_detail_files,
                _rate(total_ocr_images, total_detail_files),
            ),
            "- OCR 错误：{}".format(ocr_errors),
            "",
            "## 分类明细",
            "",
            "| 类别 | 商品数 | 有效69码 | 任意有效EAN | 详情图URL | 已下载详情图 | OCR图片 | 配料表 | 营养成分 | 至少一项 | OCR补回条码 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )

    for category, category_rows in sorted(
        by_category.items(),
        key=lambda item: (-len(item[1]), item[0]),
    ):
        category_count = len(category_rows)
        barcode_count = sum(
            1 for row in category_rows if row.get("has_69_barcode")
        )
        ean_count = sum(
            1 for row in category_rows if row.get("has_any_valid_ean")
        )
        category_detail_urls = sum(
            row.get("_detail_url_count", 0) for row in category_rows
        )
        category_detail_files = sum(
            row.get("_detail_file_count", 0) for row in category_rows
        )
        category_ocr_images = sum(
            row.get("_ocr_image_count", 0) for row in category_rows
        )
        category_ingredients = sum(
            1 for row in category_rows if row.get("ocr_has_ingredients")
        )
        category_nutrition = sum(
            1 for row in category_rows if row.get("ocr_has_nutrition")
        )
        category_either = sum(
            1
            for row in category_rows
            if row.get("ocr_has_ingredients")
            or row.get("ocr_has_nutrition")
        )
        category_barcode = sum(
            1 for row in category_rows if row.get("ocr_barcode_recovered")
        )
        lines.append(
            "| {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
                category,
                category_count,
                barcode_count,
                ean_count,
                category_detail_urls,
                category_detail_files,
                category_ocr_images,
                category_ingredients,
                category_nutrition,
                category_either,
                category_barcode,
            )
        )

    lines.extend(
        [
            "",
            "## 可获取指标",
            "",
            "### 稳定字段",
            "",
            "- 京东 SKU、商品名称、品牌、规格、类目 ID、商家 ID、SKU 状态",
            "- JD 原始 `upc`、校验后的有效 69 码、任意有效 EAN",
            "- 商品主图 URL、全部详情图 URL、详情图本地文件",
            "- 公开移动端页面内嵌的型号、类目、商家、价格/促销、库存/配送、榜单排名等原始字段",
            "",
            "### 图片识别字段",
            "",
            "- 配料表文本、配料来源图片",
            "- 营养成分表结构化数值、OCR 原文",
            "- 商品条码 OCR 线索",
            "- 每个商品的 OCR 图片文本和质量分",
            "",
            "## 数据口径与限制",
            "",
            "- 有效 69 码要求 69 开头、13 位并通过 EAN-13 校验；京东 SKU、全零占位值和非 69 进口条码不计入。",
            "- 京东公开页面并不保证所有商品都有条码；原始 `upc` 为空、占位值或非 69 编码均按无有效 69 码统计。",
            "- 配料表和营养成分来自详情图 OCR，受图片清晰度、字体、倾斜、裁切和版式影响，结构化数值应结合来源图片复核。",
            "- 详情图覆盖的是京东公开描述接口返回的图片；未返回或图片中未印出标签时无法从该来源补造。",
            "- 本次未绕过登录、验证码或风控，也未使用评论接口。",
            "",
            "## 主要输出文件",
            "",
            "- `{}`：{} 个商品基础记录".format(category_path, total),
            "- `{}`：全部详情图 URL 与文件".format(detail_path),
            "- `{}`：全量详情图 OCR 与结构化字段".format(ocr_path),
            "- `{}`：合并后的 {} 个商品完整记录".format(
                combined_json_path or output_path,
                total,
            ),
            "- `{}`：合并后的 Excel 表格".format(
                combined_csv_path or output_path
            ),
            "- `data/detail_images/{sku_id}/`：本地详情图片",
        ]
    )

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as output:
        output.write("\n".join(lines) + "\n")

    return {
        "output": output_path,
        "records": total,
        "detail_urls": total_detail_urls,
        "detail_files": total_detail_files,
        "ocr_images": total_ocr_images,
        "combined_json": combined_json_path,
        "combined_csv": combined_csv_path,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--category",
        default="data/category_foods_100.json",
    )
    parser.add_argument(
        "--detail-images",
        default="data/category_foods_100_detail_images_all.json",
    )
    parser.add_argument(
        "--ocr",
        default="data/category_foods_100_ocr_all.json",
    )
    parser.add_argument(
        "--output-prefix",
        default="data/category_foods_100_complete",
    )
    args = parser.parse_args()
    report_path = args.output_prefix + "_report.md"
    combined_json_path = args.output_prefix + ".json"
    combined_csv_path = args.output_prefix + ".csv"
    summary = export_complete_report(
        category_path=args.category,
        detail_path=args.detail_images,
        ocr_path=args.ocr,
        output_path=report_path,
        combined_json_path=combined_json_path,
        combined_csv_path=combined_csv_path,
    )
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
