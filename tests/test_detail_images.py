import unittest

from jdfood.detail_images import _is_completed_detail_record, _select_urls


class DetailImageSelectionTests(unittest.TestCase):
    def test_select_first_and_tail_images(self):
        urls = ["a", "b", "c", "d", "e", "f"]
        self.assertEqual(_select_urls(urls, 4), ["a", "d", "e", "f"])

    def test_zero_and_all_limits(self):
        urls = ["a", "b", "c"]
        self.assertEqual(_select_urls(urls, 0), [])
        self.assertEqual(_select_urls(urls, -1), urls)
        self.assertEqual(_select_urls(urls, 10), urls)


class DetailImageCompletionTests(unittest.TestCase):
    def test_completed_record_requires_all_files_and_no_errors(self):
        record = {
            "detail_image_fetch_status": "ok",
            "detail_image_download_limit": -1,
            "detail_image_url_count": 2,
            "detail_image_files": ["a.jpg", "b.jpg"],
            "detail_image_errors": [],
        }
        self.assertTrue(_is_completed_detail_record(record))
        record["detail_image_files"] = ["a.jpg"]
        self.assertFalse(_is_completed_detail_record(record))


if __name__ == "__main__":
    unittest.main()
