import os
import time
from typing import Optional

import requests
from PIL import Image


DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
)


def create_session() -> requests.Session:
    session = requests.Session()
    session.trust_env = False
    session.headers.update(
        {
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Connection": "keep-alive",
        }
    )
    return session


def get_text(
    session: requests.Session,
    url: str,
    referer: Optional[str] = None,
    mobile: bool = False,
    retries: int = 2,
    timeout: int = 30,
) -> str:
    headers = {"User-Agent": MOBILE_UA if mobile else DESKTOP_UA}
    if referer:
        headers["Referer"] = referer

    last_error = None
    for attempt in range(retries + 1):
        try:
            response = session.get(url, headers=headers, timeout=timeout)
            response.raise_for_status()
            if not response.encoding or response.encoding.lower() == "iso-8859-1":
                response.encoding = response.apparent_encoding or "utf-8"
            return response.text
        except Exception as error:
            last_error = error
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError("request failed: {} ({})".format(url, last_error))


def _extension_for_url(url: str, content_type: str) -> str:
    content_type = (content_type or "").lower()
    if "png" in content_type:
        return ".png"
    if "webp" in content_type:
        return ".webp"
    if "gif" in content_type:
        return ".gif"
    path = url.split("?", 1)[0].lower()
    for extension in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
        if path.endswith(extension):
            return ".jpg" if extension == ".jpeg" else extension
    return ".jpg"


def download_image(
    session: requests.Session,
    url: str,
    target_without_extension: str,
    referer: str,
    timeout: int = 40,
) -> str:
    headers = {
        "User-Agent": MOBILE_UA,
        "Referer": referer,
        "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
    }
    response = session.get(url, headers=headers, timeout=timeout)
    response.raise_for_status()
    content_type = response.headers.get("Content-Type", "")
    if content_type and "image" not in content_type.lower() and "octet-stream" not in content_type.lower():
        raise RuntimeError("response is not an image: {}".format(content_type))

    extension = _extension_for_url(url, content_type)
    target = target_without_extension + extension
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "wb") as output:
        output.write(response.content)

    try:
        with Image.open(target) as image:
            image.verify()
    except Exception:
        try:
            os.remove(target)
        except OSError:
            pass
        raise RuntimeError("downloaded file is not a valid image: {}".format(url))
    return target
