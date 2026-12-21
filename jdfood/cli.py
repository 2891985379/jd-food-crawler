import argparse
import logging
import sys
from typing import List, Optional

from .scraper import refresh_existing_barcodes, reprocess_existing_ocr, scrape


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="采集京东公开榜单中的鸡爪/凤爪商品信息、图片、配料表和营养成分表。"
    )
    parser.add_argument(
        "--output",
        default="data",
        help="输出目录，默认 data",
    )
    parser.add_argument(
        "--max-products",
        type=int,
        default=30,
        help="最多采集的商品数；设为 0 表示不限制",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=1.5,
        help="商品详情页之间的基础等待秒数",
    )
    parser.add_argument(
        "--max-main-images",
        type=int,
        default=6,
        help="每个商品最多下载的主图数",
    )
    parser.add_argument(
        "--max-detail-images",
        type=int,
        default=10,
        help="每个商品最多下载的详情图数",
    )
    parser.add_argument(
        "--no-ocr",
        action="store_true",
        help="只下载图片和基础字段，不执行 Windows OCR",
    )
    parser.add_argument(
        "--headed",
        action="store_true",
        help="显示浏览器窗口，便于人工排查风控页",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="忽略已有成功缓存并重新采集",
    )
    parser.add_argument(
        "--ranking-keys",
        nargs="*",
        default=None,
        help="自定义京东排行榜 key；不传则使用内置鸡爪相关榜单",
    )
    parser.add_argument(
        "--reprocess-ocr",
        action="store_true",
        help="不访问商品页，仅用已下载详情图重新执行 OCR 并导出",
    )
    parser.add_argument(
        "--refresh-barcodes",
        action="store_true",
        help="refresh 69 barcodes from JD mobile item info without re-downloading images",
    )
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
    if args.refresh_barcodes:
        records = refresh_existing_barcodes(
            output_dir=args.output,
            logger=logging.getLogger("jdfood"),
        )
    elif args.reprocess_ocr:
        records = reprocess_existing_ocr(
            output_dir=args.output,
            logger=logging.getLogger("jdfood"),
        )
    else:
        records = scrape(
            output_dir=args.output,
            max_products=args.max_products,
            delay=max(args.delay, 0.0),
            max_main_images=max(args.max_main_images, 0),
            max_detail_images=max(args.max_detail_images, 0),
            enable_ocr=not args.no_ocr,
            headless=not args.headed,
            force=args.force,
            ranking_keys=args.ranking_keys,
            logger=logging.getLogger("jdfood"),
        )
    success = sum(1 for record in records if record.get("status") == "ok")
    print("采集完成：{} / {} 个商品成功".format(success, len(records)))
    print("结果文件：{}".format(args.output))
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
