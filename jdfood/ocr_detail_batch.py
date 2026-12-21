import argparse
import csv
import json
import logging
import os
import shutil
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import datetime
from typing import Any, Dict, List, Optional

from PIL import Image

from .ocr import _save_prepared_image, run_windows_ocr
from .parsers import compact_text, extract_fields_from_ocr


NUTRITION_RANGES = {
    "energy_kj": (1.0, 4000.0),
    "protein_g": (0.0, 100.0),
    "fat_g": (0.0, 100.0),
    "saturated_fat_g": (0.0, 100.0),
    "carbohydrate_g": (0.0, 100.0),
    "sugar_g": (0.0, 100.0),
    "sodium_mg": (1.0, 20000.0),
}
CORE_NUTRITION_FIELDS = {
    "energy_kj",
    "protein_g",
    "fat_g",
    "carbohydrate_g",
    "sodium_mg",
}


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _plausible_nutrition_field_count(nutrition: Dict[str, Any]) -> int:
    count = 0
    for key in CORE_NUTRITION_FIELDS:
        value = nutrition.get(key)
        if value is None or key not in NUTRITION_RANGES:
            continue
        lower, upper = NUTRITION_RANGES[key]
        if lower <= float(value) <= upper:
            count += 1
    return count


def _prepare_image(source_path: str, target_path: str) -> None:
    with Image.open(source_path) as image:
        temp_path = target_path + ".tmp"
        _save_prepared_image(
            image.convert("RGB"),
            temp_path,
            scale=3.0,
            max_dimension=3600,
        )
    os.replace(temp_path, target_path)


def _prepared_image_is_valid(path: str) -> bool:
    try:
        with Image.open(path) as image:
            image.verify()
        return True
    except Exception:
        return False


def _prepare_image_job(job: tuple) -> Optional[str]:
    _, sku_id, index, source_path, target_path, _ = job
    try:
        _prepare_image(source_path, target_path)
        return None
    except Exception as error:
        return "prepare image {} for {} failed: {}".format(
            index,
            sku_id,
            error,
        )


def _path_key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _merge_ocr_results(
    existing_results: List[Dict[str, Any]],
    new_results: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    merged: List[Dict[str, Any]] = []
    seen = set()
    for result in list(existing_results) + list(new_results):
        source_image = str(
            result.get("source_image") or result.get("image") or ""
        ).strip()
        if source_image:
            key = _path_key(source_image)
            if key in seen:
                continue
            seen.add(key)
        merged.append(result)
    return merged


def _load_existing_ocr_results(
    existing_ocr_path: str,
) -> Dict[str, List[Dict[str, Any]]]:
    with open(existing_ocr_path, "r", encoding="utf-8") as source:
        loaded = json.load(source)
    if not isinstance(loaded, list):
        raise ValueError("existing OCR JSON must contain a list of product records")

    results_by_sku: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for record in loaded:
        if not isinstance(record, dict):
            continue
        sku_id = str(record.get("sku_id") or "").strip()
        if not sku_id:
            continue
        for item in record.get("ocr_image_texts") or []:
            if not isinstance(item, dict):
                continue
            source_image = str(item.get("file") or "").strip()
            if not source_image:
                continue
            results_by_sku[sku_id].append(
                {
                    "source_image": source_image,
                    "text": str(item.get("text") or ""),
                }
            )

    for sku_id, results in list(results_by_sku.items()):
        results_by_sku[sku_id] = _merge_ocr_results(results, [])
    return results_by_sku


def _run_ocr_batch(
    batch_index: int,
    total_batches: int,
    chunk: List[str],
    workdir: str,
    timeout: int,
    resume: bool,
    logger=None,
) -> List[Dict[str, Any]]:
    expected = [os.path.abspath(path) for path in chunk]
    batch_dir = os.path.join(
        workdir,
        "batch_{:04d}".format(batch_index + 1),
    )
    manifest_path = os.path.join(batch_dir, "manifest.json")
    result_path = os.path.join(batch_dir, "result.json")

    if resume and os.path.exists(manifest_path) and os.path.exists(result_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as source:
                manifest = json.load(source)
            if manifest == expected:
                with open(result_path, "r", encoding="utf-8-sig") as source:
                    cached = json.load(source)
                if isinstance(cached, dict):
                    cached = [cached]
                return cached
        except (OSError, ValueError):
            pass

    if logger:
        logger.info(
            "OCR batch %s/%s (%s images)",
            batch_index + 1,
            total_batches,
            len(chunk),
        )
    last_error = None
    for attempt in range(2):
        try:
            return run_windows_ocr(
                chunk,
                batch_dir,
                timeout=timeout,
            )
        except Exception as error:
            last_error = error
            if attempt == 0:
                time.sleep(3.0)
    raise RuntimeError(
        "OCR batch {} failed: {}".format(batch_index + 1, last_error)
    )


def _run_cached_batches(
    image_paths: List[str],
    workdir: str,
    batch_size: int,
    timeout: int,
    resume: bool,
    workers: int = 4,
    logger=None,
) -> List[Dict[str, Any]]:
    os.makedirs(workdir, exist_ok=True)
    total_batches = (len(image_paths) + batch_size - 1) // batch_size
    jobs = []
    for batch_index in range(total_batches):
        start = batch_index * batch_size
        jobs.append(
            (
                batch_index,
                total_batches,
                image_paths[start : start + batch_size],
                workdir,
                timeout,
                resume,
                logger,
            )
        )

    worker_count = max(1, int(workers or 1))
    if worker_count == 1:
        batch_results = [
            _run_ocr_batch(*job)
            for job in jobs
        ]
    else:
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            batch_results = list(
                executor.map(
                    lambda job: _run_ocr_batch(*job),
                    jobs,
                )
            )

    all_results: List[Dict[str, Any]] = []
    for results in batch_results:
        all_results.extend(results)
    return all_results


def _extract_record_fields(
    record: Dict[str, Any],
    ocr_results: List[Dict[str, Any]],
) -> Dict[str, Any]:
    image_texts: List[Dict[str, Any]] = []
    ingredient_keyword_images = 0
    nutrition_keyword_images = 0

    for result in ocr_results:
        text = compact_text(str(result.get("text") or ""))
        ingredient_markers = (
            "食用盐",
            "白砂糖",
            "饮用水",
            "植物油",
            "食品添加剂",
            "生产许可证",
            "执行标准",
            "保质期",
        )
        has_ingredient = (
            "配料表" in text
            or "配料信息" in text
            or (
                "配料" in text
                and any(marker in text for marker in ingredient_markers)
            )
        )
        has_nutrition = (
            "营养成分" in text
            or "营养素参考值" in text
            or "NRV" in text.upper()
        )
        if has_ingredient:
            ingredient_keyword_images += 1
        if has_nutrition:
            nutrition_keyword_images += 1
        image_texts.append(
            {
                "file": str(result.get("source_image") or ""),
                "text": text,
                "has_ingredient_keyword": has_ingredient,
                "has_nutrition_keyword": has_nutrition,
            }
        )

    extracted = extract_fields_from_ocr(ocr_results)
    ingredients = str(extracted.get("ingredients") or "").strip()
    nutrition = extracted.get("nutrition") or {}
    nutrition_fields_count = sum(
        1 for value in nutrition.values() if value is not None
    )
    plausible_nutrition_fields = _plausible_nutrition_field_count(nutrition)
    barcode_ocr = str(extracted.get("barcode") or "").strip()

    enriched = dict(record)
    enriched.update(
        {
            "ocr_status": "ok" if ocr_results else "empty",
            "ocr_images_processed": len(ocr_results),
            "ocr_images_with_ingredient_keyword": ingredient_keyword_images,
            "ocr_images_with_nutrition_keyword": nutrition_keyword_images,
            "ocr_has_ingredient_label_text": ingredient_keyword_images > 0,
            "ocr_has_nutrition_label_text": nutrition_keyword_images > 0,
            "ingredients": ingredients,
            "ocr_has_ingredients": len(ingredients) >= 4,
            "ingredient_source_image": str(
                extracted.get("ingredient_source_image") or ""
            ),
            "nutrition": nutrition,
            "ocr_nutrition_fields_count": nutrition_fields_count,
            "ocr_has_nutrition": nutrition_fields_count >= 2,
            "ocr_plausible_nutrition_fields_count": plausible_nutrition_fields,
            "ocr_has_plausible_nutrition": plausible_nutrition_fields >= 2,
            "nutrition_raw": str(extracted.get("nutrition_raw") or ""),
            "barcode_ocr": barcode_ocr,
            "ocr_barcode_recovered": bool(
                barcode_ocr and not record.get("barcode")
            ),
            "best_ocr_image": str(extracted.get("best_ocr_image") or ""),
            "ocr_score": int(extracted.get("ocr_score") or 0),
            "ocr_image_texts": image_texts,
            "ocr_captured_at": _now_iso(),
            "ocr_errors": [],
        }
    )
    return enriched


def run_detail_ocr(
    input_path: str,
    output_prefix: str,
    workdir: str,
    batch_size: int = 40,
    timeout: int = 600,
    limit: int = 0,
    resume: bool = False,
    keep_workdir: bool = False,
    existing_ocr_path: Optional[str] = None,
    incremental: bool = False,
    prepare_workers: int = 8,
    batch_workers: int = 4,
    logger=None,
) -> List[Dict[str, Any]]:
    with open(input_path, "r", encoding="utf-8") as source:
        loaded = json.load(source)
    if not isinstance(loaded, list):
        raise ValueError("input JSON must contain a list of product records")
    records = [record for record in loaded if isinstance(record, dict)]
    if limit > 0:
        records = records[:limit]

    existing_results_by_sku: Dict[str, List[Dict[str, Any]]] = {}
    processed_keys_by_sku: Dict[str, set] = defaultdict(set)
    if incremental:
        if not existing_ocr_path:
            raise ValueError("existing OCR path is required in incremental mode")
        existing_results_by_sku = _load_existing_ocr_results(existing_ocr_path)
        for sku_id, existing_results in existing_results_by_sku.items():
            processed_keys_by_sku[sku_id] = {
                _path_key(str(result.get("source_image") or ""))
                for result in existing_results
                if result.get("source_image")
            }

    prepared_dir = os.path.join(workdir, "prepared")
    os.makedirs(prepared_dir, exist_ok=True)

    prepared_entries: List[tuple] = []
    prepare_errors: Dict[str, List[str]] = defaultdict(list)
    prepare_jobs: List[tuple] = []
    reused_images = 0
    image_order = 0
    for record in records:
        sku_id = str(record.get("sku_id") or "")
        for index, relative_path in enumerate(
            record.get("detail_image_files") or [],
            1,
        ):
            if _path_key(str(relative_path)) in processed_keys_by_sku.get(
                sku_id,
                set(),
            ):
                reused_images += 1
                continue
            image_order += 1
            source_path = os.path.abspath(str(relative_path))
            if not os.path.exists(source_path):
                prepare_errors[sku_id].append(
                    "missing detail image: {}".format(relative_path)
                )
                continue
            target_path = os.path.join(
                prepared_dir,
                "{}_{:02d}.jpg".format(sku_id, index),
            )
            if not os.path.exists(target_path):
                prepare_jobs.append(
                    (
                        image_order,
                        sku_id,
                        index,
                        source_path,
                        target_path,
                        relative_path,
                    )
                )
                continue
            if not _prepared_image_is_valid(target_path):
                try:
                    os.remove(target_path)
                except OSError:
                    pass
                prepare_jobs.append(
                    (
                        image_order,
                        sku_id,
                        index,
                        source_path,
                        target_path,
                        relative_path,
                    )
                )
                continue
            absolute_target = os.path.abspath(target_path)
            prepared_entries.append(
                (
                    image_order,
                    absolute_target,
                    {
                        "sku_id": sku_id,
                        "source_image": relative_path,
                        "image_index": index,
                    },
                )
            )

    if prepare_jobs:
        worker_count = max(1, int(prepare_workers or 1))
        if logger:
            logger.info(
                "Preparing %s images with %s workers",
                len(prepare_jobs),
                worker_count,
            )
        with ProcessPoolExecutor(max_workers=worker_count) as executor:
            for job, error in zip(
                prepare_jobs,
                executor.map(_prepare_image_job, prepare_jobs),
            ):
                (
                    order,
                    sku_id,
                    index,
                    _,
                    target_path,
                    relative_path,
                ) = job
                if error:
                    prepare_errors[sku_id].append(error)
                    continue
                absolute_target = os.path.abspath(target_path)
                prepared_entries.append(
                    (
                        order,
                        absolute_target,
                        {
                            "sku_id": sku_id,
                            "source_image": relative_path,
                            "image_index": index,
                        },
                    )
                )

    prepared_entries.sort(key=lambda item: item[0])
    prepared_paths = [item[1] for item in prepared_entries]
    prepared_meta = {
        item[1]: item[2]
        for item in prepared_entries
    }

    whole_results = _run_cached_batches(
        prepared_paths,
        workdir=os.path.join(workdir, "whole_batches"),
        batch_size=batch_size,
        timeout=timeout,
        resume=resume,
        workers=batch_workers,
        logger=logger,
    )

    new_results_by_sku: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for result in whole_results:
        prepared_path = os.path.abspath(str(result.get("image") or ""))
        meta = prepared_meta.get(prepared_path)
        if not meta:
            continue
        item = dict(result)
        item["source_image"] = meta["source_image"]
        item["variant"] = "whole_3x"
        new_results_by_sku[meta["sku_id"]].append(item)

    enriched_records: List[Dict[str, Any]] = []
    for record in records:
        sku_id = str(record.get("sku_id") or "")
        combined_results = _merge_ocr_results(
            existing_results_by_sku.get(sku_id, []),
            new_results_by_sku.get(sku_id, []),
        )
        enriched = _extract_record_fields(record, combined_results)
        errors = list(prepare_errors.get(sku_id, []))
        if not combined_results:
            errors.append("no OCR result for product")
        enriched["ocr_errors"] = errors
        enriched_records.append(enriched)

    export_detail_ocr(
        enriched_records,
        output_prefix=output_prefix,
        metadata={
            "input_path": input_path,
            "workdir": workdir,
            "prepared_images": len(prepared_paths),
            "reused_ocr_images": reused_images,
            "existing_ocr_path": existing_ocr_path or "",
            "incremental": incremental,
            "batch_size": batch_size,
            "batch_workers": batch_workers,
            "resume": resume,
        },
    )

    if not keep_workdir and os.path.isdir(workdir):
        shutil.rmtree(workdir, ignore_errors=True)
    return enriched_records


def _rate(count: int, total: int) -> str:
    return "{:.1f}%".format(count * 100.0 / total) if total else "0.0%"


def export_detail_ocr(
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
        ("category", "食品类别"),
        ("sku_id", "京东SKU"),
        ("name", "商品名称"),
        ("ocr_status", "OCR状态"),
        ("ocr_images_processed", "OCR图片数"),
        ("ocr_has_ingredient_label_text", "识别到配料关键词"),
        ("ingredients", "OCR配料表"),
        ("ocr_has_ingredients", "提取到配料"),
        ("ingredient_source_image", "配料来源图片"),
        ("ocr_has_nutrition_label_text", "识别到营养关键词"),
        ("nutrition", "OCR营养成分"),
        ("ocr_nutrition_fields_count", "营养字段数"),
        ("ocr_has_nutrition", "提取到营养成分"),
        ("ocr_has_plausible_nutrition", "营养数值范围通过"),
        ("nutrition_raw", "营养成分OCR原文"),
        ("barcode_ocr", "图片OCR条码"),
        ("ocr_barcode_recovered", "补回条码"),
        ("best_ocr_image", "最佳OCR图片"),
        ("ocr_score", "OCR质量分"),
        ("ocr_errors", "OCR错误"),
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

    total = len(records)
    ingredient_label = sum(
        1 for record in records if record.get("ocr_has_ingredient_label_text")
    )
    ingredient_extracted = sum(
        1 for record in records if record.get("ocr_has_ingredients")
    )
    nutrition_label = sum(
        1 for record in records if record.get("ocr_has_nutrition_label_text")
    )
    nutrition_extracted = sum(
        1 for record in records if record.get("ocr_has_nutrition")
    )
    nutrition_plausible = sum(
        1 for record in records if record.get("ocr_has_plausible_nutrition")
    )
    either = sum(
        1
        for record in records
        if record.get("ocr_has_ingredients")
        or record.get("ocr_has_nutrition")
    )
    barcode_recovered = sum(
        1 for record in records if record.get("ocr_barcode_recovered")
    )
    images_processed = sum(
        int(record.get("ocr_images_processed") or 0) for record in records
    )

    by_category: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for record in records:
        by_category[str(record.get("category") or "未分类")].append(record)

    lines = [
        "# 京东详情图 OCR 提取摘要",
        "",
        "- 商品数：{}".format(total),
        "- OCR 图片数：{}".format(images_processed),
        "- 增量复用旧 OCR 图片：{}".format(
            int(metadata.get("reused_ocr_images") or 0)
        ),
        "- 本次新增 OCR 图片：{}".format(
            int(metadata.get("prepared_images") or 0)
        ),
        "- 识别到配料表关键词：{} / {}（{}）".format(
            ingredient_label,
            total,
            _rate(ingredient_label, total),
        ),
        "- 成功提取配料文本：{} / {}（{}）".format(
            ingredient_extracted,
            total,
            _rate(ingredient_extracted, total),
        ),
        "- 识别到营养成分表关键词：{} / {}（{}）".format(
            nutrition_label,
            total,
            _rate(nutrition_label, total),
        ),
        "- 成功提取营养数值：{} / {}（{}）".format(
            nutrition_extracted,
            total,
            _rate(nutrition_extracted, total),
        ),
        "- 营养数值通过基础范围检查：{} / {}（{}）".format(
            nutrition_plausible,
            total,
            _rate(nutrition_plausible, total),
        ),
        "- 至少提取到配料或营养之一：{} / {}（{}）".format(
            either,
            total,
            _rate(either, total),
        ),
        "- 通过 OCR 补回有效条码：{}".format(barcode_recovered),
        "",
        "## 分类覆盖率",
        "",
        "| 类别 | 商品数 | OCR图片 | 配料关键词 | 配料提取 | 营养关键词 | 营养提取 | 营养范围通过 | 至少一项 | OCR补回条码 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    for category, rows in sorted(
        by_category.items(),
        key=lambda item: (-len(item[1]), item[0]),
    ):
        category_images = sum(
            int(row.get("ocr_images_processed") or 0) for row in rows
        )
        category_ingredient_label = sum(
            1 for row in rows if row.get("ocr_has_ingredient_label_text")
        )
        category_ingredient = sum(
            1 for row in rows if row.get("ocr_has_ingredients")
        )
        category_nutrition_label = sum(
            1 for row in rows if row.get("ocr_has_nutrition_label_text")
        )
        category_nutrition = sum(
            1 for row in rows if row.get("ocr_has_nutrition")
        )
        category_nutrition_plausible = sum(
            1 for row in rows if row.get("ocr_has_plausible_nutrition")
        )
        category_either = sum(
            1
            for row in rows
            if row.get("ocr_has_ingredients")
            or row.get("ocr_has_nutrition")
        )
        category_barcode = sum(
            1 for row in rows if row.get("ocr_barcode_recovered")
        )
        lines.append(
            "| {} | {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
                category,
                len(rows),
                category_images,
                category_ingredient_label,
                category_ingredient,
                category_nutrition_label,
                category_nutrition,
                category_nutrition_plausible,
                category_either,
                category_barcode,
            )
        )

    lines.extend(
        [
            "",
            "## 说明",
            "",
            "- OCR 对象为输入详情图索引中的全部已下载详情图。",
            "- 图片先放大到 3 倍（最长边不超过 3600 像素），再使用 Windows 简体中文 OCR 批量识别。",
            "- “关键词”表示 OCR 文本中出现“配料”或“营养/NRV”；“提取”表示进一步解析出配料文本或至少 2 个营养字段。",
            "- “营养范围通过”要求能量、蛋白质、脂肪、碳水、钠中至少 2 项落在常见每 100g/100mL 范围内。",
            "- 本统计覆盖输入索引中已下载的全部详情图；若仍存在下载失败的图片，则未纳入识别。",
            "- OCR 结果可能受图片分辨率、字体、倾斜和排版影响，结构化数值应结合原图复核。",
            "- JSON：`{}`".format(json_path),
            "- CSV：`{}`".format(csv_path),
        ]
    )

    with open(summary_path, "w", encoding="utf-8") as output:
        output.write("\n".join(lines) + "\n")

    return {
        "json": json_path,
        "csv": csv_path,
        "summary": summary_path,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--input",
        default="data/category_foods_100_detail_images.json",
    )
    parser.add_argument(
        "--output-prefix",
        default="data/category_foods_100_ocr",
    )
    parser.add_argument(
        "--workdir",
        default="data/ocr_detail_work",
    )
    parser.add_argument("--batch-size", type=int, default=40)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--keep-workdir", action="store_true")
    parser.add_argument("--existing-ocr")
    parser.add_argument("--incremental", action="store_true")
    parser.add_argument("--prepare-workers", type=int, default=8)
    parser.add_argument("--batch-workers", type=int, default=4)
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    records = run_detail_ocr(
        input_path=args.input,
        output_prefix=args.output_prefix,
        workdir=args.workdir,
        batch_size=args.batch_size,
        timeout=args.timeout,
        limit=args.limit,
        resume=args.resume,
        keep_workdir=args.keep_workdir,
        existing_ocr_path=args.existing_ocr,
        incremental=args.incremental,
        prepare_workers=args.prepare_workers,
        batch_workers=args.batch_workers,
        logger=logging.getLogger("jdfood.ocr"),
    )
    print(
        json.dumps(
            {
                "records": len(records),
                "ingredients": sum(
                    1 for record in records if record.get("ocr_has_ingredients")
                ),
                "nutrition": sum(
                    1 for record in records if record.get("ocr_has_nutrition")
                ),
                "output_prefix": args.output_prefix,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
