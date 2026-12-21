import argparse
import csv
import glob
import json
import logging
import os
import sys
import time
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List, Optional

from .http import create_session, download_image, get_text
from .parsers import extract_desc_image_urls, parse_jsonp


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _select_urls(urls: List[str], limit: int) -> List[str]:
    if limit == 0:
        return []
    if limit < 0 or len(urls) <= limit:
        return list(urls)
    if limit == 1:
        return urls[:1]

    selected = urls[:1] + urls[-(limit - 1) :]
    result: List[str] = []
    seen = set()
    for url in selected:
        if url not in seen:
            seen.add(url)
            result.append(url)
    return result


def _existing_file(target_base: str) -> str:
    matches = sorted(glob.glob(target_base + ".*"))
    return matches[0] if matches else ""


def _relative_path(path: str) -> str:
    try:
        return os.path.relpath(path).replace("\\", "/")
    except ValueError:
        return path.replace("\\", "/")


def _is_completed_detail_record(record: Dict[str, Any]) -> bool:
    url_count = int(record.get("detail_image_url_count") or 0)
    files = record.get("detail_image_files") or []
    errors = record.get("detail_image_errors") or []
    return (
        record.get("detail_image_fetch_status") in ("ok", "empty")
        and record.get("detail_image_download_limit") == -1
        and len(files) == url_count
        and not errors
    )


def _fetch_detail_image_urls(
    session,
    record: Dict[str, Any],
    logger=None,
) -> List[str]:
    sku_id = str(record.get("sku_id") or "")
    detail_ids: List[str] = []
    for value in (
        sku_id,
        record.get("product_id"),
        record.get("real_spu_id"),
    ):
        candidate = str(value or "").strip()
        if candidate.isdigit() and candidate not in detail_ids:
            detail_ids.append(candidate)

    page_url = str(
        record.get("page_url")
        or "https://item.m.jd.com/product/{}.html".format(sku_id)
    )
    last_error = ""

    for detail_id in detail_ids:
        desc_url = "https://dx.3.cn/desc/{}?cdn=2".format(detail_id)
        for attempt in range(2):
            try:
                desc_text = get_text(
                    session,
                    desc_url,
                    referer=page_url,
                    mobile=True,
                    retries=0,
                    timeout=30,
                )
            except Exception as error:
                last_error = str(error)
                if attempt == 0:
                    time.sleep(2.0)
                    continue
                break

            if not desc_text.strip():
                last_error = "empty description response"
                break

            try:
                payload = parse_jsonp(desc_text)
            except Exception as error:
                if "京东验证" in desc_text:
                    last_error = "JD risk verification page returned"
                    if attempt == 0:
                        time.sleep(3.0)
                        continue
                else:
                    last_error = "description JSONP parse failed: {}".format(error)
                break

            if not isinstance(payload, dict):
                last_error = "detail payload is not an object"
                break

            content = str(payload.get("content") or "")
            urls = extract_desc_image_urls(content)
            if urls:
                return urls
            last_error = "description contains no images"
            break

        if logger and detail_id != detail_ids[-1]:
            logger.info(
                "detail id %s unavailable for %s; trying fallback id",
                detail_id,
                sku_id,
            )

    if last_error == "description contains no images":
        return []
    if last_error:
        raise RuntimeError(last_error)
    return []


def _download_detail_images(
    session,
    record: Dict[str, Any],
    urls: List[str],
    image_dir: str,
) -> tuple:
    sku_id = str(record.get("sku_id") or "")
    page_url = str(
        record.get("page_url")
        or "https://item.m.jd.com/product/{}.html".format(sku_id)
    )
    files: List[str] = []
    errors: List[str] = []

    for index, url in enumerate(urls, 1):
        target_dir = os.path.join(image_dir, sku_id)
        os.makedirs(target_dir, exist_ok=True)
        target_base = os.path.join(
            target_dir,
            "detail_{:02d}".format(index),
        )
        existing = _existing_file(target_base)
        if existing:
            files.append(_relative_path(existing))
            continue

        try:
            path = download_image(
                session,
                url,
                target_base,
                referer=page_url,
            )
            files.append(_relative_path(path))
        except Exception as error:
            errors.append("detail image {} failed: {}".format(index, error))
    return files, errors


def fetch_detail_images(
    input_path: str,
    output_prefix: str,
    image_dir: str,
    download_limit: int = 4,
    delay: float = 0.35,
    limit: int = 0,
    resume: bool = False,
    logger=None,
) -> List[Dict[str, Any]]:
    with open(input_path, "r", encoding="utf-8") as source:
        source_records = json.load(source)
    if not isinstance(source_records, list):
        raise ValueError("input JSON must contain a list of product records")
    records = [record for record in source_records if isinstance(record, dict)]
    if limit > 0:
        records = records[:limit]

    json_path = output_prefix + ".json"
    existing_by_sku: Dict[str, Dict[str, Any]] = {}
    if resume and os.path.exists(json_path):
        with open(json_path, "r", encoding="utf-8") as source:
            loaded = json.load(source)
        if isinstance(loaded, list):
            existing_by_sku = {
                str(record.get("sku_id")): record
                for record in loaded
                if isinstance(record, dict) and record.get("sku_id")
            }

    session = create_session()
    results_by_sku: Dict[str, Dict[str, Any]] = {}
    failures: List[Dict[str, str]] = []

    for index, record in enumerate(records, 1):
        sku_id = str(record.get("sku_id") or "")
        if not sku_id:
            continue

        existing = existing_by_sku.get(sku_id)
        if (
            resume
            and existing
            and existing.get("detail_image_fetch_status") in ("ok", "empty")
            and existing.get("detail_image_download_limit") == download_limit
        ):
            results_by_sku[sku_id] = existing
            continue

        if logger:
            logger.info("[%s/%s] fetching detail images for %s", index, len(records), sku_id)

        result = dict(record)
        result["detail_image_fetch_status"] = "failed"
        result["detail_image_urls"] = []
        result["detail_image_url_count"] = 0
        result["detail_image_download_limit"] = download_limit
        result["detail_image_selected_urls"] = []
        result["detail_image_files"] = []
        result["detail_image_errors"] = []
        result["detail_image_captured_at"] = _now_iso()

        try:
            if (
                existing
                and existing.get("detail_image_fetch_status") in ("ok", "empty")
            ):
                all_urls = list(existing.get("detail_image_urls") or [])
            else:
                all_urls = _fetch_detail_image_urls(
                    session,
                    record,
                    logger=logger,
                )
            selected_urls = _select_urls(all_urls, download_limit)
            files, image_errors = _download_detail_images(
                session,
                record,
                selected_urls,
                image_dir=image_dir,
            )
            result["detail_image_fetch_status"] = "ok" if all_urls else "empty"
            result["detail_image_urls"] = all_urls
            result["detail_image_url_count"] = len(all_urls)
            result["detail_image_selected_urls"] = selected_urls
            result["detail_image_files"] = files
            result["detail_image_errors"] = image_errors
        except Exception as error:
            result["detail_image_errors"] = [str(error)]
            failures.append({"sku_id": sku_id, "error": str(error)})
            if logger:
                logger.warning("detail images failed %s: %s", sku_id, error)

        results_by_sku[sku_id] = result
        if index % 10 == 0:
            checkpoint = [
                results_by_sku[item["sku_id"]]
                for item in records
                if str(item.get("sku_id")) in results_by_sku
            ]
            with open(json_path, "w", encoding="utf-8") as output:
                json.dump(checkpoint, output, ensure_ascii=False, indent=2)

        if delay > 0 and index < len(records):
            time.sleep(delay)

    results = [
        results_by_sku[str(record.get("sku_id"))]
        for record in records
        if str(record.get("sku_id")) in results_by_sku
    ]
    export_detail_images(
        results,
        output_prefix=output_prefix,
        metadata={
            "input_path": input_path,
            "image_dir": image_dir,
            "download_limit": download_limit,
            "limit": limit,
            "resume": resume,
            "failures": failures,
        },
    )
    return results


def complete_detail_images(
    input_path: str,
    output_prefix: str,
    image_dir: str,
    delay: float = 0.03,
    resume: bool = False,
    logger=None,
) -> List[Dict[str, Any]]:
    with open(input_path, "r", encoding="utf-8") as source:
        loaded = json.load(source)
    if not isinstance(loaded, list):
        raise ValueError("input JSON must contain a list of product records")
    records = [record for record in loaded if isinstance(record, dict)]

    json_path = output_prefix + ".json"
    existing_by_sku: Dict[str, Dict[str, Any]] = {}
    if resume and os.path.exists(json_path):
        with open(json_path, "r", encoding="utf-8") as source:
            existing = json.load(source)
        if isinstance(existing, list):
            existing_by_sku = {
                str(record.get("sku_id")): record
                for record in existing
                if isinstance(record, dict) and record.get("sku_id")
            }

    session = create_session()
    results: List[Dict[str, Any]] = []
    failures: List[Dict[str, str]] = []

    for product_index, record in enumerate(records, 1):
        sku_id = str(record.get("sku_id") or "")
        if not sku_id:
            continue
        if (
            resume
            and sku_id in existing_by_sku
            and _is_completed_detail_record(existing_by_sku[sku_id])
        ):
            results.append(existing_by_sku[sku_id])
            continue

        urls = list(record.get("detail_image_urls") or [])
        selected_urls = list(record.get("detail_image_selected_urls") or [])
        selected_files = list(record.get("detail_image_files") or [])
        existing_url_to_file = {
            url: file_path
            for url, file_path in zip(selected_urls, selected_files)
            if url and file_path and os.path.exists(str(file_path))
        }

        if logger:
            logger.info(
                "[%s/%s] completing detail images for %s (%s URLs)",
                product_index,
                len(records),
                sku_id,
                len(urls),
            )

        result = dict(record)
        result["detail_image_selected_urls"] = selected_urls
        result["detail_image_selected_files"] = selected_files
        result["detail_image_files"] = []
        result["detail_image_all_downloaded_count"] = 0
        result["detail_image_download_limit"] = -1
        result["detail_image_errors"] = []

        all_files: List[str] = []
        errors: List[str] = []
        for url_index, url in enumerate(urls, 1):
            existing_path = existing_url_to_file.get(url)
            if existing_path:
                all_files.append(str(existing_path).replace("\\", "/"))
                continue

            target_base = os.path.join(
                image_dir,
                sku_id,
                "detail_{:04d}".format(url_index),
            )
            cached = _existing_file(target_base)
            if cached:
                all_files.append(_relative_path(cached))
                continue

            page_url = str(
                record.get("page_url")
                or "https://item.m.jd.com/product/{}.html".format(sku_id)
            )
            try:
                path = download_image(
                    session,
                    url,
                    target_base,
                    referer=page_url,
                )
                all_files.append(_relative_path(path))
            except Exception as error:
                errors.append(
                    "detail image {} failed: {}".format(url_index, error)
                )
                failures.append(
                    {
                        "sku_id": sku_id,
                        "url_index": str(url_index),
                        "error": str(error),
                    }
                )
            if delay > 0:
                time.sleep(delay)

        result["detail_image_files"] = all_files
        result["detail_image_all_downloaded_count"] = len(all_files)
        result["detail_image_errors"] = errors
        result["detail_image_fetch_status"] = "ok" if all_files else "empty"
        result["detail_image_captured_at"] = _now_iso()
        results.append(result)

        if product_index % 10 == 0:
            with open(json_path, "w", encoding="utf-8") as output:
                json.dump(results, output, ensure_ascii=False, indent=2)

    export_detail_images(
        results,
        output_prefix=output_prefix,
        metadata={
            "image_dir": image_dir,
            "download_limit": -1,
            "mode_note": "补齐全部详情图；已下载图片直接复用，仅下载缺失 URL。",
            "failures": failures,
        },
    )
    return results


def _rate(count: int, total: int) -> str:
    return "{:.1f}%".format(count * 100.0 / total) if total else "0.0%"


def export_detail_images(
    results: List[Dict[str, Any]],
    output_prefix: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    metadata = metadata or {}
    os.makedirs(os.path.dirname(os.path.abspath(output_prefix)), exist_ok=True)
    json_path = output_prefix + ".json"
    csv_path = output_prefix + ".csv"
    summary_path = output_prefix + "_summary.md"

    with open(json_path, "w", encoding="utf-8") as output:
        json.dump(results, output, ensure_ascii=False, indent=2)

    columns = [
        ("category", "食品类别"),
        ("sku_id", "京东SKU"),
        ("name", "商品名称"),
        ("detail_image_fetch_status", "详情图获取状态"),
        ("detail_image_url_count", "详情图URL数"),
        ("detail_image_selected_urls", "已选下载URL"),
        ("detail_image_files", "已下载文件"),
        ("detail_image_urls", "全部详情图URL"),
        ("detail_image_errors", "详情图错误"),
        ("page_url", "商品链接"),
        ("detail_image_captured_at", "抓取时间"),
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
        for record in results:
            writer.writerow(
                {
                    label: csv_safe(record.get(key))
                    for key, label in columns
                }
            )

    total = len(results)
    with_urls = [
        record for record in results if record.get("detail_image_url_count", 0) > 0
    ]
    downloaded = sum(
        len(record.get("detail_image_files") or []) for record in results
    )
    url_errors = sum(
        len(record.get("detail_image_errors") or []) for record in results
    )
    total_urls = sum(
        int(record.get("detail_image_url_count") or 0) for record in results
    )

    by_category: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for record in results:
        by_category[str(record.get("category") or "未分类")].append(record)

    lines = [
        "# 京东商品详情图片抓取摘要",
        "",
        "- 输入商品：{}".format(total),
        "- 获取到详情图 URL：{} / {}（{}）".format(
            len(with_urls),
            total,
            _rate(len(with_urls), total),
        ),
        "- 详情图 URL 总数：{}".format(total_urls),
        "- 已下载详情图：{}".format(downloaded),
        "- 下载模式：{}".format(
            metadata.get("mode_note")
            or (
                "全部详情图"
                if int(metadata.get("download_limit", 0)) < 0
                else "每商品最多 {} 张".format(
                    metadata.get("download_limit", 0)
                )
            )
        ),
        "- 失败或图片错误：{}".format(url_errors),
        "",
        "## 分类情况",
        "",
        "| 类别 | 商品数 | 有详情图商品 | 覆盖率 | 详情图URL总数 | 已下载图片 |",
        "|---|---:|---:|---:|---:|---:|",
    ]

    for category, rows in sorted(
        by_category.items(),
        key=lambda item: (-len(item[1]), item[0]),
    ):
        category_with_urls = sum(
            1 for row in rows if row.get("detail_image_url_count", 0) > 0
        )
        category_urls = sum(
            int(row.get("detail_image_url_count") or 0) for row in rows
        )
        category_files = sum(
            len(row.get("detail_image_files") or []) for row in rows
        )
        lines.append(
            "| {} | {} | {} | {} | {} | {} |".format(
                category,
                len(rows),
                category_with_urls,
                _rate(category_with_urls, len(rows)),
                category_urls,
                category_files,
            )
        )

    no_detail = [
        record
        for record in results
        if not record.get("detail_image_url_count")
    ]
    if no_detail:
        lines.extend(["", "## 无详情图样例", ""])
        for record in no_detail[:20]:
            lines.append(
                "- {}：{}".format(
                    record.get("sku_id"),
                    record.get("name", "")[:70],
                )
            )

    failures = metadata.get("failures") or []
    if failures:
        lines.extend(["", "## 请求失败样例", ""])
        for failure in failures[:20]:
            lines.append(
                "- {}：{}".format(
                    failure.get("sku_id"),
                    failure.get("error"),
                )
            )

    lines.extend(
        [
            "",
            "## 说明",
            "",
            "- 详情图 URL 来自京东公开描述接口 `dx.3.cn/desc/{skuId}`。",
            "- 14 位新 SKU 的详情接口为空时，会使用公开记录中的 `product_id` 或 `real_spu_id` 作为备用详情 ID。",
            "- 所有发现的详情图 URL 均写入 JSON/CSV。",
            "- `--download-limit -1` 可下载全部详情图，`0` 表示只获取 URL 不下载图片。",
            "- JSON：`{}`".format(json_path),
            "- CSV：`{}`".format(csv_path),
            "- 图片目录：`{}`".format(metadata.get("image_dir", "")),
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
        default="data/category_foods_100.json",
    )
    parser.add_argument(
        "--output-prefix",
        default="data/category_foods_100_detail_images",
    )
    parser.add_argument(
        "--image-dir",
        default="data/detail_images",
    )
    parser.add_argument("--download-limit", type=int, default=4)
    parser.add_argument("--delay", type=float, default=0.35)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--complete-all", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    if args.complete_all:
        results = complete_detail_images(
            input_path=args.input,
            output_prefix=args.output_prefix,
            image_dir=args.image_dir,
            delay=min(args.delay, 0.05),
            resume=args.resume,
            logger=logging.getLogger("jdfood.details"),
        )
    else:
        results = fetch_detail_images(
            input_path=args.input,
            output_prefix=args.output_prefix,
            image_dir=args.image_dir,
            download_limit=args.download_limit,
            delay=args.delay,
            limit=args.limit,
            resume=args.resume,
            logger=logging.getLogger("jdfood.details"),
        )
    print(
        json.dumps(
            {
                "records": len(results),
                "with_detail_urls": sum(
                    1
                    for record in results
                    if record.get("detail_image_url_count", 0) > 0
                ),
                "downloaded_images": sum(
                    int(
                        record.get("detail_image_all_downloaded_count")
                        or len(record.get("detail_image_files") or [])
                    )
                    for record in results
                ),
                "output_prefix": args.output_prefix,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
