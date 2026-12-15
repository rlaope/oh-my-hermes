"""Calculate contrast for supplied sRGB colors without inspecting a render."""

from __future__ import annotations

import re
from typing import TypedDict


CONTRAST_THRESHOLDS = {"text": 4.5, "large-text": 3.0, "non-text": 3.0}


class ContrastSample(TypedDict):
    against: str
    composite_rgb: list[float]
    ratio: float
    meets_threshold: bool


def _linear(channel: float) -> float:
    value = channel / 255
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def _luminance(rgb: bytes | list[float]) -> float:
    red, green, blue = map(_linear, rgb)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _sample(ink: bytes, against: str, threshold: float) -> ContrastSample:
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", against):
        raise ValueError("--against requires an opaque #RRGGBB background.")
    background = bytes.fromhex(against[1:])
    alpha = ink[3] if len(ink) == 4 else 255
    # Normal source-over in encoded sRGB. Quantizing to a hex swatch here can
    # change the result right at the threshold.
    composite = [
        (alpha * fg + (255 - alpha) * bg) / 255
        for fg, bg in zip(ink[:3], background, strict=True)
    ]
    darker, lighter = sorted((_luminance(composite), _luminance(background)))
    ratio = (lighter + 0.05) / (darker + 0.05)
    return {
        "against": against.upper(),
        "composite_rgb": composite,
        "ratio": ratio,
        "meets_threshold": ratio >= threshold,
    }


def prepare_design_contrast(
    ink: str, against: tuple[str, ...], role: str = "text",
) -> dict[str, object]:
    """Compare supplied pairs with the requested WCAG 2.2 AA numeric threshold."""
    if not re.fullmatch(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", ink):
        raise ValueError("--ink requires #RRGGBB or #RRGGBBAA.")
    if not against:
        raise ValueError("Supply at least one --against background.")
    if role not in CONTRAST_THRESHOLDS:
        raise ValueError("Unknown contrast role.")
    threshold = CONTRAST_THRESHOLDS[role]
    foreground = bytes.fromhex(ink[1:])
    samples = [_sample(foreground, bg, threshold) for bg in against]
    return {
        "schema_version": "design_contrast/v1",
        "status": "prepared_not_observed",
        "ink": ink.upper(),
        "role": role,
        "threshold": threshold,
        "samples": samples,
        "worst": min(samples, key=lambda sample: sample["ratio"]),
        "evidence_boundary": (
            "Calculated only for the supplied colors using normal source-over in encoded sRGB. "
            "No rendered states were inspected. WCAG conformance remains unverified."
        ),
    }
