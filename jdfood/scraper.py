import json
import os
import random
import shutil
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

from .browser import MobileItemClient
from .discovery import discover_products
from .export import export_records
from .http import create_session, download_image, get_text
from .ocr import ocr_detail_images
from .parsers import (
    extract_69_barcodes,
    extract_desc_image_urls,
    extract_fields_from_ocr,
    parse_jsonp,
)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _main_image_urls(item: Dict[str, Any]) -> List[str]:
    urls: List[str] = []
    seen = set()
    for raw_path in item.get("image") or []:
        if not isinstance(raw_path, str) or not raw_path:
            continue
        if raw_path.startswith("//"):
            url = "https:" + raw_path
        elif raw_path.startswith("http://") or raw_path.startswith("https://"):
            url = raw_path
        else:
            url = "https://img10.360buyimg.com/n1/" + raw_path.lstrip("/")
        if url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def _specification(item: Dict[str, Any], sku_id: str) -> str:
    selected = {}
    for entry in item.get("newColorSize") or []:
        if str(entry.get("skuId")) == str(sku_id):
            selected = entry
            break

    ignored = {
        "imagePath",
        "skuId",
        "sizeSequence",
        "specSequence",
        "colorSequence",
    }
    values: List[str] = []
    for key, value in selected.items():
        if key in ignored or value in (None, ""):
            continue
        text = str(value).strip()
        if text and text not in values:
            values.append(text)

    if not values:
        sale_props = item.get("salePropSeq") or {}
        for key in sorted(sale_props):
            sequence = sale_props.get(key) or []
            if sequence:
                values.append(str(sequence[0]))
    return " / ".join(values)


def _specs_from_groups(groups: Dict[str, Any]) -> Dict[str, str]:
    specs: Dict[str, str] = {}
    for group in groups.get("propGroups") or []:
        for attribute in group.get("atts") or []:
            name = str(attribute.get("attName") or "").strip()
            if not name:
                continue
            values = []
            for value in attribute.get("attVals") or []:
                text = str(value.get("attValName") or "").strip()
                if text:
                    values.append(text)
            if not values:
                values = [str(value).strip() for value in attribute.get("vals") or [] if str(value).strip()]
            if values:
                specs[name] = " / ".join(values)
    return specs


def _detail_image_urls(session, sku_id: str, page_url: str) -> List[str]:
    desc_url = "https://dx.3.cn/desc/{}?cdn=2".format(sku_id)
    desc_text = get_text(
        session,
        desc_url,
        referer=page_url,
        mobile=True,
    )
    payload = parse_jsonp(desc_text)
    content = payload.get("content") or ""
    return extract_desc_image_urls(content)


def _download_images(
    session,
    urls: List[str],
    target_dir: str,
    prefix: str,
    referer: str,
    limit: int,
    errors: List[str],
    prefer_tail: bool = False,
) -> List[str]:
    files: List[str] = []
    selected_urls = urls
    if limit > 0 and len(urls) > limit:
        if prefer_tail and limit > 2:
            selected_urls = urls[:2] + urls[-(limit - 2) :]
        else:
            selected_urls = urls[:limit]
    elif limit == 0:
        selected_urls = []

    for index, url in enumerate(selected_urls, 1):
        target_base = os.path.join(target_dir, "{}_{:02d}".format(prefix, index))
        try:
            path = download_image(session, url, target_base, referer=referer)
            files.append(path.replace("\\", "/"))
        except Exception as error:
            errors.append("{} image {} failed: {}".format(prefix, index, error))
    return files


def _save_json(path: str, value: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as output:
        json.dump(value, output, ensure_ascii=False, indent=2)


def _load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as source:
        return json.load(source)


def _select_flavor_ingredients(name: str, ingredients: str) -> str:
    if not ingredients:
        return ingredients
    flavors = (
        "香辣味",
        "卤香味",
        "藤椒味",
        "泡椒味",
        "柠檬味",
        "酸辣味",
        "麻辣味",
        "五香味",
        "山椒味",
    )
    markers = []
    for flavor in flavors:
        marker = flavor + "配料表"
        start = ingredients.find(marker)
        while start >= 0:
            markers.append((start, start + len(marker), flavor))
            start = ingredients.find(marker, start + 1)
    if not markers:
        return ingredients
    markers.sort()

    for index, (start, content_start, flavor) in enumerate(markers):
        if flavor not in name:
            continue
        content_end = markers[index + 1][0] if index + 1 < len(markers) else len(ingredients)
        selected = ingredients[content_start:content_end].lstrip(":：")
        if len(selected) >= 4:
            return selected
    return ingredients


def scrape(
    output_dir: str = "data",
    max_products: int = 30,
    delay: float = 1.5,
    max_main_images: int = 6,
    max_detail_images: int = 10,
    enable_ocr: bool = True,
    headless: bool = True,
    force: bool = False,
    ranking_keys: Optional[List[str]] = None,
    logger=None,
) -> List[Dict[str, Any]]:
    output_dir = os.path.abspath(output_dir)
    raw_dir = os.path.join(output_dir, "raw")
    images_dir = os.path.join(output_dir, "images")
    os.makedirs(raw_dir, exist_ok=True)
    os.makedirs(images_dir, exist_ok=True)

    def log(message: str) -> None:
        if logger:
            logger.info(message)

    session = create_session()
    products = discover_products(ranking_keys=ranking_keys, session=session)
    if max_products and max_products > 0:
        products = products[:max_products]
    log("discovered {} unique products".format(len(products)))

    records: List[Dict[str, Any]] = []
    with MobileItemClient(headless=headless) as browser:
        for index, product in enumerate(products, 1):
            sku_id = product["sku_id"]
            product_raw_dir = os.path.join(raw_dir, sku_id)
            record_path = os.path.join(product_raw_dir, "record.json")
            if not force and os.path.exists(record_path):
                existing = _load_json(record_path)
                if existing.get("status") == "ok" and not existing.get("errors"):
                    records.append(existing)
                    log("[{}/{}] {} loaded from cache".format(index, len(products), sku_id))
                    continue

            log("[{}/{}] collecting {}".format(index, len(products), sku_id))
            errors: List[str] = []
            record: Dict[str, Any] = {
                "sku_id": sku_id,
                "barcode": "",
                "barcode_candidates": [],
                "barcode_source": "",
                "name": "",
                "brand": "",
                "specification": "",
                "specs": {},
                "ingredients": "",
                "nutrition": {},
                "nutrition_raw": "",
                "main_image_urls": [],
                "detail_image_urls": [],
                "main_image_files": [],
                "detail_image_files": [],
                "page_url": "https://item.m.jd.com/product/{}.html".format(sku_id),
                "rankings": product.get("rankings") or [],
                "captured_at": _now_iso(),
                "ingredient_source_image": "",
                "best_ocr_image": "",
                "ocr_score": 0,
                "status": "failed",
                "errors": errors,
            }

            try:
                item = browser.get_item(sku_id)
                _save_json(os.path.join(product_raw_dir, "item.json"), item)
                jd_barcodes = extract_69_barcodes(
                    str(item.get("upc") or ""), sku_id=sku_id
                )
                if jd_barcodes:
                    record["barcode"] = ";".join(jd_barcodes)
                    record["barcode_candidates"] = jd_barcodes
                    record["barcode_source"] = "jd_mobile_item_info.upc"
                record["name"] = str(item.get("skuName") or product.get("seed_name") or "").strip()
                record["brand"] = str(item.get("brandName") or "").strip()
                record["specification"] = _specification(item, sku_id)
                try:
                    spec_groups = browser.get_specification()
                    record["specs"] = _specs_from_groups(spec_groups)
                except Exception as error:
                    errors.append("specification failed: {}".format(error))

                for spec_name, spec_value in record["specs"].items():
                    if any(keyword in spec_name for keyword in ("条码", "条形码", "EAN", "GTIN")):
                        digits = "".join(char for char in spec_value if char.isdigit())
                        if digits:
                            record["barcode"] = digits
                    if "配料" in spec_name and len(spec_value) >= 2:
                        record["ingredients"] = spec_value
                record["main_image_urls"] = _main_image_urls(item)

                product_image_dir = os.path.join(images_dir, sku_id)
                record["main_image_files"] = _download_images(
                    session,
                    record["main_image_urls"],
                    product_image_dir,
                    "main",
                    record["page_url"],
                    max_main_images,
                    errors,
                )

                try:
                    detail_urls = _detail_image_urls(session, sku_id, record["page_url"])
                    record["detail_image_urls"] = detail_urls
                    record["detail_image_files"] = _download_images(
                        session,
                        detail_urls,
                        product_image_dir,
                        "detail",
                        record["page_url"],
                        max_detail_images,
                        errors,
                        prefer_tail=True,
                    )
                except Exception as error:
                    errors.append("detail images failed: {}".format(error))

                if enable_ocr and record["detail_image_files"]:
                    ocr_work_dir = os.path.join(product_raw_dir, "ocr_work")
                    try:
                        ocr_results = ocr_detail_images(
                            record["detail_image_files"],
                            ocr_work_dir,
                        )
                        _save_json(os.path.join(product_raw_dir, "ocr.json"), ocr_results)
                        extracted = extract_fields_from_ocr(ocr_results)
                        if not record["barcode"]:
                            record["barcode"] = extracted["barcode"]
                        if not record["ingredients"]:
                            record["ingredients"] = extracted["ingredients"]
                        record["ingredients"] = _select_flavor_ingredients(
                            record["name"], record["ingredients"]
                        )
                        record["ingredient_source_image"] = extracted["ingredient_source_image"]
                        record["nutrition"] = extracted["nutrition"]
                        record["nutrition_raw"] = extracted["nutrition_raw"]
                        record["best_ocr_image"] = extracted["best_ocr_image"]
                        record["ocr_score"] = extracted["ocr_score"]
                    except Exception as error:
                        errors.append("OCR failed: {}".format(error))
                    finally:
                        shutil.rmtree(ocr_work_dir, ignore_errors=True)

                record["status"] = "ok"
            except Exception as error:
                errors.append(str(error))

            _save_json(record_path, record)
            records.append(record)
            if delay > 0 and index < len(products):
                time.sleep(delay + random.uniform(0, min(delay * 0.5, 0.8)))

    paths = export_records(records, output_dir)
    log("exported CSV: {}".format(paths["csv"]))
    log("exported JSON: {}".format(paths["json"]))
    return records


def refresh_existing_barcodes(
    output_dir: str = "data",
    logger=None,
) -> List[Dict[str, Any]]:
    output_dir = os.path.abspath(output_dir)
    records_path = os.path.join(output_dir, "jd_chicken_feet.json")
    if not os.path.exists(records_path):
        raise RuntimeError("records file does not exist: {}".format(records_path))
    records = _load_json(records_path)

    def log(message: str) -> None:
        if logger:
            logger.info(message)

    with MobileItemClient() as browser:
        for index, record in enumerate(records, 1):
            sku_id = str(record.get("sku_id") or "")
            log("[{}/{}] refreshing barcode for {}".format(index, len(records), sku_id))
            item = browser.get_item(sku_id)
            barcodes = extract_69_barcodes(
                str(item.get("upc") or ""), sku_id=sku_id
            )
            if barcodes:
                record["barcode"] = ";".join(barcodes)
                record["barcode_candidates"] = barcodes
                record["barcode_source"] = "jd_mobile_item_info.upc"

            raw_item_path = os.path.join(output_dir, "raw", sku_id, "item.json")
            if os.path.exists(raw_item_path):
                raw_item = _load_json(raw_item_path)
                if item.get("upc"):
                    raw_item["upc"] = item["upc"]
                    _save_json(raw_item_path, raw_item)
            _save_json(
                os.path.join(output_dir, "raw", sku_id, "record.json"),
                record,
            )

    paths = export_records(records, output_dir)
    log("exported CSV: {}".format(paths["csv"]))
    log("exported JSON: {}".format(paths["json"]))
    return records


def reprocess_existing_ocr(
    output_dir: str = "data",
    logger=None,
) -> List[Dict[str, Any]]:
    output_dir = os.path.abspath(output_dir)
    records_path = os.path.join(output_dir, "jd_chicken_feet.json")
    if not os.path.exists(records_path):
        raise RuntimeError("records file does not exist: {}".format(records_path))
    records = _load_json(records_path)

    def log(message: str) -> None:
        if logger:
            logger.info(message)

    for index, record in enumerate(records, 1):
        detail_files = record.get("detail_image_files") or []
        if not detail_files:
            continue
        sku_id = record.get("sku_id") or "unknown"
        raw_dir = os.path.join(output_dir, "raw", sku_id)
        ocr_work_dir = os.path.join(raw_dir, "ocr_work")
        log("[{}/{}] reprocessing OCR for {}".format(index, len(records), sku_id))
        try:
            ocr_results = ocr_detail_images(detail_files, ocr_work_dir)
            _save_json(os.path.join(raw_dir, "ocr.json"), ocr_results)
            extracted = extract_fields_from_ocr(ocr_results)
            spec_has_ingredients = any(
                "配料" in name for name in (record.get("specs") or {})
            )
            if not spec_has_ingredients and extracted["ingredients"]:
                record["ingredients"] = extracted["ingredients"]
                record["ingredient_source_image"] = extracted["ingredient_source_image"]
            record["ingredients"] = _select_flavor_ingredients(
                record.get("name") or "", record.get("ingredients") or ""
            )
            if any(value is not None for value in (extracted["nutrition"] or {}).values()):
                record["nutrition"] = extracted["nutrition"]
                record["nutrition_raw"] = extracted["nutrition_raw"]
            if not record.get("barcode") and extracted["barcode"]:
                record["barcode"] = extracted["barcode"]
            record["best_ocr_image"] = extracted["best_ocr_image"]
            record["ocr_score"] = extracted["ocr_score"]
            record["errors"] = [
                error
                for error in record.get("errors") or []
                if not str(error).startswith("OCR failed")
            ]
        except Exception as error:
            record["errors"] = list(record.get("errors") or []) + [
                "OCR failed: {}".format(error)
            ]
        finally:
            shutil.rmtree(ocr_work_dir, ignore_errors=True)
        _save_json(os.path.join(raw_dir, "record.json"), record)

    paths = export_records(records, output_dir)
    log("exported CSV: {}".format(paths["csv"]))
    log("exported JSON: {}".format(paths["json"]))
    return records
