import unittest

from jdfood.parsers import (
    compact_text,
    ean_is_valid,
    extract_barcode,
    extract_desc_image_urls,
    extract_ean13_barcodes,
    extract_fields_from_ocr,
    extract_69_barcodes,
    extract_jd_mobile_item_only,
    extract_jd_mobile_product,
    extract_jd_mobile_variants,
    parse_jsonp,
)


def word(text, x, y, width=40, height=20):
    return {"text": text, "x": x, "y": y, "width": width, "height": height}


class ParserTests(unittest.TestCase):
    def test_parse_jsonp(self):
        payload = parse_jsonp('callback({"content":"a}b","ok":true});')
        self.assertEqual(payload["content"], "a}b")

    def test_extract_desc_images_deduplicates(self):
        content = (
            '<style>.a{background-image:url(//img30.360buyimg.com/sku/a.jpg)}</style>'
            '<img src="https://img30.360buyimg.com/sku/b.jpg">'
            '<img data-lazyload="//img10.360buyimg.com/imgzone/jfs/d.jpg">'
            '<div id="zbViewWeChatMiniImages" value="/sku/jfs/c.jpg,/sku/a.jpg"></div>'
        )
        urls = extract_desc_image_urls(content)
        self.assertEqual(len(urls), 4)
        self.assertTrue(urls[2].endswith("/imgzone/jfs/d.jpg"))
        self.assertTrue(urls[3].endswith("/sku/jfs/c.jpg"))

    def test_compact_text_removes_cjk_spaces(self):
        self.assertEqual(compact_text("配 料 表 ： 鸡 爪"), "配料表：鸡爪")

    def test_ean_checksum(self):
        self.assertTrue(ean_is_valid("6901234567892"))
        self.assertFalse(ean_is_valid("6901234567893"))

    def test_barcode_requires_valid_checksum(self):
        result = {"text": "商品条码 6901234567892"}
        self.assertEqual(extract_barcode([result]), "6901234567892")

    def test_extract_69_barcodes_from_jd_upc(self):
        self.assertEqual(
            extract_69_barcodes(
                "6920012100168;6971049546757",
                sku_id="1586349",
            ),
            ["6920012100168", "6971049546757"],
        )
        self.assertEqual(
            extract_69_barcodes(
                "100003602879;0000000000000",
                sku_id="100003602879",
            ),
            [],
        )
        self.assertEqual(
            extract_69_barcodes("2409581011746", sku_id="100115582885"),
            [],
        )
        self.assertEqual(extract_69_barcodes("6901234567893"), [])

    def test_extract_jd_mobile_product(self):
        page_text = (
            '<script>window._itemInfo = ({"product":'
            '{"skuId":"100275411668","skuName":"a}b","upc":"6944978713934"},'
            '"other":{"x":1},});</script>'
        )
        product = extract_jd_mobile_product(page_text, "100275411668")
        self.assertEqual(product["skuName"], "a}b")
        self.assertEqual(product["upc"], "6944978713934")
        self.assertEqual(extract_jd_mobile_product(page_text, "other"), {})

    def test_extract_all_ean_and_keep_69_separate(self):
        raw = "9556121027156;6944978713934;100003602879"
        self.assertEqual(
            extract_ean13_barcodes(raw, sku_id="100003602879"),
            ["9556121027156", "6944978713934"],
        )
        self.assertEqual(
            extract_69_barcodes(raw, sku_id="100003602879"),
            ["6944978713934"],
        )

    def test_extract_jd_mobile_variants(self):
        page_text = (
            '<script>window._itemOnly = ({"item":{'
            '"skuId":"1001","skuName":"每日坚果",'
            '"image":["jfs/a.jpg","jfs/b.jpg"],'
            '"newColorSize":['
            '{"skuId":"1001","color":"原味","imagePath":"jfs/a.jpg"},'
            '{"skuId":"1002","spec":"500g","specName":"净含量"}'
            ']}});</script>'
        )
        payload = extract_jd_mobile_item_only(page_text, "1001")
        self.assertEqual(payload["item"]["skuName"], "每日坚果")
        variants = extract_jd_mobile_variants(page_text, "1001")
        self.assertEqual(
            variants,
            [
                {
                    "sku_id": "1001",
                    "name": "每日坚果",
                    "variant": "原味",
                },
                {
                    "sku_id": "1002",
                    "name": "每日坚果",
                    "variant": "500g / 净含量",
                },
            ],
        )
        self.assertEqual(extract_jd_mobile_variants(page_text, "other"), [])

    def test_generic_ingredient_word_is_not_treated_as_label(self):
        result = {
            "image": "notice.jpg",
            "width": 800,
            "height": 1000,
            "lines": [
                {
                    "text": "实际生产添加的配料均按照产品标签标识执行",
                    "words": [word("实际生产添加的配料均按照产品标签标识执行", 100, 300, 500)],
                }
            ],
        }
        extracted = extract_fields_from_ocr([result])
        self.assertEqual(extracted["ingredients"], "")

    def test_chinese_nrv_header_and_middle_dot_decimals(self):
        result = {
            "image": "nutrition.jpg",
            "width": 1600,
            "height": 1600,
            "lines": [
                {
                    "text": "项目 每100克 营养素参考值%",
                    "words": [
                        word("项目", 200, 100, 90),
                        word("每", 600, 100, 50),
                        word("100", 660, 100, 80),
                        word("克", 750, 100, 50),
                        word("营养素参考值", 950, 100, 280),
                        word("%", 1240, 100, 40),
                    ],
                },
                {"text": "能量 503千焦 6%", "words": [word("能量", 200, 240), word("503千焦", 600, 240, 130), word("6%", 1000, 240)]},
                {"text": "蛋白质 12·1克 20%", "words": [word("蛋白质", 200, 360), word("12·1克", 600, 360, 120), word("20%", 1000, 360)]},
                {"text": "脂肪 6·6克 11%", "words": [word("脂肪", 200, 480), word("6·6克", 600, 480, 100), word("11%", 1000, 480)]},
                {"text": "饱和脂肪 1·2克 6%", "words": [word("饱和脂肪", 200, 600), word("1·2克", 600, 600, 100), word("6%", 1000, 600)]},
                {"text": "碳水化合物 3·1克 1%", "words": [word("碳水化合物", 200, 720), word("3·1克", 600, 720, 100), word("1%", 1000, 720)]},
                {"text": "糖 0·6克", "words": [word("糖", 200, 840), word("0·6克", 600, 840, 100)]},
                {"text": "钠 1370毫克 68%", "words": [word("钠", 200, 960), word("1370毫克", 600, 960, 150), word("68%", 1000, 960)]},
            ],
        }
        extracted = extract_fields_from_ocr([result])
        self.assertEqual(extracted["nutrition"]["energy_kj"], 503.0)
        self.assertEqual(extracted["nutrition"]["protein_g"], 12.1)
        self.assertEqual(extracted["nutrition"]["fat_g"], 6.6)
        self.assertEqual(extracted["nutrition"]["sugar_g"], 0.6)
        self.assertEqual(extracted["nutrition"]["sodium_mg"], 1370.0)

    def test_ingredients_and_nutrition_from_layout(self):
        result = {
            "image": "sample.jpg",
            "width": 790,
            "height": 1055,
            "lines": [
                {
                    "text": "配料表",
                    "words": [
                        word("配", 96, 510),
                        word("料", 149, 510),
                        word("表", 203, 510),
                        word("鸡爪，饮用水，白砂糖。", 294, 510, 240),
                    ],
                },
                {"text": "保质期", "words": [word("保质期", 96, 425), word("6个月", 294, 425)]},
                {
                    "text": "营养成分表",
                    "words": [
                        word("营养成分表", 96, 754, 130),
                        word("营养成分表", 434, 746, 130),
                    ],
                },
                {
                    "text": "项目 每100克 NRV%",
                    "words": [
                        word("项目", 305, 783),
                        word("每100克(g)", 426, 783, 90),
                        word("NRV%", 627, 783),
                    ],
                },
                {"text": "能量 835千焦 10%", "words": [word("能量", 305, 803), word("835千焦(kJ)", 426, 803, 100), word("10%", 635, 803)]},
                {"text": "蛋白质 15.0克 25%", "words": [word("蛋白质", 305, 823), word("15.0克(g)", 426, 823, 100), word("25%", 635, 823)]},
                {"text": "脂肪 12.0克 20%", "words": [word("脂肪", 305, 843), word("12.0克(g)", 426, 843, 100), word("20%", 635, 843)]},
                {"text": "饱和脂肪 2.2克 11%", "words": [word("饱和脂肪", 305, 863), word("2.2克(g)", 426, 863, 100), word("11%", 635, 863)]},
                {"text": "碳水化合物 8.0克 3%", "words": [word("碳水化合物", 305, 883), word("8.0克(g)", 426, 883, 100), word("3%", 635, 883)]},
                {"text": "糖 5.5克 6%", "words": [word("糖", 305, 903), word("5.5克(g)", 426, 903, 100), word("6%", 635, 903)]},
                {"text": "钠 1100毫克 55%", "words": [word("钠", 305, 923), word("1100毫克(mg)", 426, 923, 110), word("55%", 635, 923)]},
            ],
        }
        extracted = extract_fields_from_ocr([result])
        self.assertEqual(extracted["ingredients"], "鸡爪，饮用水，白砂糖。")
        self.assertEqual(extracted["nutrition"]["energy_kj"], 835.0)
        self.assertEqual(extracted["nutrition"]["protein_g"], 15.0)
        self.assertEqual(extracted["nutrition"]["carbohydrate_g"], 8.0)
        self.assertEqual(extracted["nutrition"]["sugar_g"], 5.5)
        self.assertEqual(extracted["nutrition"]["sodium_mg"], 1100.0)


if __name__ == "__main__":
    unittest.main()
