# 数据文件说明

本目录包含京东包装食品 400 样本的采集结果、OCR 结果和统计报告。

## 主要文件

- `category_foods_100.json` / `.csv`：400 个商品的基础字段和条码统计
- `category_foods_100_detail_images_all.json` / `.csv`：全部详情图 URL 和本地文件索引
- `category_foods_100_ocr_all.json` / `.csv`：全部详情图 OCR 文本及配料、营养成分结构化结果
- `category_foods_100_complete.json` / `.csv`：合并后的 400 个商品完整数据
- `category_foods_100_complete_report.md`：覆盖率、分类明细和指标说明
- `category_foods_100_ocr_all_summary.md`：OCR 覆盖率摘要

## 未纳入 Git 的文件

- `detail_images/`：7,625 张详情图片，约 1.88 GB
- `images/`、`raw/`：旧版鸡爪采集的图片和页面缓存
- `_bench*/`、`ocr_detail_work*/`：本地基准测试和 OCR 临时目录

详情图索引中保留了原始 URL，可按需重新下载；大量图片建议使用 Git LFS、对象存储或网盘单独保存。
