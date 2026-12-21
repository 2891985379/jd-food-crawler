# 京东鸡爪食品采集摘要

- 商品记录数：30
- 基础详情页采集成功：30
- 存在图片/OCR告警：10
- 识别到商品条码：18
- 提取到配料表：9
- 提取到营养成分：6
- 已下载主图：110
- 已下载详情图：163

## 来源榜单

- 凤爪零食品排行榜 - 京东：10
- 无骨鸡爪排行榜 - 京东：10
- 鲜鸡爪食材排行榜 - 京东：9
- 凤爪鸡爪排行榜 - 京东：6
- 土鸡爪排行榜 - 京东：3
- 小包装凤爪排行榜 - 京东：2
- 风味凤爪排行榜 - 京东：2
- 德和凤爪排行榜 - 京东：1

## 部分字段或图片未采集

- 10131354193568：detail images failed: JSONP payload does not contain an object
- 10127303209425：detail images failed: JSONP payload does not contain an object
- 10189922755378：detail images failed: JSONP payload does not contain an object
- 10189922755377：detail images failed: JSONP payload does not contain an object
- 10103090520067：detail images failed: JSONP payload does not contain an object
- 10189926302747：detail images failed: JSONP payload does not contain an object
- 10184256656761：detail images failed: JSONP payload does not contain an object
- 10162188329021：detail images failed: JSONP payload does not contain an object
- 10214837808105：detail images failed: JSONP payload does not contain an object
- 10189926302746：detail images failed: JSONP payload does not contain an object

## 字段说明

- `京东SKU` 是京东商品编号，不等同于商品包装上的 EAN/GTIN 条码。
- 商品条码优先取自京东移动端页面内嵌的 `upc` 字段，并校验为 69 开头的 EAN-13；配料表和营养成分表仍由详情图 OCR 提取，请以来源图片复核。
- 空白字段表示京东公开页面和已下载图片中未识别到该信息。
