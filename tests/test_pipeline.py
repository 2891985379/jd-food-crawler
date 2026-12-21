import json
import os
import tempfile
import unittest

from jdfood.pipeline import (
    _detail_index_complete,
    _detail_url_index_ready,
    _ocr_index_complete,
    run_pipeline,
)


def _write_json(path, payload):
    with open(path, "w", encoding="utf-8") as output:
        json.dump(payload, output, ensure_ascii=False)


class PipelineIndexTests(unittest.TestCase):
    def test_detail_url_index_requires_every_expected_sku(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "detail.json")
            _write_json(
                path,
                [
                    {
                        "sku_id": "1",
                        "detail_image_fetch_status": "ok",
                        "detail_image_url_count": 1,
                        "detail_image_urls": ["https://example.test/a.jpg"],
                    }
                ],
            )
            self.assertTrue(_detail_url_index_ready(path, {"1"}))
            self.assertFalse(_detail_url_index_ready(path, {"1", "2"}))

    def test_detail_complete_requires_all_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "detail.json")
            record = {
                "sku_id": "1",
                "detail_image_fetch_status": "ok",
                "detail_image_urls": ["a", "b"],
                "detail_image_files": ["a.jpg"],
                "detail_image_errors": [],
            }
            _write_json(path, [record])
            self.assertFalse(_detail_index_complete(path, {"1"}))
            record["detail_image_files"] = ["a.jpg", "b.jpg"]
            _write_json(path, [record])
            self.assertTrue(_detail_index_complete(path, {"1"}))

    def test_ocr_complete_requires_all_detail_images(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            detail_path = os.path.join(temp_dir, "detail.json")
            ocr_path = os.path.join(temp_dir, "ocr.json")
            _write_json(
                detail_path,
                [
                    {
                        "sku_id": "1",
                        "detail_image_files": ["a.jpg", "b.jpg"],
                    }
                ],
            )
            _write_json(
                ocr_path,
                [
                    {
                        "sku_id": "1",
                        "ocr_images_processed": 1,
                        "ocr_errors": [],
                    }
                ],
            )
            self.assertFalse(_ocr_index_complete(ocr_path, detail_path))
            _write_json(
                ocr_path,
                [
                    {
                        "sku_id": "1",
                        "ocr_images_processed": 2,
                        "ocr_errors": [],
                    }
                ],
            )
            self.assertTrue(_ocr_index_complete(ocr_path, detail_path))


class PipelineOrchestrationTests(unittest.TestCase):
    def test_pipeline_can_generate_report_from_existing_stages(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            prefix = os.path.join(temp_dir, "sample")
            _write_json(
                prefix + ".json",
                [
                    {
                        "sku_id": "1",
                        "category": "坚果",
                        "name": "测试商品",
                        "brand": "测试品牌",
                        "has_69_barcode": True,
                        "has_any_valid_ean": True,
                        "main_image_urls": ["https://example.test/main.jpg"],
                    }
                ],
            )
            _write_json(
                prefix + "_detail_images_all.json",
                [
                    {
                        "sku_id": "1",
                        "category": "坚果",
                        "name": "测试商品",
                        "detail_image_fetch_status": "ok",
                        "detail_image_urls": ["https://example.test/detail.jpg"],
                        "detail_image_url_count": 1,
                        "detail_image_files": ["detail.jpg"],
                        "detail_image_errors": [],
                    }
                ],
            )
            _write_json(
                prefix + "_ocr_all.json",
                [
                    {
                        "sku_id": "1",
                        "category": "坚果",
                        "name": "测试商品",
                        "ocr_images_processed": 1,
                        "ocr_has_ingredients": True,
                        "ocr_has_nutrition": True,
                        "ocr_errors": [],
                    }
                ],
            )

            summary = run_pipeline(
                output_prefix=prefix,
                skip_crawl=True,
                skip_details=True,
                skip_ocr=True,
            )

            self.assertEqual(summary["records"], 1)
            self.assertEqual(summary["counts"]["坚果"], 1)
            self.assertTrue(os.path.exists(prefix + "_complete_report.md"))
            self.assertTrue(os.path.exists(prefix + "_complete.json"))
            self.assertTrue(os.path.exists(prefix + "_complete.csv"))


if __name__ == "__main__":
    unittest.main()
