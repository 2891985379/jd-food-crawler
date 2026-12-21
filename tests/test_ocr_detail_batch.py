import json
import os
import tempfile
import unittest

from jdfood.ocr_detail_batch import (
    _load_existing_ocr_results,
    _merge_ocr_results,
    _plausible_nutrition_field_count,
)


class NutritionPlausibilityTests(unittest.TestCase):
    def test_plausible_nutrition_fields_are_counted(self):
        nutrition = {
            "energy_kj": 2088.0,
            "protein_g": 6.2,
            "fat_g": 23.5,
            "carbohydrate_g": 65.5,
            "sodium_mg": 334.0,
        }
        self.assertEqual(_plausible_nutrition_field_count(nutrition), 5)

    def test_impossible_values_are_not_counted(self):
        nutrition = {
            "energy_kj": 9000.0,
            "protein_g": 2228.0,
            "fat_g": 12.5,
            "carbohydrate_g": 257.0,
            "sodium_mg": 0.0,
        }
        self.assertEqual(_plausible_nutrition_field_count(nutrition), 1)


class IncrementalOcrTests(unittest.TestCase):
    def test_merge_ocr_results_deduplicates_by_source_image(self):
        existing = [
            {"source_image": "data/detail_images/a.jpg", "text": "old"},
        ]
        new = [
            {"source_image": os.path.abspath("data/detail_images/a.jpg"), "text": "new"},
            {"source_image": "data/detail_images/b.jpg", "text": "second"},
        ]
        merged = _merge_ocr_results(existing, new)
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["text"], "old")
        self.assertEqual(merged[1]["text"], "second")

    def test_load_existing_ocr_results_reconstructs_text_results(self):
        payload = [
            {
                "sku_id": "123",
                "ocr_image_texts": [
                    {
                        "file": "data/detail_images/123/detail_01.jpg",
                        "text": "配料表 小麦粉",
                    }
                ],
            }
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "ocr.json")
            with open(path, "w", encoding="utf-8") as output:
                json.dump(payload, output, ensure_ascii=False)
            loaded = _load_existing_ocr_results(path)

        self.assertEqual(len(loaded["123"]), 1)
        self.assertEqual(
            loaded["123"][0]["source_image"],
            "data/detail_images/123/detail_01.jpg",
        )
        self.assertEqual(loaded["123"][0]["text"], "配料表 小麦粉")


if __name__ == "__main__":
    unittest.main()
