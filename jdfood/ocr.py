import json
import os
import subprocess
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageEnhance

from .parsers import compact_text


def _enhance_image(
    image: Image.Image,
    contrast: float = 1.22,
    sharpness: float = 1.45,
) -> Image.Image:
    enhanced = ImageEnhance.Contrast(image).enhance(contrast)
    return ImageEnhance.Sharpness(enhanced).enhance(sharpness)


def _save_prepared_image(
    image: Image.Image,
    target_path: str,
    scale: float,
    max_dimension: int = 3600,
    contrast: float = 1.22,
    sharpness: float = 1.45,
) -> None:
    width = int(round(image.width * scale))
    height = int(round(image.height * scale))
    longest = max(width, height)
    if longest > max_dimension:
        ratio = max_dimension / float(longest)
        width = int(width * ratio)
        height = int(height * ratio)
    resized = image.resize((max(width, 1), max(height, 1)), Image.Resampling.LANCZOS)
    _enhance_image(resized, contrast=contrast, sharpness=sharpness).save(
        target_path,
        "JPEG",
        quality=95,
    )


def run_windows_ocr(
    image_paths: List[str],
    workdir: str,
    language: str = "zh-Hans-CN",
    timeout: int = 300,
) -> List[Dict[str, Any]]:
    if not image_paths:
        return []

    os.makedirs(workdir, exist_ok=True)
    manifest_path = os.path.join(workdir, "manifest.json")
    output_path = os.path.join(workdir, "result.json")
    with open(manifest_path, "w", encoding="utf-8") as output:
        json.dump([os.path.abspath(path) for path in image_paths], output, ensure_ascii=False)

    script_path = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "scripts", "ocr_windows.ps1")
    )
    command = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        script_path,
        "-ManifestPath",
        manifest_path,
        "-OutputPath",
        output_path,
        "-Language",
        language,
    ]
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=timeout,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode != 0:
        raise RuntimeError(
            "Windows OCR failed: {}".format((completed.stderr or completed.stdout).strip())
        )
    with open(output_path, "r", encoding="utf-8-sig") as source:
        result = json.load(source)
    if isinstance(result, dict):
        result = [result]
    return result


def _prepared_whole_image(source_path: str, target_path: str) -> None:
    with Image.open(source_path) as image:
        rgb = image.convert("RGB")
        longest = max(rgb.width, rgb.height)
        scale = 2.0 if longest <= 1600 else 1.5
        _save_prepared_image(rgb, target_path, scale)


def _crop_and_prepare(
    source_path: str,
    target_path: str,
    crop_box: Tuple[float, float, float, float],
    scale: float,
    contrast: float = 1.22,
    sharpness: float = 1.45,
) -> None:
    with Image.open(source_path) as image:
        rgb = image.convert("RGB")
        width, height = rgb.size
        left = int(width * crop_box[0])
        top = int(height * crop_box[1])
        right = int(width * crop_box[2])
        bottom = int(height * crop_box[3])
        cropped = rgb.crop((left, top, right, bottom))
        _save_prepared_image(
            cropped,
            target_path,
            scale,
            contrast=contrast,
            sharpness=sharpness,
        )


def ocr_detail_images(
    detail_files: List[str],
    workdir: str,
    language: str = "zh-Hans-CN",
) -> List[Dict[str, Any]]:
    if not detail_files:
        return []

    prepared_dir = os.path.join(workdir, "prepared")
    variant_dir = os.path.join(workdir, "variants")
    os.makedirs(prepared_dir, exist_ok=True)
    os.makedirs(variant_dir, exist_ok=True)

    prepared_paths: List[str] = []
    prepared_meta: Dict[str, Tuple[str, str]] = {}
    for index, source_path in enumerate(detail_files, 1):
        target_path = os.path.join(prepared_dir, "image_{:02d}.jpg".format(index))
        _prepared_whole_image(source_path, target_path)
        prepared_paths.append(target_path)
        prepared_meta[os.path.abspath(target_path)] = (os.path.abspath(source_path), "whole_2x")

    whole_results = run_windows_ocr(
        prepared_paths,
        os.path.join(workdir, "whole_batch"),
        language=language,
    )
    all_results: List[Dict[str, Any]] = []
    for result in whole_results:
        image_path = os.path.abspath(result.get("image", ""))
        source_path, variant = prepared_meta.get(image_path, (image_path, "whole_2x"))
        result["source_image"] = source_path
        result["variant"] = variant
        all_results.append(result)

    candidate_sources: List[str] = []
    for result in whole_results:
        text = compact_text(str(result.get("text") or ""))
        image_path = os.path.abspath(result.get("image", ""))
        source_path, _ = prepared_meta.get(image_path, (image_path, "whole_2x"))
        if ("配料" in text or "营养" in text) and source_path not in candidate_sources:
            candidate_sources.append(source_path)

    variant_paths: List[str] = []
    variant_meta: Dict[str, Tuple[str, str]] = {}
    for index, source_path in enumerate(candidate_sources, 1):
        right_path = os.path.join(variant_dir, "right_{:02d}.jpg".format(index))
        panel_path = os.path.join(variant_dir, "panel_{:02d}.jpg".format(index))
        label_path = os.path.join(variant_dir, "label_{:02d}.jpg".format(index))
        table_path = os.path.join(variant_dir, "table_{:02d}.jpg".format(index))
        bottom_path = os.path.join(variant_dir, "bottom_{:02d}.jpg".format(index))
        _crop_and_prepare(source_path, right_path, (0.27, 0.02, 1.0, 1.0), 2.8)
        _crop_and_prepare(source_path, panel_path, (0.30, 0.10, 1.0, 0.96), 3.2)
        _crop_and_prepare(
            source_path,
            label_path,
            (0.316, 0.114, 0.937, 0.929),
            3.0,
            contrast=1.35,
            sharpness=2.0,
        )
        _crop_and_prepare(source_path, table_path, (0.32, 0.62, 0.98, 0.96), 4.0)
        _crop_and_prepare(source_path, bottom_path, (0.02, 0.18, 0.99, 0.98), 3.0)
        variant_paths.extend([right_path, panel_path, label_path, table_path, bottom_path])
        variant_meta[os.path.abspath(right_path)] = (os.path.abspath(source_path), "right_crop_2.8x")
        variant_meta[os.path.abspath(panel_path)] = (os.path.abspath(source_path), "panel_crop_3.2x")
        variant_meta[os.path.abspath(label_path)] = (os.path.abspath(source_path), "label_panel_3x")
        variant_meta[os.path.abspath(table_path)] = (os.path.abspath(source_path), "table_crop_4x")
        variant_meta[os.path.abspath(bottom_path)] = (os.path.abspath(source_path), "bottom_crop_3x")

    if variant_paths:
        variant_results = run_windows_ocr(
            variant_paths,
            os.path.join(workdir, "variant_batch"),
            language=language,
        )
        for result in variant_results:
            image_path = os.path.abspath(result.get("image", ""))
            source_path, variant = variant_meta.get(image_path, (image_path, "variant"))
            result["source_image"] = source_path
            result["variant"] = variant
            all_results.append(result)

    return all_results
