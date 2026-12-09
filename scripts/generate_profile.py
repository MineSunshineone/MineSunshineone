#!/usr/bin/env python3
"""
Minimalist Retro CRT Pixel-Dot GitHub Profile SVG Generator.

Inspired by cool-retro-term / yetone's minimalist CRT neofetch aesthetic:
  - Curved dark CRT bezel + subtle glass vignette + horizontal scanlines
  - Left: GitHub avatar rendered as coarse CRT pixel-dot Bayer-dithered phosphor art
  - Right: Minimal 6-7 line glowing phosphor green neofetch specs + 2-row retro palette
  - Bottom-left: Classic blinking phosphor terminal cursor prompt

Reads `config.yml` and outputs `assets/crt-profile.svg`.
Supports Pillow (used in GitHub Actions) OR a pre-decoded 24-bit BMP via `--avatar-bmp`.
"""

from __future__ import annotations

import argparse
import html
import io
import math
import struct
import sys
import urllib.request
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT_DIR / "config.yml"
OUTPUT_SVG = ROOT_DIR / "assets" / "crt-profile.svg"

# 4x4 Bayer ordered dithering threshold matrix (normalized 0..1)
BAYER_4X4 = [
    [0 / 16.0, 8 / 16.0, 2 / 16.0, 10 / 16.0],
    [12 / 16.0, 4 / 16.0, 14 / 16.0, 6 / 16.0],
    [3 / 16.0, 11 / 16.0, 1 / 16.0, 9 / 16.0],
    [15 / 16.0, 7 / 16.0, 13 / 16.0, 5 / 16.0],
]

# 5-level authentic P31 CRT Phosphor Green palette (dark glass -> glowing highlight)
CRT_PALETTE = [
    "#0a1a0e",  # Level 0: deep shadow / dark phosphor
    "#1d4d25",  # Level 1: low green dot
    "#479e4a",  # Level 2: mid phosphor green
    "#86e37d",  # Level 3: bright phosphor green
    "#dcffd4",  # Level 4: hot phosphor white-green highlight
]


# ---------------------------------------------------------------------------
# Lightweight YAML Loader (2-level section/key-value)
# ---------------------------------------------------------------------------
def load_simple_yaml(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = {}
    current_section: dict[str, Any] | None = None

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        in_quote: str | None = None
        clean_chars: list[str] = []
        for ch in raw_line:
            if ch in ('"', "'") and (in_quote is None or in_quote == ch):
                in_quote = None if in_quote == ch else ch
                clean_chars.append(ch)
            elif ch == "#" and in_quote is None:
                break
            else:
                clean_chars.append(ch)
        line = "".join(clean_chars).rstrip()
        if not line.strip():
            continue

        indent = len(line) - len(line.lstrip(" "))
        if ":" not in line:
            continue
        key, val_raw = line.strip().split(":", 1)
        key = key.strip()
        val_str = val_raw.strip()

        if indent == 0 and val_str == "":
            data[key] = {}
            current_section = data[key]
            continue

        val = _parse_scalar(val_str)
        if indent > 0 and current_section is not None:
            current_section[key] = val
        else:
            data[key] = val
            current_section = None

    return data


def _parse_scalar(val_str: str) -> Any:
    if (val_str.startswith('"') and val_str.endswith('"')) or (
        val_str.startswith("'") and val_str.endswith("'")
    ):
        return val_str[1:-1]
    low = val_str.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    return val_str


# ---------------------------------------------------------------------------
# Image Loading (Pillow primary + Pure-Python 24/32-bit BMP fallback)
# ---------------------------------------------------------------------------
def load_avatar_luma_grid(
    username: str,
    grid_w: int,
    grid_h: int,
    crop_box: tuple[float, float, float, float],
    avatar_bmp: Path | None = None,
) -> list[list[float]]:
    if avatar_bmp and avatar_bmp.exists():
        img_w, img_h, rgb = _read_bmp_rgb(avatar_bmp)
        return _sample_luma_grid(img_w, img_h, rgb, grid_w, grid_h, crop_box)

    try:
        from PIL import Image  # type: ignore

        url = f"https://github.com/{username}.png?size=460"
        req = urllib.request.Request(url, headers={"User-Agent": "MineSunshineone-CRT-Generator"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read()
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        iw, ih = im.size
        c_left, c_top, c_right, c_bottom = crop_box
        cropped = im.crop(
            (int(iw * c_left), int(ih * c_top), int(iw * c_right), int(ih * c_bottom))
        )
        resized = cropped.resize((grid_w, grid_h), Image.Resampling.LANCZOS)
        pixels = resized.load()
        grid: list[list[float]] = []
        for y in range(grid_h):
            row: list[float] = []
            for x in range(grid_w):
                r, g, b = pixels[x, y]
                row.append((0.299 * r + 0.587 * g + 0.114 * b) / 255.0)
            grid.append(row)
        return grid
    except Exception as exc:
        print(f"[warn] Could not load avatar via Pillow ({exc}), using geometric fallback.", file=sys.stderr)
        return _fallback_pixel_art(grid_w, grid_h)


def _read_bmp_rgb(path: Path) -> tuple[int, int, bytes]:
    data = path.read_bytes()
    if data[:2] != b"BM":
        raise ValueError("Not a valid BMP file")
    pixel_offset = struct.unpack_from("<I", data, 10)[0]
    width, height = struct.unpack_from("<ii", data, 18)
    bpp = struct.unpack_from("<H", data, 28)[0]
    top_down = height < 0
    height = abs(height)
    bytes_per_px = bpp // 8
    row_stride = ((width * bytes_per_px + 3) // 4) * 4

    out = bytearray(width * height * 3)
    for y in range(height):
        src_y = y if top_down else (height - 1 - y)
        row_start = pixel_offset + src_y * row_stride
        dst_row = y * width * 3
        for x in range(width):
            p = row_start + x * bytes_per_px
            b, g, r = data[p], data[p + 1], data[p + 2]
            d = dst_row + x * 3
            out[d] = r
            out[d + 1] = g
            out[d + 2] = b
    return width, height, bytes(out)


def _sample_luma_grid(
    img_w: int,
    img_h: int,
    rgb: bytes,
    grid_w: int,
    grid_h: int,
    crop_box: tuple[float, float, float, float],
) -> list[list[float]]:
    c_left, c_top, c_right, c_bottom = crop_box
    x0 = img_w * c_left
    y0 = img_h * c_top
    cw = img_w * (c_right - c_left)
    ch = img_h * (c_bottom - c_top)

    grid: list[list[float]] = []
    for gy in range(grid_h):
        sy0 = max(0, int(y0 + gy * ch / grid_h))
        sy1 = min(img_h, max(sy0 + 1, int(y0 + (gy + 1) * ch / grid_h)))
        row: list[float] = []
        for gx in range(grid_w):
            sx0 = max(0, int(x0 + gx * cw / grid_w))
            sx1 = min(img_w, max(sx0 + 1, int(x0 + (gx + 1) * cw / grid_w)))
            acc = 0.0
            cnt = 0
            for yy in range(sy0, sy1):
                base = yy * img_w * 3
                for xx in range(sx0, sx1):
                    idx = base + xx * 3
                    r, g, b = rgb[idx], rgb[idx + 1], rgb[idx + 2]
                    acc += 0.299 * r + 0.587 * g + 0.114 * b
                    cnt += 1
            row.append((acc / max(cnt, 1)) / 255.0)
        grid.append(row)
    return grid


def _fallback_pixel_art(w: int, h: int) -> list[list[float]]:
    grid: list[list[float]] = []
    for y in range(h):
        row: list[float] = []
        for x in range(w):
            dx = (x - w / 2) / (w / 2)
            dy = (y - h / 2) / (h / 2)
            d = math.hypot(dx, dy)
            val = max(0.0, min(1.0, 0.85 - d * 0.65))
            row.append(val)
        grid.append(row)
    return grid


def normalize_and_dither(grid: list[list[float]]) -> list[list[int]]:
    """
    Percentile contrast stretch + S-curve silhouette boost + Bayer 4x4 ordered dithering
    into 5 crisp CRT phosphor levels (0..4).
    """
    flat = sorted(v for row in grid for v in row)
    n = len(flat)
    lo = flat[int(n * 0.04)]
    hi = flat[int(n * 0.96)]
    span = max(hi - lo, 1e-4)

    levels = len(CRT_PALETTE) - 1
    out: list[list[int]] = []
    for y, row in enumerate(grid):
        drow: list[int] = []
        for x, v in enumerate(row):
            # Contrast stretch
            norm = max(0.0, min(1.0, (v - lo) / span))
            # Mild S-curve to keep dancing silhouette crisp & sunlit wall luminous
            curved = norm * norm * (3.0 - 2.0 * norm)
            # Slight lift toward CRT bright green phosphor aesthetic (like yetone)
            lifted = math.pow(curved, 0.78)
            # Ordered Bayer 4x4 dithering
            threshold = BAYER_4X4[y % 4][x % 4] - 0.5
            scaled = lifted * levels + threshold * 0.85
            lvl = max(0, min(levels, int(round(scaled))))
            drow.append(lvl)
        out.append(drow)
    return out


# ---------------------------------------------------------------------------
# SVG Renderer
# ---------------------------------------------------------------------------
def _esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


def render_crt_svg(cfg: dict[str, Any], dithered: list[list[int]]) -> str:
    crt = cfg.get("crt", {})
    prof = cfg.get("profile", {})

    width, height = 840, 520

    # Inner CRT screen geometry
    scr_x, scr_y, scr_w, scr_h = 18, 18, 804, 484

    # Left Pixel-Dot Matrix area
    # Grid: 64 x 60 pixel-dots, rendered with crisp 1px dot gaps for authentic pixel-dot feel!
    grid_h = len(dithered)
    grid_w = len(dithered[0]) if grid_h else 0
    pix_area_x = 38.0
    pix_area_y = 34.0
    cell_step = 6.8   # 64 * 6.8 = 435.2px wide, 60 * 6.8 = 408px tall!
    dot_size = 5.7    # Leaves crisp 1.1px phosphor pixel-dot spacing!

    # Build crisp pixel-dot rects (skip level 0 since dark CRT glass already shows behind!)
    dot_rects: list[str] = []
    for gy, row in enumerate(dithered):
        py = pix_area_y + gy * cell_step
        for gx, lvl in enumerate(row):
            if lvl == 0:
                continue
            px = pix_area_x + gx * cell_step
            fill = CRT_PALETTE[lvl]
            dot_rects.append(
                f'      <rect x="{px:.1f}" y="{py:.1f}" width="{dot_size:.1f}" height="{dot_size:.1f}" fill="{fill}" />'
            )
    pixels_svg = "\n".join(dot_rects)

    # Right Neofetch Minimalist Spec Block (inspired directly by yetone)
    tx = 502  # Right panel left edge
    name = _esc(prof.get("name", "MineSunshineone"))
    role = _esc(prof.get("role", "Robotics Software Architect"))
    focus1 = _esc(prof.get("focus_line1", "SLAM, Robot System Arch,"))
    focus2 = _esc(prof.get("focus_line2", "Full-Stack"))
    lang1 = _esc(prof.get("languages_line1", "C++, Java, Python,"))
    lang2 = _esc(prof.get("languages_line2", "Go, Dart"))
    email = _esc(prof.get("email", "minesunshineone@gmail.com"))
    prompt = _esc(crt.get("prompt", "minesunshineone@robot$"))

    # Retro 2-row x 8-col CRT color palette bar (matching yetone's glowing phosphor swatches)
    top_swatches = ["#0d2213", "#c87d43", "#4cd964", "#e8e858", "#47d18c", "#c86c6c", "#42d49a", "#b4f5a8"]
    bot_swatches = ["#4ea854", "#e2d85a", "#a2f598", "#f2f27a", "#7be8b0", "#e6b89c", "#b8f7c8", "#e8ffe2"]
    sw_x0, sw_y0, sw_w, sw_h = tx + 2, 272, 26, 18
    swatch_rects: list[str] = []
    for i, col in enumerate(top_swatches):
        swatch_rects.append(
            f'      <rect x="{sw_x0 + i * sw_w}" y="{sw_y0}" width="{sw_w}" height="{sw_h}" fill="{col}" />'
        )
    for i, col in enumerate(bot_swatches):
        swatch_rects.append(
            f'      <rect x="{sw_x0 + i * sw_w}" y="{sw_y0 + sw_h}" width="{sw_w}" height="{sw_h}" fill="{col}" />'
        )
    swatches_svg = "\n".join(swatch_rects)

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="{name} Retro CRT Pixel-Dot Profile">
  <defs>
    <!-- Curved CRT Screen Mask -->
    <clipPath id="crt-screen-clip">
      <rect x="{scr_x}" y="{scr_y}" width="{scr_w}" height="{scr_h}" rx="28" ry="28" />
    </clipPath>

    <!-- Phosphor Bloom Filter -->
    <filter id="phosphor-glow" x="-15%" y="-15%" width="130%" height="130%">
      <feGaussianBlur stdDeviation="2.2" result="blur" />
      <feMerge>
        <feMergeNode in="blur" />
        <feMergeNode in="SourceGraphic" />
      </feMerge>
    </filter>

    <!-- Subtle Soft Bloom for Pixel Matrix -->
    <filter id="pixel-bloom" x="-8%" y="-8%" width="116%" height="116%">
      <feGaussianBlur stdDeviation="1.4" result="blur" />
      <feMerge>
        <feMergeNode in="blur" />
        <feMergeNode in="SourceGraphic" />
      </feMerge>
    </filter>

    <!-- CRT Horizontal Scanlines Pattern -->
    <pattern id="crt-scanlines" width="4" height="4" patternUnits="userSpaceOnUse">
      <rect x="0" y="0" width="4" height="2" fill="#000000" fill-opacity="0.0" />
      <rect x="0" y="2" width="4" height="2" fill="#000000" fill-opacity="0.24" />
    </pattern>

    <!-- CRT Monitor Outer Bezel Gradient -->
    <linearGradient id="bezel-grad" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#1b1f1c" />
      <stop offset="50%" stop-color="#101311" />
      <stop offset="100%" stop-color="#090b0a" />
    </linearGradient>

    <!-- CRT Phosphor Screen Background Gradient -->
    <radialGradient id="crt-bg" cx="44%" cy="48%" r="68%">
      <stop offset="0%" stop-color="#122416" />
      <stop offset="65%" stop-color="#0a170d" />
      <stop offset="100%" stop-color="#050c07" />
    </radialGradient>

    <!-- Curved Glass Edge Vignette & Inner Shadow -->
    <radialGradient id="crt-vignette" cx="50%" cy="50%" r="72%">
      <stop offset="62%" stop-color="#000000" stop-opacity="0.0" />
      <stop offset="88%" stop-color="#000000" stop-opacity="0.22" />
      <stop offset="100%" stop-color="#000000" stop-opacity="0.54" />
    </radialGradient>

    <!-- Subtle Top-Left Glass Reflection Sheen -->
    <linearGradient id="glass-sheen" x1="0%" y1="0%" x2="35%" y2="45%">
      <stop offset="0%" stop-color="#b8ffb8" stop-opacity="0.07" />
      <stop offset="100%" stop-color="#b8ffb8" stop-opacity="0.0" />
    </linearGradient>
  </defs>

  <style>
    .crt-font {{
      font-family: 'JetBrains Mono', 'Fira Code', 'Cascadia Mono', 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace;
      font-size: 14px;
      fill: #98f58d;
      letter-spacing: 0.2px;
    }}
    .crt-key {{
      fill: #7ce873;
      font-weight: 700;
    }}
    .crt-val {{
      fill: #b9ffad;
    }}
    .crt-dim {{
      fill: #69c964;
    }}
    .cursor-blink {{
      animation: crt-blink 1.05s steps(2, start) infinite;
    }}
    .scan-bar {{
      animation: crt-roll 9s linear infinite;
    }}
    @keyframes crt-blink {{
      0%, 49%  {{ opacity: 1; }}
      50%, 100% {{ opacity: 0; }}
    }}
    @keyframes crt-roll {{
      0%   {{ transform: translateY(-60px); }}
      100% {{ transform: translateY(540px); }}
    }}
    @media (prefers-reduced-motion: reduce) {{
      .cursor-blink, .scan-bar {{ animation: none; }}
    }}
  </style>

  <!-- Outer CRT Monitor Housing Bezel -->
  <rect x="0" y="0" width="{width}" height="{height}" rx="20" fill="url(#bezel-grad)" />
  <rect x="1" y="1" width="{width - 2}" height="{height - 2}" rx="19" fill="none" stroke="#2c332e" stroke-width="1.5" />

  <!-- Inner Bezel Lip -->
  <rect x="{scr_x - 3}" y="{scr_y - 3}" width="{scr_w + 6}" height="{scr_h + 6}" rx="31" ry="31" fill="#040705" stroke="#242c26" stroke-width="1.2" />

  <!-- =================================================================== -->
  <!-- CRT PHOSPHOR SCREEN CONTENT                                         -->
  <!-- =================================================================== -->
  <g clip-path="url(#crt-screen-clip)">
    <!-- Deep Phosphor Glass Base -->
    <rect x="{scr_x}" y="{scr_y}" width="{scr_w}" height="{scr_h}" fill="url(#crt-bg)" />

    <!-- Subtle Rolling CRT Refresh Band -->
    <rect x="{scr_x}" y="0" width="{scr_w}" height="44" fill="#90ff88" opacity="0.035" class="scan-bar" />

    <!-- LEFT: Pixel-Dot Dithered Silhouette Artwork -->
    <g id="pixel-art-frame" shape-rendering="crispEdges">
      <rect x="{pix_area_x - 4:.1f}" y="{pix_area_y - 4:.1f}" width="{grid_w * cell_step + 7:.1f}" height="{grid_h * cell_step + 7:.1f}" fill="#08140b" />
      <g filter="url(#pixel-bloom)">
{pixels_svg}
      </g>
    </g>

    <!-- RIGHT: Minimalist CRT Neofetch Info -->
    <g id="neofetch-info" filter="url(#phosphor-glow)" class="crt-font">
      <text x="{tx}" y="68"><tspan class="crt-key">Name:</tspan> <tspan class="crt-val">{name}</tspan></text>
      <text x="{tx}" y="94"><tspan class="crt-key">Role:</tspan> <tspan class="crt-val">{role}</tspan></text>

      <text x="{tx}" y="124"><tspan class="crt-key">Focus:</tspan> <tspan class="crt-val">{focus1}</tspan></text>
      <text x="{tx + 59}" y="146"><tspan class="crt-val">{focus2}</tspan></text>

      <text x="{tx}" y="176"><tspan class="crt-key">Stack:</tspan> <tspan class="crt-val">{lang1}</tspan></text>
      <text x="{tx + 59}" y="198"><tspan class="crt-val">{lang2}</tspan></text>

      <text x="{tx}" y="228"><tspan class="crt-key">Mail:</tspan> <tspan class="crt-val">{email}</tspan></text>

      <!-- Retro 2-Row Phosphor Color Swatch Bar -->
      <g id="crt-palette" shape-rendering="crispEdges">
{swatches_svg}
      </g>
    </g>

    <!-- BOTTOM-LEFT: Retro Shell Prompt & Blinking Block Cursor -->
    <g id="crt-prompt" filter="url(#phosphor-glow)" class="crt-font">
      <text x="40" y="472"><tspan class="crt-val">{prompt}</tspan><tspan class="cursor-blink" fill="#dcffd4"> █</tspan></text>
    </g>

    <!-- CRT Scanline Overlay -->
    <rect x="{scr_x}" y="{scr_y}" width="{scr_w}" height="{scr_h}" fill="url(#crt-scanlines)" />

    <!-- Subtle Glass Sheen & Curved CRT Corner Vignette -->
    <rect x="{scr_x}" y="{scr_y}" width="{scr_w}" height="{scr_h}" fill="url(#glass-sheen)" />
    <rect x="{scr_x}" y="{scr_y}" width="{scr_w}" height="{scr_h}" fill="url(#crt-vignette)" />
  </g>

  <!-- Crisp Inner Tube Rim Highlight -->
  <rect x="{scr_x}" y="{scr_y}" width="{scr_w}" height="{scr_h}" rx="28" ry="28" fill="none" stroke="#1f3825" stroke-width="1.2" opacity="0.7" />
</svg>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate retro CRT pixel-dot profile SVG")
    parser.add_argument("--avatar-bmp", type=Path, default=None, help="Optional local 24-bit BMP avatar")
    args = parser.parse_args()

    if not CONFIG_PATH.exists():
        print(f"[error] Missing config file: {CONFIG_PATH}", file=sys.stderr)
        return 1

    cfg = load_simple_yaml(CONFIG_PATH)
    username = cfg.get("github", {}).get("username", "MineSunshineone")
    crt = cfg.get("crt", {})
    crop_box = (
        float(crt.get("crop_left", 0.33)),
        float(crt.get("crop_top", 0.22)),
        float(crt.get("crop_right", 0.97)),
        float(crt.get("crop_bottom", 0.86)),
    )

    grid_w, grid_h = 64, 60
    luma_grid = load_avatar_luma_grid(
        username=username,
        grid_w=grid_w,
        grid_h=grid_h,
        crop_box=crop_box,
        avatar_bmp=args.avatar_bmp,
    )
    dithered = normalize_and_dither(luma_grid)

    OUTPUT_SVG.parent.mkdir(parents=True, exist_ok=True)
    svg = render_crt_svg(cfg, dithered)
    OUTPUT_SVG.write_text(svg, encoding="utf-8")
    print(f"[ok] Generated {OUTPUT_SVG.relative_to(ROOT_DIR)} ({len(svg):,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
