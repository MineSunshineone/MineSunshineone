#!/usr/bin/env python3
"""
Catppuccin Neofetch + LiDAR/SLAM Terminal Profile SVG Generator.

Zero external dependencies (Python 3.9+ stdlib only).
Reads `config.yml`, fetches live GitHub telemetry & 52-week commit calendar
via GraphQL/REST API, and generates dual-theme SVGs:
  - assets/terminal-dark.svg  (Catppuccin Mocha)
  - assets/terminal-light.svg (Catppuccin Latte)
"""

from __future__ import annotations

import datetime as dt
import html
import json
import math
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT_DIR / "config.yml"
ASSETS_DIR = ROOT_DIR / "assets"

MONTH_ABBR = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# ---------------------------------------------------------------------------
# Catppuccin Palettes (Mocha & Latte)
# ---------------------------------------------------------------------------
THEMES: dict[str, dict[str, str]] = {
    "dark": {
        "name": "catppuccin-mocha",
        "base": "#1e1e2e",
        "mantle": "#181825",
        "crust": "#11111b",
        "surface0": "#313244",
        "surface1": "#45475a",
        "surface2": "#585b70",
        "overlay0": "#6c7086",
        "overlay1": "#7f849c",
        "subtext0": "#a6adc8",
        "subtext1": "#bac2de",
        "text": "#cdd6f4",
        "rosewater": "#f5e0dc",
        "flamingo": "#f2cdcd",
        "pink": "#f5c2e7",
        "mauve": "#cba6f7",
        "red": "#f38ba8",
        "maroon": "#eba0ac",
        "peach": "#fab387",
        "yellow": "#f9e2af",
        "green": "#a6e3a1",
        "teal": "#94e2d5",
        "sky": "#89dceb",
        "sapphire": "#74c7ec",
        "blue": "#89b4fa",
        "lavender": "#b4befe",
        "radar_glow": "#94e2d5",
        "sweep_opacity": "0.28",
        "grid_opacity": "0.55",
        # 5-level Catppuccin Mocha heatmap scale (NONE -> FOURTH_QUARTILE)
        "heat0": "#292a3c",
        "heat1": "#36564c",
        "heat2": "#518670",
        "heat3": "#78b68c",
        "heat4": "#a6e3a1",
    },
    "light": {
        "name": "catppuccin-latte",
        "base": "#eff1f5",
        "mantle": "#e6e9ef",
        "crust": "#dce0e8",
        "surface0": "#ccd0da",
        "surface1": "#bcc0cc",
        "surface2": "#acb0be",
        "overlay0": "#9ca0b0",
        "overlay1": "#8c8fa1",
        "subtext0": "#6c6f85",
        "subtext1": "#5c5f77",
        "text": "#4c4f69",
        "rosewater": "#dc8a78",
        "flamingo": "#dd7878",
        "pink": "#ea76cb",
        "mauve": "#8839ef",
        "red": "#d20f39",
        "maroon": "#e64553",
        "peach": "#fe640b",
        "yellow": "#df8e1d",
        "green": "#40a02b",
        "teal": "#179299",
        "sky": "#04a5e5",
        "sapphire": "#209fb5",
        "blue": "#1e66f5",
        "lavender": "#7287fd",
        "radar_glow": "#179299",
        "sweep_opacity": "0.22",
        "grid_opacity": "0.65",
        # 5-level Catppuccin Latte heatmap scale
        "heat0": "#dfe3ec",
        "heat1": "#b3dfb3",
        "heat2": "#7bc87f",
        "heat3": "#40a02b",
        "heat4": "#227416",
    },
}

LEVEL_TO_KEY = {
    "NONE": "heat0",
    "FIRST_QUARTILE": "heat1",
    "SECOND_QUARTILE": "heat2",
    "THIRD_QUARTILE": "heat3",
    "FOURTH_QUARTILE": "heat4",
}

# Map common languages to Catppuccin semantic accent keys
LANG_COLOR_KEYS: dict[str, str] = {
    "C++": "blue",
    "C": "sapphire",
    "Java": "peach",
    "Python": "yellow",
    "Go": "sky",
    "Dart": "teal",
    "Rust": "maroon",
    "TypeScript": "lavender",
    "JavaScript": "yellow",
    "Shell": "green",
    "CMake": "mauve",
    "HTML": "flamingo",
    "CSS": "pink",
    "Kotlin": "mauve",
    "CUDA": "green",
}

FALLBACK_COLOR_KEYS = ["blue", "teal", "peach", "mauve", "green", "sky", "pink"]


# ---------------------------------------------------------------------------
# Zero-Dependency Lightweight YAML Loader (2-level section/key-value)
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
    try:
        return int(val_str)
    except ValueError:
        return val_str


# ---------------------------------------------------------------------------
# GitHub Telemetry Fetcher (GraphQL primary + REST fallback)
# ---------------------------------------------------------------------------
def _http_json(
    url: str,
    token: str | None = None,
    payload: dict[str, Any] | None = None,
) -> Any:
    headers = {
        "User-Agent": "MineSunshineone-Profile-Generator",
        "Accept": "application/vnd.github+json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_github_telemetry(
    username: str,
    token: str | None,
    include_private: bool,
    exclude_repos: set[str],
    max_languages: int,
) -> dict[str, Any]:
    if token:
        try:
            return _fetch_via_graphql(
                username, token, include_private, exclude_repos, max_languages
            )
        except Exception as exc:
            print(f"[warn] GraphQL fetch failed ({exc}), falling back to REST API.", file=sys.stderr)

    try:
        return _fetch_via_rest(username, token, exclude_repos, max_languages)
    except Exception as exc:
        print(f"[warn] REST fetch failed ({exc}), using offline fallback stats.", file=sys.stderr)
        return _fallback_stats()


def _fallback_stats() -> dict[str, Any]:
    return {
        "public_repos": 0,
        "total_stars": 0,
        "followers": 0,
        "commits_1y": 0,
        "total_contributions": 0,
        "active_days": 0,
        "peak_day_count": 0,
        "max_streak": 0,
        "weeks": [],
        "top_commit_repos": [],
        "languages": [
            ("C++", 35.0),
            ("Java", 25.0),
            ("Python", 18.0),
            ("Go", 12.0),
            ("Dart", 10.0),
        ],
        "synced_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d"),
    }


def _compute_calendar_metrics(weeks: list[dict[str, Any]]) -> tuple[int, int, int]:
    active_days = 0
    peak_day_count = 0
    max_streak = 0
    cur_streak = 0

    for week in weeks:
        for day in week.get("contributionDays", []):
            cnt = int(day.get("contributionCount", 0))
            if cnt > 0:
                active_days += 1
                cur_streak += 1
                if cur_streak > max_streak:
                    max_streak = cur_streak
                if cnt > peak_day_count:
                    peak_day_count = cnt
            else:
                cur_streak = 0

    return active_days, peak_day_count, max_streak


def _fetch_via_graphql(
    username: str,
    token: str,
    include_private: bool,
    exclude_repos: set[str],
    max_languages: int,
) -> dict[str, Any]:
    privacy_arg = "" if include_private else ", privacy: PUBLIC"
    query = f"""
    query($login: String!) {{
      user(login: $login) {{
        followers {{ totalCount }}
        repositories(first: 100, ownerAffiliations: OWNER, isFork: false{privacy_arg}, orderBy: {{field: UPDATED_AT, direction: DESC}}) {{
          totalCount
          nodes {{
            name
            stargazerCount
            languages(first: 10, orderBy: {{field: SIZE, direction: DESC}}) {{
              edges {{
                size
                node {{ name }}
              }}
            }}
          }}
        }}
        contributionsCollection {{
          totalCommitContributions
          restrictedContributionsCount
          contributionCalendar {{
            totalContributions
            weeks {{
              contributionDays {{
                date
                contributionCount
                contributionLevel
              }}
            }}
          }}
          commitContributionsByRepository(maxRepositories: 8) {{
            repository {{
              name
              isPrivate
            }}
            contributions(first: 1) {{
              totalCount
            }}
          }}
        }}
      }}
    }}
    """
    resp = _http_json(
        "https://api.github.com/graphql",
        token=token,
        payload={"query": query, "variables": {"login": username}},
    )
    if "errors" in resp and not resp.get("data"):
        raise RuntimeError(resp["errors"])

    user = resp["data"]["user"]
    repos = user["repositories"]["nodes"]
    total_repos = user["repositories"]["totalCount"]
    followers = user["followers"]["totalCount"]
    contrib = user["contributionsCollection"]
    commits_1y = int(contrib["totalCommitContributions"])
    if include_private:
        commits_1y += int(contrib.get("restrictedContributionsCount", 0))

    calendar = contrib.get("contributionCalendar", {})
    weeks = calendar.get("weeks", [])
    total_contributions = int(calendar.get("totalContributions", commits_1y))
    active_days, peak_day_count, max_streak = _compute_calendar_metrics(weeks)

    top_commit_repos: list[tuple[str, int]] = []
    for item in contrib.get("commitContributionsByRepository", []):
        repo_info = item.get("repository") or {}
        rname = repo_info.get("name", "")
        is_priv = bool(repo_info.get("isPrivate", False))
        if not rname or rname in exclude_repos:
            continue
        if is_priv and not include_private:
            continue
        cnt = int((item.get("contributions") or {}).get("totalCount", 0))
        if cnt > 0:
            top_commit_repos.append((rname, cnt))
    top_commit_repos.sort(key=lambda kv: kv[1], reverse=True)

    total_stars = 0
    lang_bytes: dict[str, int] = {}
    for repo in repos:
        if repo["name"] in exclude_repos:
            continue
        total_stars += int(repo.get("stargazerCount", 0))
        for edge in repo.get("languages", {}).get("edges", []):
            lname = edge["node"]["name"]
            lang_bytes[lname] = lang_bytes.get(lname, 0) + int(edge["size"])

    languages = _summarize_languages(lang_bytes, max_languages)
    return {
        "public_repos": total_repos,
        "total_stars": total_stars,
        "followers": followers,
        "commits_1y": commits_1y,
        "total_contributions": total_contributions,
        "active_days": active_days,
        "peak_day_count": peak_day_count,
        "max_streak": max_streak,
        "weeks": weeks,
        "top_commit_repos": top_commit_repos,
        "languages": languages,
        "synced_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d"),
    }


def _fetch_via_rest(
    username: str,
    token: str | None,
    exclude_repos: set[str],
    max_languages: int,
) -> dict[str, Any]:
    user = _http_json(f"https://api.github.com/users/{username}", token=token)
    repos = _http_json(
        f"https://api.github.com/users/{username}/repos?per_page=100&type=owner",
        token=token,
    )
    total_stars = 0
    lang_counts: dict[str, int] = {}
    for repo in repos:
        if repo.get("fork") or repo.get("name") in exclude_repos:
            continue
        total_stars += int(repo.get("stargazers_count", 0))
        lang = repo.get("language")
        if lang:
            lang_counts[lang] = lang_counts.get(lang, 0) + max(int(repo.get("size", 1)), 1)

    res = _fallback_stats()
    res.update(
        {
            "public_repos": int(user.get("public_repos", len(repos))),
            "total_stars": total_stars,
            "followers": int(user.get("followers", 0)),
            "languages": _summarize_languages(lang_counts, max_languages),
            "synced_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d"),
        }
    )
    return res


def _summarize_languages(lang_bytes: dict[str, int], max_languages: int) -> list[tuple[str, float]]:
    total = sum(lang_bytes.values())
    if total <= 0:
        return [("C++", 35.0), ("Java", 25.0), ("Python", 18.0), ("Go", 12.0), ("Dart", 10.0)]

    ordered = sorted(lang_bytes.items(), key=lambda kv: kv[1], reverse=True)
    top = ordered[:max_languages]
    rest_bytes = sum(v for _, v in ordered[max_languages:])

    result = [(name, round(val / total * 100.0, 1)) for name, val in top]
    if rest_bytes > 0:
        rest_pct = round(rest_bytes / total * 100.0, 1)
        if rest_pct >= 0.5:
            result.append(("Other", rest_pct))
    return result


# ---------------------------------------------------------------------------
# Procedural SLAM Point Cloud & Corridor Occupancy Contour
# ---------------------------------------------------------------------------
def _generate_lidar_points(cx: float, cy: float, r_max: float) -> list[tuple[float, float, float, str]]:
    points: list[tuple[float, float, float, str]] = []

    def add_segment(
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        steps: int,
        color: str = "teal",
        jitter_seed: int = 1,
    ) -> None:
        for i in range(steps + 1):
            t = i / max(steps, 1)
            noise_x = math.sin((i + jitter_seed) * 12.9898) * 1.15
            noise_y = math.cos((i + jitter_seed) * 78.233) * 1.15
            px = cx + x0 + (x1 - x0) * t + noise_x
            py = cy + y0 + (y1 - y0) * t + noise_y
            dist = math.hypot(px - cx, py - cy)
            if dist <= r_max - 3:
                radius = 1.6 if i % 3 != 0 else 2.1
                points.append((px, py, radius, color))

    add_segment(-74, -52, 22, -52, 16, "teal", 3)
    add_segment(44, -52, 74, -22, 8, "teal", 7)
    add_segment(74, -22, 74, 48, 13, "sky", 11)
    add_segment(74, 48, 12, 68, 12, "teal", 17)
    add_segment(-18, 68, -68, 46, 11, "sky", 23)
    add_segment(-74, 34, -74, -52, 16, "teal", 29)

    add_segment(-36, -16, -12, -32, 6, "sapphire", 37)
    add_segment(26, 8, 46, 20, 6, "sapphire", 41)
    add_segment(26, 8, 36, -6, 4, "sapphire", 43)

    scatter_angles = [0.22, 0.78, 1.35, 2.05, 2.68, 3.45, 4.18, 5.12, 5.75]
    for idx, ang in enumerate(scatter_angles):
        dist = 36 + (idx * 17) % 46
        px = cx + math.cos(ang) * dist
        py = cy + math.sin(ang) * dist
        points.append((px, py, 1.3, "overlay1"))

    return points


def _render_commit_heatmap(t: dict[str, str], stats: dict[str, Any]) -> str:
    """Render the 52/53-week Catppuccin contribution heatmap inside the commit panel."""
    weeks: list[dict[str, Any]] = stats.get("weeks", [])
    if len(weeks) > 53:
        weeks = weeks[-53:]

    # Grid geometry inside commit box (x=24..876, y=410..566)
    grid_x0 = 64.0
    grid_y0 = 456.0
    cell = 10.2
    gap_x = 4.9
    gap_y = 2.3
    pitch_x = cell + gap_x  # 15.1 -> 52 * 15.1 + 10.2 = 795.4 -> right edge 859.4
    pitch_y = cell + gap_y  # 12.5 -> 6 * 12.5 + 10.2 = 85.2 -> bottom 541.2

    parts: list[str] = []

    # Weekday axis labels (Mon / Wed / Fri)
    for row_idx, day_label in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        ly = grid_y0 + row_idx * pitch_y + 8.2
        parts.append(
            f'    <text x="38" y="{ly:.1f}" class="mono" font-size="8.5" fill="{t["overlay0"]}">{day_label}</text>'
        )

    # Month labels + daily cells
    last_month = -1
    last_month_x = -100.0
    for w_idx, week in enumerate(weeks):
        wx = grid_x0 + w_idx * pitch_x
        days = week.get("contributionDays", [])

        # Determine month label from first day of week
        if days:
            d_str = str(days[0].get("date", ""))
            if len(d_str) >= 7:
                try:
                    m_num = int(d_str[5:7])
                    if m_num != last_month and (wx - last_month_x) >= 34.0:
                        parts.append(
                            f'    <text x="{wx:.1f}" y="449" class="mono" font-size="8.5" fill="{t["overlay0"]}">{MONTH_ABBR[m_num]}</text>'
                        )
                        last_month = m_num
                        last_month_x = wx
                except ValueError:
                    pass

        for d_idx, day in enumerate(days):
            if d_idx >= 7:
                break
            wy = grid_y0 + d_idx * pitch_y
            level = str(day.get("contributionLevel", "NONE"))
            fill = t[LEVEL_TO_KEY.get(level, "heat0")]
            parts.append(
                f'    <rect x="{wx:.1f}" y="{wy:.1f}" width="{cell:.1f}" height="{cell:.1f}" rx="2.2" fill="{fill}" />'
            )

    # If no calendar data available (offline fallback), render subtle empty 53x7 skeleton
    if not weeks:
        for w_idx in range(53):
            wx = grid_x0 + w_idx * pitch_x
            for d_idx in range(7):
                wy = grid_y0 + d_idx * pitch_y
                parts.append(
                    f'    <rect x="{wx:.1f}" y="{wy:.1f}" width="{cell:.1f}" height="{cell:.1f}" rx="2.2" fill="{t["heat0"]}" />'
                )

    return "\n".join(parts)


def _format_top_commit_repos(repos: list[tuple[str, int]], max_chars: int = 80) -> str:
    if not repos:
        return "ACTIVE REPOS: synced daily via GitHub Actions"
    prefix = "TOP COMMITS: "
    chunks: list[str] = []
    cur_len = len(prefix)
    for name, cnt in repos[:4]:
        piece = f"{name} ({cnt})"
        sep = " · " if chunks else ""
        if cur_len + len(sep) + len(piece) > max_chars:
            break
        chunks.append(piece)
        cur_len += len(sep) + len(piece)
    return prefix + " · ".join(chunks)


def _format_num(n: int) -> str:
    if n >= 1000:
        return f"{n / 1000:.1f}k"
    return str(n)


def _esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


# ---------------------------------------------------------------------------
# SVG Renderer
# ---------------------------------------------------------------------------
def render_svg(theme_key: str, cfg: dict[str, Any], stats: dict[str, Any]) -> str:
    t = THEMES[theme_key]
    term = cfg.get("terminal", {})
    radar = cfg.get("radar", {})
    prof = cfg.get("profile", {})

    width, height = 900, 620
    cx, cy, r_outer = 154.0, 158.0, 92.0

    win_title = (
        f"{term.get('prompt_host', 'minesunshineone@robotics-host')}: "
        f"{term.get('prompt_path', '~/profile')} — {term.get('shell', 'zsh')}"
    )
    status_badge = term.get("status_badge", "SLAM_NODE: ONLINE")
    command = term.get("command", "neofetch --robotics-profile")

    # LiDAR wedge sector (46 degrees)
    wedge_deg = 46.0
    wedge_rad = math.radians(wedge_deg)
    wx1 = cx + r_outer * math.cos(-math.pi / 2)
    wy1 = cy + r_outer * math.sin(-math.pi / 2)
    wx2 = cx + r_outer * math.cos(-math.pi / 2 - wedge_rad)
    wy2 = cy + r_outer * math.sin(-math.pi / 2 - wedge_rad)
    sweep_path = (
        f"M {cx:.1f} {cy:.1f} L {wx1:.2f} {wy1:.2f} "
        f"A {r_outer:.1f} {r_outer:.1f} 0 0 0 {wx2:.2f} {wy2:.2f} Z"
    )

    pts = _generate_lidar_points(cx, cy, r_outer)
    points_svg = "\n".join(
        f'      <circle cx="{px:.1f}" cy="{py:.1f}" r="{rad:.1f}" fill="{t[col]}" opacity="0.88" />'
        for px, py, rad, col in pts
    )

    landmarks = [
        (cx - 72, cy - 50, "yellow", "0s"),
        (cx + 72, cy - 20, "peach", "1.1s"),
        (cx + 34, cy + 12, "green", "2.2s"),
        (cx - 24, cy - 24, "mauve", "3.3s"),
        (cx + 46, cy - 48, "pink", "4.4s"),
    ]
    landmarks_svg = "\n".join(
        f'      <circle cx="{lx:.1f}" cy="{ly:.1f}" r="3.2" fill="{t[col]}" class="landmark" style="animation-delay:{delay}" />'
        for lx, ly, col, delay in landmarks
    )

    rows = [
        ("Role", prof.get("role", "Robotics Software Architect & Full-Stack"), "blue", "text"),
        ("Focus", prof.get("focus", "SLAM · Robot System Arch · Full-Stack"), "mauve", "text"),
        ("Languages", prof.get("languages", "C++ · Java · Python · Go · Dart"), "teal", "green"),
        ("Stack", prof.get("stack", "Perception · Middleware · Cloud · HMI"), "sapphire", "subtext1"),
        ("Status", prof.get("status", "Architecting autonomous robot systems"), "yellow", "text"),
        ("Location", prof.get("location", "Earth · UTC+8"), "peach", "subtext1"),
        ("Email", prof.get("email", "minesunshineone@gmail.com"), "pink", "sky"),
    ]
    rows_svg_parts: list[str] = []
    row_start_y = 132
    row_step = 22
    for idx, (label, value, kcol, vcol) in enumerate(rows):
        ry = row_start_y + idx * row_step
        rows_svg_parts.append(
            f'  <text x="328" y="{ry}" class="mono bold" font-size="12.5" fill="{t[kcol]}">{_esc(label)}</text>'
            f'<text x="414" y="{ry}" class="mono" font-size="12.5" fill="{t["overlay1"]}">:</text>'
            f'<text x="430" y="{ry}" class="mono" font-size="12.5" fill="{t[vcol]}">{_esc(value)}</text>'
        )
    rows_svg = "\n".join(rows_svg_parts)

    swatch_keys = ["red", "peach", "yellow", "green", "teal", "sky", "blue", "mauve"]
    swatches_svg = "\n".join(
        f'  <rect x="{328 + i * 28}" y="286" width="22" height="12" rx="3" fill="{t[k]}" />'
        for i, k in enumerate(swatch_keys)
    )

    kpis = [
        ("ORIGINAL REPOS", _format_num(int(stats["public_repos"])), "blue"),
        ("TOTAL STARS", _format_num(int(stats["total_stars"])), "yellow"),
        ("COMMITS (1Y)", _format_num(int(stats["commits_1y"])), "green"),
        ("FOLLOWERS", _format_num(int(stats["followers"])), "mauve"),
    ]
    kpi_svg_parts: list[str] = []
    box_x0, box_w, box_gap = 24, 204, 12
    for i, (klabel, kval, kcol) in enumerate(kpis):
        bx = box_x0 + i * (box_w + box_gap)
        kpi_svg_parts.append(
            f'  <rect x="{bx}" y="352" width="{box_w}" height="46" rx="8" fill="{t["base"]}" stroke="{t["surface0"]}" stroke-width="1" />\n'
            f'  <rect x="{bx + 1}" y="362" width="3" height="26" rx="1.5" fill="{t[kcol]}" />\n'
            f'  <text x="{bx + 15}" y="368" class="mono" font-size="9.5" letter-spacing="0.8" fill="{t["overlay1"]}">{klabel}</text>\n'
            f'  <text x="{bx + 15}" y="389" class="mono bold" font-size="17" fill="{t["text"]}">{_esc(kval)}</text>'
        )
    kpi_svg = "\n".join(kpi_svg_parts)

    # Commit Activity Heatmap + Summary
    heatmap_svg = _render_commit_heatmap(t, stats)
    commit_summary = (
        f"{stats.get('total_contributions', stats['commits_1y'])} CONTRIB  ·  "
        f"{stats.get('active_days', 0)} ACTIVE DAYS  ·  "
        f"PEAK {stats.get('peak_day_count', 0)}/D  ·  "
        f"MAX STREAK {stats.get('max_streak', 0)}D"
    )
    top_repos_line = _format_top_commit_repos(stats.get("top_commit_repos", []), max_chars=108)

    # Heatmap legend squares (right-aligned inside commit box footer)
    heat_legend_squares = "\n".join(
        f'    <rect x="{767 + i * 13}" y="549" width="9.5" height="9.5" rx="2" fill="{t[f"heat{i}"]}" />'
        for i in range(5)
    )

    # Language stacked bar + legend
    languages: list[tuple[str, float]] = stats["languages"]
    total_pct = sum(pct for _, pct in languages) or 100.0
    bar_x0, bar_y, bar_w, bar_h = 24.0, 580.0, 852.0, 7.0
    bar_segments: list[str] = []
    legend_items: list[str] = []

    cursor_x = bar_x0
    legend_x = bar_x0
    for idx, (lname, pct) in enumerate(languages):
        col_key = LANG_COLOR_KEYS.get(lname, FALLBACK_COLOR_KEYS[idx % len(FALLBACK_COLOR_KEYS)])
        if lname == "Other":
            col_key = "overlay1"
        seg_w = (pct / total_pct) * bar_w
        if idx == len(languages) - 1:
            seg_w = max(bar_x0 + bar_w - cursor_x, 0.0)
        bar_segments.append(
            f'    <rect x="{cursor_x:.2f}" y="{bar_y:.1f}" width="{seg_w:.2f}" height="{bar_h:.1f}" fill="{t[col_key]}" />'
        )
        cursor_x += seg_w

        item_text = f"{lname} {pct:.1f}%"
        legend_items.append(
            f'  <circle cx="{legend_x + 4:.1f}" cy="601.5" r="3.5" fill="{t[col_key]}" />\n'
            f'  <text x="{legend_x + 13:.1f}" y="605" class="mono" font-size="11" fill="{t["subtext0"]}">{_esc(item_text)}</text>'
        )
        legend_x += 13 + len(item_text) * 6.8 + 18

    bar_svg = "\n".join(bar_segments)
    legend_svg = "\n".join(legend_items)

    handle = _esc(prof.get("handle", "minesunshineone"))
    domain = _esc(prof.get("domain", "github"))
    synced_at = _esc(stats.get("synced_at", dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")))

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="{handle} Robotics &amp; Full-Stack Terminal Profile">
  <defs>
    <clipPath id="card-clip">
      <rect x="1" y="1" width="{width - 2}" height="{height - 2}" rx="14" />
    </clipPath>
    <clipPath id="radar-clip">
      <circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r_outer - 1:.1f}" />
    </clipPath>
    <clipPath id="lang-bar-clip">
      <rect x="{bar_x0:.1f}" y="{bar_y:.1f}" width="{bar_w:.1f}" height="{bar_h:.1f}" rx="3.5" />
    </clipPath>
    <linearGradient id="sweep-grad" x1="100%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="{t['radar_glow']}" stop-opacity="{t['sweep_opacity']}" />
      <stop offset="100%" stop-color="{t['radar_glow']}" stop-opacity="0.0" />
    </linearGradient>
    <radialGradient id="radar-bg" cx="50%" cy="50%" r="55%">
      <stop offset="0%" stop-color="{t['mantle']}" />
      <stop offset="100%" stop-color="{t['crust']}" />
    </radialGradient>
  </defs>

  <style>
    .mono {{
      font-family: 'JetBrains Mono', 'Fira Code', 'Cascadia Code', 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace;
    }}
    .bold {{ font-weight: 700; }}
    .sweep-arm {{
      transform-origin: {cx:.1f}px {cy:.1f}px;
      animation: lidar-sweep 6s linear infinite;
    }}
    .cursor-blink {{
      animation: blink 1.15s steps(2, start) infinite;
    }}
    .status-pulse {{
      animation: pulse-dot 2.4s ease-in-out infinite;
    }}
    .landmark {{
      animation: landmark-ping 3.6s ease-in-out infinite;
    }}
    @keyframes lidar-sweep {{
      from {{ transform: rotate(0deg); }}
      to   {{ transform: rotate(360deg); }}
    }}
    @keyframes blink {{
      0%, 49%  {{ opacity: 1; }}
      50%, 100% {{ opacity: 0; }}
    }}
    @keyframes pulse-dot {{
      0%, 100% {{ opacity: 1; }}
      50%      {{ opacity: 0.35; }}
    }}
    @keyframes landmark-ping {{
      0%, 100% {{ opacity: 0.95; }}
      50%      {{ opacity: 0.3; }}
    }}
    @media (prefers-reduced-motion: reduce) {{
      .sweep-arm, .cursor-blink, .status-pulse, .landmark {{ animation: none; }}
    }}
  </style>

  <!-- Main Window Container -->
  <g clip-path="url(#card-clip)">
    <rect x="0" y="0" width="{width}" height="{height}" fill="{t['base']}" />

    <!-- Top Terminal Title Bar -->
    <rect x="0" y="0" width="{width}" height="38" fill="{t['mantle']}" />
    <line x1="0" y1="38" x2="{width}" y2="38" stroke="{t['surface0']}" stroke-width="1" />

    <!-- Traffic Light Buttons -->
    <circle cx="22" cy="19" r="5.5" fill="{t['red']}" />
    <circle cx="40" cy="19" r="5.5" fill="{t['yellow']}" />
    <circle cx="58" cy="19" r="5.5" fill="{t['green']}" />

    <!-- Window Title -->
    <text x="80" y="23" class="mono" font-size="11.5" fill="{t['subtext0']}">{_esc(win_title)}</text>

    <!-- Live Node Status Pill -->
    <rect x="720" y="9" width="160" height="20" rx="10" fill="{t['surface0']}" />
    <circle cx="734" cy="19" r="3.5" fill="{t['green']}" class="status-pulse" />
    <text x="744" y="22.5" class="mono bold" font-size="10" letter-spacing="0.5" fill="{t['green']}">{_esc(status_badge)}</text>

    <!-- Bottom Telemetry & Commit Activity Background -->
    <rect x="0" y="318" width="{width}" height="{height - 318}" fill="{t['mantle']}" />
    <line x1="0" y1="318" x2="{width}" y2="318" stroke="{t['surface0']}" stroke-width="1" />
  </g>

  <!-- Outer Card Border -->
  <rect x="1" y="1" width="{width - 2}" height="{height - 2}" rx="14" fill="none" stroke="{t['surface1']}" stroke-width="1.5" />

  <!-- Vertical Split Divider -->
  <line x1="306" y1="54" x2="306" y2="304" stroke="{t['surface0']}" stroke-width="1" />

  <!-- =================================================================== -->
  <!-- LEFT PANEL: Dynamic LiDAR / SLAM Scanning Radar & Point Cloud Map   -->
  <!-- =================================================================== -->
  <g id="lidar-panel">
    <circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r_outer:.1f}" fill="url(#radar-bg)" stroke="{t['surface1']}" stroke-width="1.5" />

    <g stroke="{t['surface0']}" stroke-width="1" opacity="{t['grid_opacity']}" fill="none">
      <circle cx="{cx:.1f}" cy="{cy:.1f}" r="31" stroke-dasharray="3 3" />
      <circle cx="{cx:.1f}" cy="{cy:.1f}" r="61" stroke-dasharray="3 3" />
      <line x1="{cx - r_outer:.1f}" y1="{cy:.1f}" x2="{cx + r_outer:.1f}" y2="{cy:.1f}" />
      <line x1="{cx:.1f}" y1="{cy - r_outer:.1f}" x2="{cx:.1f}" y2="{cy + r_outer:.1f}" />
      <line x1="{cx - 65.0:.1f}" y1="{cy - 65.0:.1f}" x2="{cx + 65.0:.1f}" y2="{cy + 65.0:.1f}" stroke-dasharray="2 5" opacity="0.55" />
      <line x1="{cx - 65.0:.1f}" y1="{cy + 65.0:.1f}" x2="{cx + 65.0:.1f}" y2="{cy - 65.0:.1f}" stroke-dasharray="2 5" opacity="0.55" />
    </g>

    <text x="{cx:.1f}" y="{cy - r_outer - 6:.1f}" text-anchor="middle" class="mono" font-size="9" fill="{t['overlay0']}">0°</text>
    <text x="{cx + r_outer + 7:.1f}" y="{cy + 3:.1f}" text-anchor="start" class="mono" font-size="9" fill="{t['overlay0']}">90°</text>
    <text x="{cx:.1f}" y="{cy + r_outer + 13:.1f}" text-anchor="middle" class="mono" font-size="9" fill="{t['overlay0']}">180°</text>
    <text x="{cx - r_outer - 7:.1f}" y="{cy + 3:.1f}" text-anchor="end" class="mono" font-size="9" fill="{t['overlay0']}">270°</text>

    <g clip-path="url(#radar-clip)">
      <path d="M {cx - 50:.1f} {cy + 42:.1f} C {cx - 32:.1f} {cy + 14:.1f}, {cx - 10:.1f} {cy + 8:.1f}, {cx:.1f} {cy:.1f} S {cx + 22:.1f} {cy - 26:.1f}, {cx + 46:.1f} {cy - 48:.1f}"
            fill="none" stroke="{t['mauve']}" stroke-width="1.6" stroke-dasharray="4 3" opacity="0.85" />

      <rect x="{cx - 52.5:.1f}" y="{cy + 39.5:.1f}" width="5" height="5" rx="1" fill="{t['lavender']}" opacity="0.7" />
      <rect x="{cx - 28.5:.1f}" y="{cy + 15.5:.1f}" width="5" height="5" rx="1" fill="{t['lavender']}" opacity="0.85" />

      <polygon points="{cx + 46:.1f},{cy - 53:.1f} {cx + 51:.1f},{cy - 48:.1f} {cx + 46:.1f},{cy - 43:.1f} {cx + 41:.1f},{cy - 48:.1f}"
               fill="none" stroke="{t['peach']}" stroke-width="1.5" />

      <g class="sweep-arm">
        <path d="{sweep_path}" fill="url(#sweep-grad)" />
        <line x1="{cx:.1f}" y1="{cy:.1f}" x2="{wx1:.2f}" y2="{wy1:.2f}" stroke="{t['radar_glow']}" stroke-width="1.6" opacity="0.9" />
      </g>

{points_svg}

{landmarks_svg}

      <g transform="translate({cx:.1f}, {cy:.1f}) rotate(35)">
        <circle cx="0" cy="0" r="8" fill="{t['blue']}" opacity="0.16" />
        <polygon points="0,-7.5 5.5,5.5 0,2.5 -5.5,5.5" fill="{t['blue']}" stroke="{t['base']}" stroke-width="1.2" />
      </g>
    </g>

    <text x="{cx:.1f}" y="286" text-anchor="middle" class="mono" font-size="10" fill="{t['subtext0']}">{_esc(radar.get('scan_rate', 'LIDAR 20Hz'))} · {_esc(radar.get('pose_readout', 'POSE (4.2, -1.8, 0.42)'))}</text>
    <text x="{cx:.1f}" y="302" text-anchor="middle" class="mono" font-size="9.5" fill="{t['teal']}">● {_esc(radar.get('map_status', 'MAP_LOCKED  ·  LOOP_CLOSURE: OK'))}</text>
  </g>

  <!-- =================================================================== -->
  <!-- RIGHT PANEL: Neofetch Identity & Core Specs                         -->
  <!-- =================================================================== -->
  <g id="neofetch-panel">
    <text x="328" y="68" class="mono bold" font-size="13" fill="{t['green']}">❯</text>
    <text x="344" y="68" class="mono" font-size="12.5" fill="{t['subtext0']}">{_esc(command)}<tspan class="cursor-blink" fill="{t['teal']}"> █</tspan></text>

    <text x="328" y="96" class="mono bold" font-size="15.5" fill="{t['mauve']}">{handle}<tspan fill="{t['overlay1']}">@</tspan><tspan fill="{t['blue']}">{domain}</tspan></text>
    <line x1="328" y1="107" x2="874" y2="107" stroke="{t['surface1']}" stroke-width="1" stroke-dasharray="4 3" />

{rows_svg}

{swatches_svg}
    <text x="874" y="296" text-anchor="end" class="mono" font-size="10" fill="{t['overlay0']}">{t['name']}</text>
  </g>

  <!-- =================================================================== -->
  <!-- BOTTOM PANEL: Live Telemetry, 52-Week Commit Heatmap & Languages    -->
  <!-- =================================================================== -->
  <g id="telemetry-panel">
    <text x="24" y="340" class="mono bold" font-size="11.5" fill="{t['green']}">$</text>
    <text x="38" y="340" class="mono" font-size="11.5" fill="{t['subtext0']}">gh telemetry --live</text>
    <text x="876" y="340" text-anchor="end" class="mono" font-size="10" fill="{t['overlay0']}">SYNCED {synced_at} UTC · GITHUB ACTIONS</text>

    <!-- KPI Cards -->
{kpi_svg}

    <!-- Commit Activity Heatmap Container -->
    <rect x="24" y="410" width="852" height="158" rx="8" fill="{t['base']}" stroke="{t['surface0']}" stroke-width="1" />
    <text x="38" y="428" class="mono bold" font-size="10.5" fill="{t['green']}">$</text>
    <text x="50" y="428" class="mono" font-size="10.5" fill="{t['subtext0']}">git log --activity --52w</text>
    <text x="862" y="428" text-anchor="end" class="mono" font-size="9.5" fill="{t['teal']}">{_esc(commit_summary)}</text>
    <line x1="38" y1="436" x2="862" y2="436" stroke="{t['surface0']}" stroke-width="1" opacity="0.65" />

    <!-- 52-Week Catppuccin Contribution Grid -->
{heatmap_svg}

    <!-- Commit Footer: Active Repos + Heatmap Intensity Legend -->
    <text x="38" y="557" class="mono" font-size="9.5" fill="{t['subtext0']}">{_esc(top_repos_line)}</text>
    <text x="761" y="557" text-anchor="end" class="mono" font-size="9" fill="{t['overlay0']}">Less</text>
{heat_legend_squares}
    <text x="836" y="557" class="mono" font-size="9" fill="{t['overlay0']}">More</text>

    <!-- Stacked Language Distribution Bar -->
    <rect x="{bar_x0:.1f}" y="{bar_y:.1f}" width="{bar_w:.1f}" height="{bar_h:.1f}" rx="3.5" fill="{t['surface0']}" />
    <g clip-path="url(#lang-bar-clip)">
{bar_svg}
    </g>

    <!-- Language Legend -->
{legend_svg}
  </g>
</svg>
"""


def main() -> int:
    if not CONFIG_PATH.exists():
        print(f"[error] Missing config file: {CONFIG_PATH}", file=sys.stderr)
        return 1

    cfg = load_simple_yaml(CONFIG_PATH)
    username = cfg.get("github", {}).get("username", "MineSunshineone")
    telemetry_cfg = cfg.get("telemetry", {})
    max_languages = int(telemetry_cfg.get("max_languages", 5))
    exclude_raw = str(telemetry_cfg.get("exclude_repos", ""))
    exclude_repos = {x.strip() for x in exclude_raw.split(",") if x.strip()}

    profile_token = os.environ.get("PROFILE_TOKEN", "").strip()
    github_token = os.environ.get("GITHUB_TOKEN", "").strip()
    token = profile_token or github_token or None
    include_private = bool(profile_token) or bool(telemetry_cfg.get("include_private", False))

    print(f"[info] Fetching telemetry for @{username} (private={include_private}, auth={bool(token)})...")
    stats = fetch_github_telemetry(
        username=username,
        token=token,
        include_private=include_private,
        exclude_repos=exclude_repos,
        max_languages=max_languages,
    )
    print(
        f"[info] Stats: repos={stats['public_repos']}, stars={stats['total_stars']}, "
        f"commits_1y={stats['commits_1y']}, contrib={stats['total_contributions']}, "
        f"active_days={stats['active_days']}, peak={stats['peak_day_count']}, "
        f"max_streak={stats['max_streak']}"
    )
    print(f"[info] Top commit repos: {stats['top_commit_repos'][:4]}")
    print(f"[info] Languages: {stats['languages']}")

    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    for theme_key in ("dark", "light"):
        out_path = ASSETS_DIR / f"terminal-{theme_key}.svg"
        svg_content = render_svg(theme_key, cfg, stats)
        out_path.write_text(svg_content, encoding="utf-8")
        print(f"[ok] Generated {out_path.relative_to(ROOT_DIR)}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
