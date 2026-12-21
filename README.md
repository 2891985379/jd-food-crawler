# 京东食品数据采集

该项目从京东公开榜单发现商品，采集商品名称、品牌、规格、主图、详情图，并通过 Windows 简体中文 OCR 从详情图中提取配料表、营养成分表和商品条码线索。

## 环境要求

- Windows 10/11
- Python 3.9+
- Google Chrome 或 Microsoft Edge
- Windows 简体中文 OCR 语言包

安装 Python 依赖：

```powershell
python -m pip install -r requirements.txt
```

## 运行

采集默认前 30 个商品：

```powershell
python main.py
```

采集全部发现商品：

```powershell
python main.py --max-products 0
```

仅采集基础字段和图片，不执行 OCR：

```powershell
python main.py --max-products 10 --no-ocr
```

使用已下载的详情图重新执行 OCR 并更新导出：

```powershell
python main.py --reprocess-ocr --output data
```

Refresh existing 69 barcodes from JD mobile item info:

```powershell
python main.py --refresh-barcodes
```

浏览器遇到风控页时，可以显示窗口并重新采集：

```powershell
python main.py --headed --force
```

## 分类包装食品采样

一键完成“分类采集 → 全量详情图 → 增量 OCR → 完整报告”：

```powershell
$env:PYTHONIOENCODING='utf-8'
python -m jdfood.pipeline --limit-per-category 100 --resume
```

也可以按阶段跳过：

```powershell
python -m jdfood.pipeline --skip-crawl --skip-details --skip-ocr
```

常用参数：

- `--output-prefix data/category_foods_100`：输出文件前缀
- `--limit-per-category 100`：每个食品类别采集数量
- `--resume`：复用已有采集、详情图和 OCR 结果
- `--skip-crawl` / `--skip-details` / `--skip-ocr` / `--skip-report`：跳过指定阶段
- `--prepare-workers 8`：OCR 图片预处理进程数
- `--batch-workers 4`：并行 OCR 批次数

以下为各阶段的独立命令，便于单独调试。

按方便面、饼干、坚果、零食四类各采集 100 个公开移动端商品，并统计有效 69 码和进口非 69 EAN 的覆盖率：

```powershell
$env:PYTHONIOENCODING='utf-8'
python -m jdfood.category_crawler --limit-per-category 100 --delay 0.6
```

中断后可保留已抓数据并只补缺口：

```powershell
python -m jdfood.category_crawler --resume --limit-per-category 100 --delay 1.0
```

输出文件：

- `data/category_foods_100.json`：结构化商品记录
- `data/category_foods_100.csv`：可直接用 Excel 打开的 UTF-8 CSV
- `data/category_foods_100_summary.md`：分类条码覆盖率与指标可得率
- `data/category_foods_100_metadata.json`：候选池、请求次数和失败项

### 详情图采样

为分类样本抓取公开详情图地址，并默认下载每个商品的首图和末尾 3 张：

```powershell
python -m jdfood.detail_images --download-limit 4 --delay 0.5
```

中断后续采：

```powershell
python -m jdfood.detail_images --resume --download-limit 4 --delay 0.5
```

基于已有详情图索引补齐所有缺失图片（复用已下载文件）：

```powershell
python -m jdfood.detail_images --complete-all --input data/category_foods_100_detail_images.json --output-prefix data/category_foods_100_detail_images_all --image-dir data/detail_images --delay 0.03
```

- `--download-limit 0`：只获取详情图 URL，不下载图片
- `--download-limit -1`：下载全部详情图
- `--complete-all`：读取已有索引，补齐索引中所有详情图 URL 对应的图片
- 图片目录：`data/detail_images/{sku_id}/`
- 详情图索引：`data/category_foods_100_detail_images.json`
- 抓取摘要：`data/category_foods_100_detail_images_summary.md`

### 详情图 OCR

对已下载详情图进行 3 倍放大和 Windows 中文 OCR，统计配料表、营养成分表及条码线索：

```powershell
python -m jdfood.ocr_detail_batch --batch-size 40 --timeout 600
```

中断后复用已完成的 OCR 批次：

```powershell
python -m jdfood.ocr_detail_batch --resume --batch-size 40 --timeout 600
```

在全量详情图索引上增量 OCR，只识别旧结果中尚未出现的图片：

```powershell
python -m jdfood.ocr_detail_batch --input data/category_foods_100_detail_images_all.json --existing-ocr data/category_foods_100_ocr.json --incremental --output-prefix data/category_foods_100_ocr_all --workdir data/ocr_detail_work_all --batch-size 40 --timeout 600
```

- 结构化结果：`data/category_foods_100_ocr.json`
- CSV：`data/category_foods_100_ocr.csv`
- 覆盖率摘要：`data/category_foods_100_ocr_summary.md`
- `--incremental` 与 `--existing-ocr`：复用旧 OCR 文本，只处理新增详情图，并重新合并结构化结果
- `--prepare-workers`：图片放大预处理进程数，默认 8
- `--batch-workers`：并行 OCR 批次数，默认 4
- 默认完成后清理 `data/ocr_detail_work/`，使用 `--keep-workdir` 可保留预处理图片

### 完整数据报告

合并 400 个商品的基础字段、条码、全量详情图和 OCR 结果：

```powershell
python -m jdfood.complete_report
```

- `data/category_foods_100_complete_report.md`：完整覆盖率与分类摘要
- `data/category_foods_100_complete.json`：合并后的完整记录
- `data/category_foods_100_complete.csv`：合并后的 Excel 表格

## 输出

- `data/jd_chicken_feet.csv`：可直接用 Excel 打开的 UTF-8 CSV
- `data/jd_chicken_feet.json`：完整结构化记录
- `data/summary.md`：数量、覆盖率和失败项摘要
- `data/images/{sku_id}/`：商品主图和详情图
- `data/raw/{sku_id}/item.json`：京东移动端详情页内嵌数据
- `data/raw/{sku_id}/ocr.json`：OCR 文本与坐标
- `data/raw/{sku_id}/record.json`：单商品采集记录，可用于断点续跑

JSON/CSV 中同时保留京东规格参数 `specs`。部分较新 SKU 的公开详情图接口会返回空内容，此时记录仍保留名称、主图和规格参数，并将详情图缺失原因写入 `errors`。

## 字段与限制

- `京东SKU` 是京东商品编号，不等同于包装上的 EAN/GTIN 条码。
- 京东公开详情页通常不直接返回真实商品条码；程序会从详情图中查找带校验的 8/12/13/14 位条码。
- 配料表、营养成分表和条码均为 OCR 尽力识别结果，可能受详情图分辨率、字体和排版影响，请以 `ingredients_source_image` 指向的原图复核。
- 空白字段表示公开页面和已下载图片中未识别到该信息，程序不会猜测或补造。
- 营养成分按每 100g/100mL 的常见顺序解析，同时保留 `nutrition_raw` OCR 原文。

## 合规使用

工具仅访问公开网页和图片，默认对商品请求做延时。请控制采集规模，遵守京东网站规则及适用法律法规，不要高频请求、绕过登录或访问限制，也不要将采集结果用于侵权或误导性用途。
