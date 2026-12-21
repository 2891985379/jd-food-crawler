import argparse
import json
import logging
import os
import sys
from typing import Any, Dict, List, Optional, Set

from .category_crawler import CATEGORY_ORDER, crawl_category_foods
from .complete_report import export_complete_report
from .detail_images import complete_detail_images, fetch_detail_images
from .ocr_detail_batch import run_detail_ocr


def _load_records(path: str) -> List[Dict[str, Any]]:
    with open(path, "r", encoding="utf-8") as source:
        loaded = json.load(source)
    if not isinstance(loaded, list):
        return []
    return [record for record in loaded if isinstance(record, dict)]


def _index_by_sku(records: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    return {
        str(record.get("sku_id") or ""): record
        for record in records
        if record.get("sku_id")
    }


def _expected_skus(category_path: str) -> Set[str]:
    return set(_index_by_sku(_load_records(category_path)))


def _detail_url_index_ready(path: str, expected_skus: Set[str]) -> bool:
    if not os.path.exists(path):
        return False
    by_sku = _index_by_sku(_load_records(path))
    if not expected_skus.issubset(by_sku):
        return False
    for sku_id in expected_skus:
        record = by_sku[sku_id]
        urls = record.get("detail_image_urls") or []
        if record.get("detail_image_fetch_status") not in ("ok", "empty"):
            return False
        if int(record.get("detail_image_url_count") or 0) != len(urls):
            return False
    return True


def _detail_index_complete(path: str, expected_skus: Set[str]) -> bool:
    if not os.path.exists(path):
        return False
    by_sku = _index_by_sku(_load_records(path))
    if not expected_skus.issubset(by_sku):
        return False
    for sku_id in expected_skus:
        record = by_sku[sku_id]
        urls = record.get("detail_image_urls") or []
        files = record.get("detail_image_files") or []
        errors = record.get("detail_image_errors") or []
        if record.get("detail_image_fetch_status") not in ("ok", "empty"):
            return False
        if len(urls) != len(files) or errors:
            return False
    return True


def _ocr_index_complete(path: str, detail_path: str) -> bool:
    if not os.path.exists(path):
        return False
    ocr_by_sku = _index_by_sku(_load_records(path))
    for sku_id, detail in _index_by_sku(_load_records(detail_path)).items():
        ocr = ocr_by_sku.get(sku_id)
        if not ocr:
            return False
        expected_images = len(detail.get("detail_image_files") or [])
        if int(ocr.get("ocr_images_processed") or 0) < expected_images:
            return False
        if ocr.get("ocr_errors"):
            return False
    return True


def _existing_ocr_path(output_prefix: str) -> str:
    candidates = [
        output_prefix + "_ocr_all.json",
        output_prefix + "_ocr.json",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return ""


def run_pipeline(
    output_prefix: str = "data/category_foods_100",
    limit_per_category: int = 100,
    seed: int = 20261220,
    crawl_delay: float = 0.6,
    detail_delay: float = 0.03,
    image_dir: str = "data/detail_images",
    ocr_workdir: str = "",
    ocr_batch_size: int = 40,
    ocr_timeout: int = 600,
    prepare_workers: int = 8,
    batch_workers: int = 4,
    resume: bool = False,
    skip_crawl: bool = False,
    skip_details: bool = False,
    skip_ocr: bool = False,
    skip_report: bool = False,
    logger=None,
) -> Dict[str, Any]:
    category_path = output_prefix + ".json"
    detail_url_path = output_prefix + "_detail_images.json"
    detail_urls_path = output_prefix + "_detail_images_urls.json"
    detail_all_path = output_prefix + "_detail_images_all.json"
    ocr_path = output_prefix + "_ocr_all.json"
    report_path = output_prefix + "_complete_report.md"
    combined_json_path = output_prefix + "_complete.json"
    combined_csv_path = output_prefix + "_complete.csv"

    if not skip_crawl:
        records = crawl_category_foods(
            output_prefix=output_prefix,
            limit_per_category=limit_per_category,
            seed=seed,
            delay=max(crawl_delay, 0.0),
            resume=resume,
            logger=logger,
        )
        if not records:
            raise RuntimeError("category crawl returned no records")
    elif not os.path.exists(category_path):
        raise FileNotFoundError(
            "category data is missing: {}".format(category_path)
        )

    expected_skus = _expected_skus(category_path)
    if not expected_skus:
        raise RuntimeError("category data contains no valid SKU records")

    if not skip_details:
        if _detail_index_complete(detail_all_path, expected_skus):
            if logger:
                logger.info("all detail images are already downloaded")
        else:
            if _detail_url_index_ready(detail_url_path, expected_skus):
                url_index_path = detail_url_path
            else:
                url_index_path = detail_urls_path
                if not (
                    resume
                    and _detail_url_index_ready(url_index_path, expected_skus)
                ):
                    fetch_detail_images(
                        input_path=category_path,
                        output_prefix=output_prefix + "_detail_images_urls",
                        image_dir=image_dir,
                        download_limit=0,
                        delay=max(detail_delay, 0.0),
                        resume=resume,
                        logger=logger,
                    )
            complete_detail_images(
                input_path=url_index_path,
                output_prefix=output_prefix + "_detail_images_all",
                image_dir=image_dir,
                delay=max(detail_delay, 0.0),
                resume=resume,
                logger=logger,
            )
    elif not os.path.exists(detail_all_path):
        raise FileNotFoundError(
            "detail image index is missing: {}".format(detail_all_path)
        )

    if not skip_ocr:
        if _ocr_index_complete(ocr_path, detail_all_path):
            if logger:
                logger.info("all detail images are already OCR processed")
        else:
            existing_ocr = (
                _existing_ocr_path(output_prefix)
                if resume
                else ""
            )
            workdir = ocr_workdir or os.path.join(
                os.path.dirname(os.path.abspath(output_prefix)),
                "ocr_detail_work_all",
            )
            run_detail_ocr(
                input_path=detail_all_path,
                output_prefix=output_prefix + "_ocr_all",
                workdir=workdir,
                batch_size=max(ocr_batch_size, 1),
                timeout=max(ocr_timeout, 1),
                resume=resume,
                existing_ocr_path=existing_ocr or None,
                incremental=bool(existing_ocr),
                prepare_workers=max(prepare_workers, 1),
                batch_workers=max(batch_workers, 1),
                logger=logger,
            )
    elif not os.path.exists(ocr_path):
        raise FileNotFoundError(
            "OCR result is missing: {}".format(ocr_path)
        )

    report_summary: Dict[str, Any] = {}
    if not skip_report:
        report_summary = export_complete_report(
            category_path=category_path,
            detail_path=detail_all_path,
            ocr_path=ocr_path,
            output_path=report_path,
            combined_json_path=combined_json_path,
            combined_csv_path=combined_csv_path,
        )

    category_records = _load_records(category_path)
    counts = {
        category: sum(
            1
            for record in category_records
            if record.get("category") == category
        )
        for category in CATEGORY_ORDER
    }
    return {
        "category_json": category_path,
        "detail_images_json": detail_all_path,
        "ocr_json": ocr_path,
        "report": report_path if not skip_report else "",
        "combined_json": combined_json_path if not skip_report else "",
        "combined_csv": combined_csv_path if not skip_report else "",
        "records": len(expected_skus),
        "counts": counts,
        "report_summary": report_summary,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "一键运行京东包装食品采集、全量详情图下载、OCR 和完整报告生成。"
        )
    )
    parser.add_argument(
        "--output-prefix",
        default="data/category_foods_100",
    )
    parser.add_argument("--limit-per-category", type=int, default=100)
    parser.add_argument("--seed", type=int, default=20261220)
    parser.add_argument("--crawl-delay", type=float, default=0.6)
    parser.add_argument("--detail-delay", type=float, default=0.03)
    parser.add_argument("--image-dir", default="data/detail_images")
    parser.add_argument("--ocr-workdir", default="")
    parser.add_argument("--ocr-batch-size", type=int, default=40)
    parser.add_argument("--ocr-timeout", type=int, default=600)
    parser.add_argument("--prepare-workers", type=int, default=8)
    parser.add_argument("--batch-workers", type=int, default=4)
    parser.add_argument(
        "--resume",
        action="store_true",
        help="复用已有采集、详情图和 OCR 结果",
    )
    parser.add_argument("--skip-crawl", action="store_true")
    parser.add_argument("--skip-details", action="store_true")
    parser.add_argument("--skip-ocr", action="store_true")
    parser.add_argument("--skip-report", action="store_true")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    args = build_parser().parse_args(argv)
    summary = run_pipeline(
        output_prefix=args.output_prefix,
        limit_per_category=args.limit_per_category,
        seed=args.seed,
        crawl_delay=args.crawl_delay,
        detail_delay=args.detail_delay,
        image_dir=args.image_dir,
        ocr_workdir=args.ocr_workdir,
        ocr_batch_size=args.ocr_batch_size,
        ocr_timeout=args.ocr_timeout,
        prepare_workers=args.prepare_workers,
        batch_workers=args.batch_workers,
        resume=args.resume,
        skip_crawl=args.skip_crawl,
        skip_details=args.skip_details,
        skip_ocr=args.skip_ocr,
        skip_report=args.skip_report,
        logger=logging.getLogger("jdfood.pipeline"),
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
