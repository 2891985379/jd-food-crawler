import re
from typing import Any, Dict, List, Optional

from lxml import html

from .http import create_session, get_text


DEFAULT_RANKING_KEYS = [
    "1320bc75f9bd128c5f35",
    "1320e15ab79b40b87567",
    "1221824544c93a669157e",
    "1320e6679180ea902668",
    "1320f39a335c1ade394e",
    "1320a518e5c060dad98e",
    "1320ddc517d15c94d30b",
    "13204fa65e5eb99bedf5",
    "1320e81424245ec00c30",
]

SKU_RE = re.compile(r"item\.jd\.com/(\d+)\.html")
CHICKEN_FOOT_KEYWORDS = ("鸡爪", "凤爪", "鸡脚", "凤足", "鸡掌")


def _clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def discover_products(
    ranking_keys: Optional[List[str]] = None,
    session=None,
    include_non_matching: bool = False,
) -> List[Dict[str, Any]]:
    session = session or create_session()
    keys = ranking_keys or DEFAULT_RANKING_KEYS
    products: List[Dict[str, Any]] = []
    by_sku: Dict[str, Dict[str, Any]] = {}

    for key in keys:
        url = "https://www.jd.com/phb/key_{}.html".format(key)
        page_text = get_text(
            session,
            url,
            referer="https://www.jd.com/",
            mobile=False,
        )
        document = html.fromstring(page_text)
        title_nodes = document.xpath("//title")
        ranking_title = _clean_text(" ".join(title_nodes[0].itertext())) if title_nodes else key

        for anchor in document.xpath("//a[contains(@href,'item.jd.com/')]"):
            match = SKU_RE.search(anchor.get("href", ""))
            if not match:
                continue
            sku_id = match.group(1)
            name = _clean_text(" ".join(anchor.itertext()))
            if not name:
                parent_text = _clean_text(" ".join(anchor.getparent().itertext()))
                name = parent_text[:200]
            if not include_non_matching and not any(
                keyword in name for keyword in CHICKEN_FOOT_KEYWORDS
            ):
                continue

            if sku_id not in by_sku:
                product = {
                    "sku_id": sku_id,
                    "seed_name": name,
                    "rankings": [ranking_title],
                }
                by_sku[sku_id] = product
                products.append(product)
            else:
                if name and not by_sku[sku_id]["seed_name"]:
                    by_sku[sku_id]["seed_name"] = name
                if ranking_title not in by_sku[sku_id]["rankings"]:
                    by_sku[sku_id]["rankings"].append(ranking_title)

    return products
