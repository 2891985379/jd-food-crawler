import unittest

from jdfood.category_crawler import classify_category


class CategoryClassifierTests(unittest.TestCase):
    def test_instant_noodles_are_classified(self):
        self.assertEqual(
            classify_category("康师傅方便面经典红烧牛肉面袋装"),
            "方便面",
        )
        self.assertEqual(
            classify_category("统一老坛酸菜牛肉面121g*5袋"),
            "方便面",
        )

    def test_noodle_sauce_and_snack_pair_are_excluded(self):
        self.assertEqual(
            classify_category("仲景上海葱油拌面酱210g调味酱料"),
            "",
        )
        self.assertEqual(
            classify_category("双汇王中王火腿肠618g泡面搭档"),
            "零食",
        )

    def test_frozen_pastry_is_not_instant_noodles(self):
        self.assertEqual(
            classify_category("食者道门钉牛肉饼75g*10袋速食面点"),
            "",
        )

    def test_non_food_storage_and_pet_snacks_are_excluded(self):
        self.assertEqual(
            classify_category("桌面收纳盒零食杂物整理筐"),
            "",
        )
        self.assertEqual(
            classify_category("HELLOJOY狗狗零食大礼包960g"),
            "",
        )

    def test_biscuit_and_nut_categories(self):
        self.assertEqual(
            classify_category("奥利奥夹心饼干礼盒装"),
            "饼干",
        )
        self.assertEqual(
            classify_category("三只松鼠每日坚果750g"),
            "坚果",
        )
        self.assertEqual(
            classify_category("德芙丝滑牛奶巧克力216g"),
            "零食",
        )


if __name__ == "__main__":
    unittest.main()
