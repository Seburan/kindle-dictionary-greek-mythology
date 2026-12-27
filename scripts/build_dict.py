#!/usr/bin/env python3
"""Generate KDP-compliant OPF/XHTML dictionary sources and compile .mobi via kindling-cli."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import hashlib
import html
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import time
from typing import Any
import unicodedata
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from render_map import (  # noqa: E402
    DEFAULT_COASTLINES_PATH,
    MAP_HEIGHT,
    MAP_WIDTH,
    render_place_map_gif,
)
from validate_data import (  # noqa: E402
    DEFAULT_CATALOG_PATH,
    DEFAULT_LOCALES_DIR,
    MAX_KINDLE_UTF16_UNITS,
    REPO_ROOT,
    expand_ligatures,
    kindle_weight_key,
    load_json,
    utf16_units,
    validate_catalog_data,
    validate_locale_data,
)

DEFAULT_BUILD_DIR = REPO_ROOT / "build"
DEFAULT_DIST_DIR = REPO_ROOT / "dist"
DEFAULT_CACHE_BIN_DIR = REPO_ROOT / ".cache" / "bin"

KINDLING_VERSION = "v0.46.2"
KINDLING_RELEASE_API_URL = (
    f"https://api.github.com/repos/ciscoriordan/kindling/releases/tags/{KINDLING_VERSION}"
)
KINDLING_DOWNLOAD_BASE = (
    f"https://github.com/ciscoriordan/kindling/releases/download/{KINDLING_VERSION}"
)

# Official SHA-256 digests from ciscoriordan/kindling release v0.46.2.
KINDLING_ASSETS: dict[tuple[str, str], tuple[str, str]] = {
    ("linux", "x86_64"): (
        "kindling-cli-linux",
        "b61c883104c1f139313992d72e87e7c61617c31e59f5fe84748451b5cc6b11b0",
    ),
    ("darwin", "arm64"): (
        "kindling-cli-mac-apple-silicon",
        "b256b717bfe0bf168c1e538d50eb0cac4bf4cae70d6c294db2e66304c4960923",
    ),
    ("darwin", "x86_64"): (
        "kindling-cli-mac-intel",
        "4efbb48544d8b7fd0d8980ef1122d5192da64c641bc8e06868dbad4a6e6b910d",
    ),
    ("win32", "x86_64"): (
        "kindling-cli-windows.exe",
        "03b0e16a66053cf57a4a5d6f14847e7e62d695fb1ec9e3f400d23d21b311c0a1",
    ),
}

NETWORK_TIMEOUT_SECONDS = 30
SUBPROCESS_TIMEOUT_SECONDS = 120
DOWNLOAD_MAX_ATTEMPTS = 3
HTTP_USER_AGENT = "KindleGreekMythologyDictionary/1.0 (Python-urllib)"

FRENCH_ELISION_INITIALS = frozenset({"a", "e", "i", "o", "u", "y", "h"})
MAP_SIZE_RE = re.compile(r"^(\d+)x(\d+)$", re.IGNORECASE)
MIN_MAP_WIDTH, MAX_MAP_WIDTH = 160, 1024
MIN_MAP_HEIGHT, MAX_MAP_HEIGHT = 120, 768
MIN_MAP_ASPECT, MAX_MAP_ASPECT = 1.0, 2.0


def parse_map_size(spec: str) -> tuple[int, int]:
    """Parse and validate a 'WxH' map resolution string within Kindle Mobi 7 safe bounds."""
    m = MAP_SIZE_RE.match(spec.strip())
    if not m:
        raise ValueError(f"Invalid --map-size {spec!r}: expected 'WxH' (e.g. '720x480')")
    width, height = int(m.group(1)), int(m.group(2))
    if not (MIN_MAP_WIDTH <= width <= MAX_MAP_WIDTH and MIN_MAP_HEIGHT <= height <= MAX_MAP_HEIGHT):
        raise ValueError(
            f"--map-size {width}x{height} out of safe Kindle bounds "
            f"(width {MIN_MAP_WIDTH}..{MAX_MAP_WIDTH}, height {MIN_MAP_HEIGHT}..{MAX_MAP_HEIGHT})"
        )
    aspect = width / float(height)
    if not (MIN_MAP_ASPECT <= aspect <= MAX_MAP_ASPECT):
        raise ValueError(
            f"--map-size {width}x{height} has unsupported aspect ratio {aspect:.2f} "
            f"(expected {MIN_MAP_ASPECT:.1f}..{MAX_MAP_ASPECT:.1f}, e.g. '720x480')"
        )
    return width, height


@dataclass
class SenseItem:
    slug: str
    category: str
    headword: str
    aliases: list[str]
    epithet: str
    lineage: str
    location: str
    summary: str
    hades_note: str
    coords: tuple[float, float] | None = None
    map_href: str | None = None


@dataclass
class GroupedEntry:
    group_key: str
    headword: str
    senses: list[SenseItem] = field(default_factory=list)
    iforms: list[str] = field(default_factory=list)


def normalize_platform(
    raw_os: str | None = None,
    raw_arch: str | None = None,
) -> tuple[str, str]:
    """Normalize OS and CPU architecture into keys matching KINDLING_ASSETS."""
    sys_os = (raw_os or sys.platform).lower()
    if sys_os.startswith("linux"):
        os_key = "linux"
    elif sys_os == "darwin":
        os_key = "darwin"
    elif sys_os in ("win32", "cygwin", "msys", "windows"):
        os_key = "win32"
    else:
        os_key = sys_os

    machine = (raw_arch or platform.machine()).lower()
    if machine in ("x86_64", "amd64"):
        arch_key = "x86_64"
    elif machine in ("arm64", "aarch64"):
        arch_key = "arm64"
    else:
        arch_key = machine

    return os_key, arch_key


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def download_and_verify_binary(
    url: str,
    expected_sha256: str,
    dest_path: Path,
    *,
    timeout: int = NETWORK_TIMEOUT_SECONDS,
    max_attempts: int = DOWNLOAD_MAX_ATTEMPTS,
) -> Path:
    """Atomically download a binary with retries and delete immediately on SHA-256 mismatch."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_path.is_file() and sha256_file(dest_path) == expected_sha256:
        return dest_path

    last_exc: Exception | None = None
    for attempt in range(max_attempts):
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{dest_path.name}.",
            suffix=".tmp",
            dir=str(dest_path.parent),
        )
        tmp_path = Path(tmp_name)
        try:
            os.close(fd)
            req = urllib.request.Request(url, headers={"User-Agent": HTTP_USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as resp, tmp_path.open("wb") as out:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out.write(chunk)

            actual_sha256 = sha256_file(tmp_path)
            if actual_sha256.lower() != expected_sha256.lower():
                tmp_path.unlink(missing_ok=True)
                raise RuntimeError(
                    f"SHA-256 mismatch for {url}: expected {expected_sha256}, got {actual_sha256}"
                )

            tmp_path.chmod(0o755)
            os.replace(tmp_path, dest_path)
            return dest_path
        except (urllib.error.URLError, TimeoutError) as exc:
            tmp_path.unlink(missing_ok=True)
            last_exc = exc
            if attempt + 1 < max_attempts:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise RuntimeError(f"Failed to download {url} after {max_attempts} attempts: {exc}") from exc
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    raise RuntimeError(f"Failed to download {url}: {last_exc}")


def ensure_kindling_binary(cache_dir: Path = DEFAULT_CACHE_BIN_DIR) -> Path:
    """Resolve KINDLING_BIN override or lazily fetch/verify pinned kindling-cli v0.46.2."""
    env_override = os.environ.get("KINDLING_BIN")
    if env_override:
        bin_path = Path(env_override).expanduser().resolve()
        if not bin_path.is_file() or not os.access(bin_path, os.X_OK):
            raise RuntimeError(
                f"KINDLING_BIN={env_override!r} does not point to an executable file"
            )
        return bin_path

    plat = normalize_platform()
    if plat not in KINDLING_ASSETS:
        raise RuntimeError(
            f"No pre-built kindling-cli {KINDLING_VERSION} binary pinned for platform {plat}. "
            f"Install via 'cargo install kindling-mobi --version 0.46.2' and set KINDLING_BIN."
        )

    asset_name, expected_sha = KINDLING_ASSETS[plat]
    suffix = ".exe" if plat[0] == "win32" else ""
    dest_path = cache_dir / f"kindling-cli-{KINDLING_VERSION}{suffix}"
    url = f"{KINDLING_DOWNLOAD_BASE}/{asset_name}"
    return download_and_verify_binary(url, expected_sha, dest_path)


def verify_upstream_hashes(timeout: int = NETWORK_TIMEOUT_SECONDS) -> None:
    """Verify all 4 pinned KINDLING_ASSETS SHA-256 digests against GitHub Releases API."""
    req = urllib.request.Request(
        KINDLING_RELEASE_API_URL,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": HTTP_USER_AGENT,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        release_json = json.loads(resp.read().decode("utf-8"))

    upstream_by_name: dict[str, dict[str, Any]] = {
        asset["name"]: asset for asset in release_json.get("assets", [])
    }

    mismatches: list[str] = []
    for plat, (asset_name, expected_sha) in sorted(KINDLING_ASSETS.items()):
        asset = upstream_by_name.get(asset_name)
        if asset is None:
            mismatches.append(f"{plat} ({asset_name}): missing from upstream {KINDLING_VERSION} release")
            continue
        expected_url = f"{KINDLING_DOWNLOAD_BASE}/{asset_name}"
        actual_url = asset.get("browser_download_url")
        if actual_url != expected_url:
            mismatches.append(f"{asset_name}: URL mismatch ({actual_url!r} != {expected_url!r})")
        expected_digest = f"sha256:{expected_sha.lower()}"
        actual_digest = (asset.get("digest") or "").lower()
        if actual_digest != expected_digest:
            mismatches.append(
                f"{asset_name}: digest mismatch (pinned {expected_digest!r} != upstream {actual_digest!r})"
            )

    if mismatches:
        raise RuntimeError(
            "Upstream kindling-cli hash verification FAILED:\n  - " + "\n  - ".join(mismatches)
        )


def _starts_with_french_elidable_letter(word: str) -> bool:
    """Return True if word begins with a normalized Latin vowel or 'h' (e.g. Égée, Œdipe, Hermès)."""
    expanded = expand_ligatures(word)
    decomposed = unicodedata.normalize("NFD", expanded)
    for ch in decomposed:
        cat = unicodedata.category(ch)
        if cat == "Mn" or cat[0] in ("P", "S", "C"):
            continue
        return ch.lower() in FRENCH_ELISION_INITIALS
    return False


def generate_language_inflections(term: str, language: str) -> list[str]:
    """Generate de-ligatured variants and language-specific elisions/possessives."""
    base_lang = language.split("-", 1)[0].lower()
    generated: list[str] = []

    de_lig = expand_ligatures(term)
    if de_lig != term:
        generated.append(de_lig)

    roots = [term] + ([de_lig] if de_lig != term else [])
    for root in roots:
        # Elisions and possessives apply to single-word forms only.
        if " " in root.strip():
            continue
        if base_lang == "fr":
            if _starts_with_french_elidable_letter(root):
                for prefix in ("d'", "d’", "l'", "l’", "qu'", "qu’"):
                    generated.append(f"{prefix}{root}")
        elif base_lang == "en":
            generated.append(f"{root}'s")
            generated.append(f"{root}’s")
            if root.endswith(("s", "S")):
                generated.append(f"{root}'")
                generated.append(f"{root}’")

    return generated


def group_and_expand_entries(
    catalog_entries: list[dict[str, Any]],
    locale_data: dict[str, Any],
    *,
    warnings_out: list[str] | None = None,
    include_maps: bool = True,
) -> list[GroupedEntry]:
    """Group homonyms by kindle_weight_key(headword) and build collision-safe <idx:iform> lists."""
    warnings = warnings_out if warnings_out is not None else []
    lang = locale_data["language"]
    loc_entries = locale_data["entries"]

    groups_by_key: dict[str, GroupedEntry] = {}
    ordered_groups: list[GroupedEntry] = []

    for cat_item in catalog_entries:
        slug = cat_item["id"]
        if slug not in loc_entries:
            continue
        loc_item = loc_entries[slug]
        summary = (loc_item.get("summary") or "").strip()
        if not summary:
            # Untranslated entry skipped under --allow-incomplete.
            continue

        headword = loc_item["headword"].strip()
        gkey = kindle_weight_key(headword)
        raw_coords = cat_item.get("coords")
        coords: tuple[float, float] | None = None
        if (
            cat_item["category"] == "place"
            and isinstance(raw_coords, list)
            and len(raw_coords) == 2
        ):
            coords = (float(raw_coords[0]), float(raw_coords[1]))
        map_href = f"maps/{slug}.gif" if (include_maps and coords is not None) else None

        sense = SenseItem(
            slug=slug,
            category=cat_item["category"],
            headword=headword,
            aliases=list(loc_item.get("aliases", [])),
            epithet=(loc_item.get("epithet") or "").strip(),
            lineage=(loc_item.get("lineage") or "").strip(),
            location=(loc_item.get("location") or "").strip(),
            summary=summary,
            hades_note=(loc_item.get("hades_note") or "").strip(),
            coords=coords,
            map_href=map_href,
        )
        if gkey not in groups_by_key:
            grp = GroupedEntry(group_key=gkey, headword=headword, senses=[sense])
            groups_by_key[gkey] = grp
            ordered_groups.append(grp)
        else:
            groups_by_key[gkey].senses.append(sense)

    all_headword_keys = set(groups_by_key.keys())
    # Track weight keys claimed by each group_key so cross-entry collisions are detected.
    claimed_weight_owner: dict[str, str] = {gkey: gkey for gkey in all_headword_keys}

    # Pass 1: Register explicit variants (secondary merged headwords + explicit aliases).
    explicit_by_group: dict[str, list[str]] = {g.group_key: [] for g in ordered_groups}
    seen_exact_by_group: dict[str, set[str]] = {
        g.group_key: {g.headword} for g in ordered_groups
    }

    for grp in ordered_groups:
        seen_exact = seen_exact_by_group[grp.group_key]
        for sense in grp.senses:
            explicit_candidates: list[str] = []
            if sense.headword != grp.headword:
                explicit_candidates.append(sense.headword)
            explicit_candidates.extend(sense.aliases)

            for cand in explicit_candidates:
                wkey = kindle_weight_key(cand)
                if not wkey or utf16_units(cand) > MAX_KINDLE_UTF16_UNITS:
                    raise ValueError(
                        f"[{lang}:{sense.slug}] Invalid explicit variant {cand!r} "
                        f"(units={utf16_units(cand)}, key={wkey!r})"
                    )
                owner = claimed_weight_owner.get(wkey)
                if owner is not None and owner != grp.group_key:
                    raise ValueError(
                        f"[{lang}:{sense.slug}] Explicit variant {cand!r} collides with foreign group {owner!r}"
                    )
                claimed_weight_owner.setdefault(wkey, grp.group_key)
                if cand not in seen_exact:
                    seen_exact.add(cand)
                    explicit_by_group[grp.group_key].append(cand)
                    grp.iforms.append(cand)

    # Pass 2: Generate automatic elisions, de-ligaturings, and possessives.
    for grp in ordered_groups:
        seen_exact = seen_exact_by_group[grp.group_key]
        seed_terms = [grp.headword] + [
            t for t in explicit_by_group[grp.group_key]
        ]
        for seed in seed_terms:
            for auto_form in generate_language_inflections(seed, lang):
                # Intra-entry deduplication is strictly by exact surface string equality.
                if auto_form in seen_exact:
                    continue
                wkey = kindle_weight_key(auto_form)
                if not wkey:
                    warnings.append(
                        f"[{lang}:{grp.headword}] Dropped zero-weight generated inflection {auto_form!r}"
                    )
                    continue
                units = utf16_units(auto_form)
                if units > MAX_KINDLE_UTF16_UNITS:
                    warnings.append(
                        f"[{lang}:{grp.headword}] Dropped overlong generated inflection {auto_form!r} ({units} UTF-16 units)"
                    )
                    continue
                owner = claimed_weight_owner.get(wkey)
                if owner is not None and owner != grp.group_key:
                    warnings.append(
                        f"[{lang}:{grp.headword}] Evicted auto-generated inflection {auto_form!r} "
                        f"(key={wkey!r} collides with distinct entry group {owner!r})"
                    )
                    continue
                claimed_weight_owner.setdefault(wkey, grp.group_key)
                seen_exact.add(auto_form)
                grp.iforms.append(auto_form)

    return ordered_groups


def render_xhtml(
    locale_data: dict[str, Any],
    grouped_entries: list[GroupedEntry],
) -> str:
    """Render KDP-compliant entries.xhtml using bare tags only and strict XML escaping."""
    metadata = locale_data["metadata"]
    title_esc = html.escape(metadata["title"], quote=True)
    ui_labels = metadata["ui_labels"]
    lineage_label = html.escape(ui_labels["lineage"], quote=True)
    location_label = html.escape(ui_labels["location"], quote=True)
    hades_label = html.escape(ui_labels["hades"], quote=True)
    cat_labels = metadata["category_labels"]
    colon_sep = " :" if locale_data["language"].startswith("fr") else ":"

    lines: list[str] = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:idx="www.mobipocket.com" xmlns:mbp="www.mobipocket.com">',
        "<head>",
        '  <meta http-equiv="Content-Type" content="text/html; charset=utf-8"/>',
        f"  <title>{title_esc}</title>",
        "</head>",
        "<body>",
        "<mbp:frameset>",
    ]

    for grp in grouped_entries:
        orth_esc = html.escape(grp.headword, quote=True)
        if grp.iforms:
            iform_tags = "".join(
                f'<idx:iform value="{html.escape(iform, quote=True)}"/>'
                for iform in grp.iforms
            )
            infl_block = f"<idx:infl>{iform_tags}</idx:infl>"
        else:
            infl_block = ""

        lines.append('<idx:entry name="default" scriptable="yes" spell="yes">')

        if len(grp.senses) == 1:
            s = grp.senses[0]
            cat_str = cat_labels.get(s.category, s.category)
            subtitle = f"{cat_str} — {s.epithet}" if s.epithet else cat_str
            subtitle_esc = html.escape(subtitle, quote=True)
            lines.append(
                f'  <p><idx:orth value="{orth_esc}"><b>{orth_esc}</b>{infl_block}</idx:orth>'
                f" <i>({subtitle_esc})</i></p>"
            )
            if s.lineage:
                lines.append(
                    f"  <p><b>{lineage_label}{colon_sep}</b> {html.escape(s.lineage, quote=True)}</p>"
                )
            if s.location:
                lines.append(
                    f"  <p><b>{location_label}{colon_sep}</b> {html.escape(s.location, quote=True)}</p>"
                )
            lines.append(f"  <p>{html.escape(s.summary, quote=True)}</p>")
            if s.hades_note:
                lines.append(
                    f"  <p><b>{hades_label}{colon_sep}</b> {html.escape(s.hades_note, quote=True)}</p>"
                )
            if s.map_href:
                lines.append(
                    f'  <p><img src="{html.escape(s.map_href, quote=True)}" '
                    f'alt="{html.escape(s.headword, quote=True)}"/></p>'
                )
        else:
            # Merged multi-sense entry (e.g. Hippolyte in FR, Ajax/Talos/Argos in FR/EN).
            lines.append(
                f'  <p><idx:orth value="{orth_esc}"><b>{orth_esc}</b>{infl_block}</idx:orth></p>'
            )
            for idx, s in enumerate(grp.senses, start=1):
                cat_str = cat_labels.get(s.category, s.category)
                subtitle = f"{cat_str} — {s.epithet}" if s.epithet else cat_str
                subtitle_esc = html.escape(subtitle, quote=True)
                lines.append(f"  <p><b>{idx}.</b> <i>{subtitle_esc}</i></p>")
                if s.lineage:
                    lines.append(
                        f"  <p><b>{lineage_label}{colon_sep}</b> {html.escape(s.lineage, quote=True)}</p>"
                    )
                if s.location:
                    lines.append(
                        f"  <p><b>{location_label}{colon_sep}</b> {html.escape(s.location, quote=True)}</p>"
                    )
                lines.append(f"  <p>{html.escape(s.summary, quote=True)}</p>")
                if s.hades_note:
                    lines.append(
                        f"  <p><b>{hades_label}{colon_sep}</b> {html.escape(s.hades_note, quote=True)}</p>"
                    )
                if s.map_href:
                    lines.append(
                        f'  <p><img src="{html.escape(s.map_href, quote=True)}" '
                        f'alt="{html.escape(s.headword, quote=True)}"/></p>'
                    )

        lines.append("</idx:entry>")

    lines.extend(
        [
            "</mbp:frameset>",
            "</body>",
            "</html>",
            "",
        ]
    )
    xhtml_str = "\n".join(lines)

    # Strict XML parse check + Kindle popup hygiene check (no class= attributes).
    ET.fromstring(xhtml_str.encode("utf-8"))
    if "class=" in xhtml_str:
        raise AssertionError("Forbidden 'class=' attribute emitted in popup XHTML")

    return xhtml_str


def render_opf(
    locale_data: dict[str, Any],
    *,
    map_hrefs: list[str] | None = None,
) -> str:
    """Render KDP-compliant OPF 2.0 package descriptor for a monolingual Kindle dictionary."""
    lang = html.escape(locale_data["language"], quote=True)
    meta = locale_data["metadata"]
    title = html.escape(meta["title"], quote=True)
    creator = html.escape(meta["creator"], quote=True)
    description = html.escape(meta["description"], quote=True)
    uid = f"urn:kindle-dictionary-greek-mythology:{lang}:v1"

    manifest_items = [
        '    <item id="entries" href="entries.xhtml" media-type="application/xhtml+xml"/>'
    ]
    for idx, href in enumerate(sorted(set(map_hrefs or [])), start=1):
        manifest_items.append(
            f'    <item id="map-{idx:04d}" href="{html.escape(href, quote=True)}" media-type="image/gif"/>'
        )
    manifest_block = "\n".join(manifest_items)

    opf_str = f"""<?xml version="1.0" encoding="utf-8"?>
<package unique-identifier="BookId" version="2.0" xmlns="http://www.idpf.org/2007/opf">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:identifier id="BookId">{uid}</dc:identifier>
    <dc:title>{title}</dc:title>
    <dc:creator>{creator}</dc:creator>
    <dc:description>{description}</dc:description>
    <dc:language>{lang}</dc:language>
    <x-metadata>
      <DictionaryInLanguage>{lang}</DictionaryInLanguage>
      <DictionaryOutLanguage>{lang}</DictionaryOutLanguage>
      <DefaultLookupIndex>default</DefaultLookupIndex>
    </x-metadata>
  </metadata>
  <manifest>
{manifest_block}
  </manifest>
  <spine>
    <itemref idref="entries"/>
  </spine>
  <guide>
    <reference type="index" title="Index" href="entries.xhtml"/>
  </guide>
</package>
"""
    ET.fromstring(opf_str.encode("utf-8"))
    return opf_str


def _run_kindling(
    kindling_bin: Path,
    args: list[str],
    *,
    timeout: int = SUBPROCESS_TIMEOUT_SECONDS,
) -> subprocess.CompletedProcess[str]:
    cmd = [str(kindling_bin)] + args
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Command {' '.join(cmd)} failed with exit code {proc.returncode}:\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc


def parse_kindling_dump_indx(dump_stdout: str) -> tuple[set[int], set[str]]:
    """Extract distinct non-zero entry text_pos offsets and indexed labels from kindling-cli dump.

    Orth leaf entries in kindling-cli dump have the form:
      indx[N].entries[M] = { label = "...", label_bytes = ..., control = ..., tag[1] = [POS], tag[2] = [LEN] }
    where tag[1] is the target text_pos byte offset and tag[2] is the byte span length.
    """
    distinct_offsets: set[int] = set()
    labels: set[str] = set()

    entry_re = re.compile(
        r'^indx\[\d+\]\.entries\[\d+\]\s*=\s*\{\s*label\s*=\s*"((?:\\.|[^"\\])*)"'
        r".*?\btag\[1\]\s*=\s*\[(\d+)\],\s*tag\[2\]\s*=\s*\[(\d+)\]"
    )

    for raw_line in dump_stdout.splitlines():
        line = raw_line.strip()
        m = entry_re.match(line)
        if not m:
            continue
        raw_lbl, pos_str, len_str = m.group(1), m.group(2), m.group(3)
        unescaped = raw_lbl.replace('\\"', '"').replace("\\\\", "\\")
        pos_val = int(pos_str)
        len_val = int(len_str)
        if len_val <= 0:
            raise RuntimeError(f"Zero-length INDX entry span detected in dump: {line}")
        labels.add(unescaped)
        distinct_offsets.add(pos_val)

    return distinct_offsets, labels


def verify_compiled_mobi(
    kindling_bin: Path,
    opf_path: Path,
    mobi_path: Path,
    grouped_entries: list[GroupedEntry],
    *,
    expected_map_count: int = 0,
) -> None:
    """Run kindling-cli validate and dump to assert INDX distinct text_pos count, headwords, and maps."""
    _run_kindling(kindling_bin, ["validate", str(opf_path)])
    dump_proc = _run_kindling(kindling_bin, ["dump", str(mobi_path)])

    distinct_offsets, dumped_labels = parse_kindling_dump_indx(dump_proc.stdout)
    expected_count = len(grouped_entries)
    if len(distinct_offsets) != expected_count:
        raise RuntimeError(
            f"{mobi_path.name}: INDX distinct target text_pos count ({len(distinct_offsets)}) "
            f"!= emitted grouped <idx:entry> count ({expected_count})"
        )

    missing_headwords = [
        grp.headword for grp in grouped_entries if grp.headword not in dumped_labels
    ]
    if missing_headwords:
        raise RuntimeError(
            f"{mobi_path.name}: {len(missing_headwords)} emitted <idx:orth> headwords missing "
            f"from INDX dump: {missing_headwords[:10]}"
        )

    gif_records = re.findall(
        r'\bmagic\s*=\s*(?:"GIF8"|0x47494638)(?!\w)', dump_proc.stdout, re.IGNORECASE
    )
    if len(gif_records) != expected_map_count:
        raise RuntimeError(
            f"{mobi_path.name}: embedded GIF record count ({len(gif_records)}) "
            f"!= expected map count ({expected_map_count})"
        )


def build_language_dictionary(
    lang: str,
    *,
    catalog_path: Path = DEFAULT_CATALOG_PATH,
    locales_dir: Path = DEFAULT_LOCALES_DIR,
    build_dir: Path = DEFAULT_BUILD_DIR,
    dist_dir: Path = DEFAULT_DIST_DIR,
    allow_incomplete: bool = False,
    opf_only: bool = False,
    include_maps: bool = True,
    map_width: int = MAP_WIDTH,
    map_height: int = MAP_HEIGHT,
    coastlines_path: Path = DEFAULT_COASTLINES_PATH,
    kindling_bin: Path | None = None,
) -> tuple[Path, Path | None, list[GroupedEntry], list[str]]:
    """Validate, generate OPF/XHTML (and optional GIF maps), and optionally compile .mobi."""
    catalog_data = load_json(catalog_path)
    cat_errors = validate_catalog_data(catalog_data)
    if cat_errors:
        raise ValueError("Catalog validation failed:\n  - " + "\n  - ".join(cat_errors))

    locale_path = locales_dir / f"{lang}.json"
    if not locale_path.is_file():
        raise FileNotFoundError(f"Locale file not found: {locale_path}")
    locale_data = load_json(locale_path)

    loc_errors = validate_locale_data(
        catalog_data,
        locale_data,
        locale_name=locale_path.name,
        allow_incomplete=allow_incomplete,
    )
    if loc_errors:
        raise ValueError(
            f"Locale validation failed for {locale_path.name}:\n  - " + "\n  - ".join(loc_errors)
        )

    warnings: list[str] = []
    grouped = group_and_expand_entries(
        catalog_data["entries"],
        locale_data,
        warnings_out=warnings,
        include_maps=include_maps,
    )
    if not grouped:
        raise ValueError(
            f"Locale '{lang}' has 0 translated entries (at least 1 non-empty 'summary' is required to build)"
        )

    lang_build_dir = build_dir / lang
    lang_build_dir.mkdir(parents=True, exist_ok=True)
    maps_dir = lang_build_dir / "maps"

    map_specs: list[tuple[str, tuple[float, float]]] = []
    for grp in grouped:
        for sense in grp.senses:
            if sense.map_href and sense.coords is not None:
                map_specs.append((sense.map_href, sense.coords))

    expected_map_filenames = {Path(href).name for href, _ in map_specs}
    if map_specs:
        maps_dir.mkdir(parents=True, exist_ok=True)
        for stale in list(maps_dir.glob("*.gif")) + list(maps_dir.glob("*.png")):
            if stale.name not in expected_map_filenames:
                stale.unlink()
        for href, (lat, lon) in map_specs:
            gif_bytes = render_place_map_gif(
                lat,
                lon,
                lang=lang,
                coastlines_path=coastlines_path,
                width=map_width,
                height=map_height,
            )
            (lang_build_dir / href).write_bytes(gif_bytes)
    elif maps_dir.is_dir():
        for stale in list(maps_dir.glob("*.gif")) + list(maps_dir.glob("*.png")):
            stale.unlink()

    map_hrefs = [href for href, _ in map_specs]
    xhtml_path = lang_build_dir / "entries.xhtml"
    opf_path = lang_build_dir / "dictionary.opf"

    xhtml_path.write_text(render_xhtml(locale_data, grouped), encoding="utf-8")
    opf_path.write_text(render_opf(locale_data, map_hrefs=map_hrefs), encoding="utf-8")

    if opf_only:
        return opf_path, None, grouped, warnings

    resolved_bin = kindling_bin or ensure_kindling_binary()
    dist_dir.mkdir(parents=True, exist_ok=True)
    mobi_path = dist_dir / f"greek-mythology-{lang}.mobi"

    fd, tmp_mobi_name = tempfile.mkstemp(
        prefix=f".{mobi_path.name}.",
        suffix=".tmp",
        dir=str(dist_dir),
    )
    os.close(fd)
    tmp_mobi_path = Path(tmp_mobi_name)
    try:
        build_proc = _run_kindling(
            resolved_bin,
            ["build", str(opf_path), "-o", str(tmp_mobi_path)],
        )
        combined_out = f"{build_proc.stdout}\n{build_proc.stderr}".lower()
        for bad_marker in ("self-check", "rejected", "unlocated", "unresolved hyperlink"):
            if bad_marker in combined_out:
                raise RuntimeError(
                    f"kindling-cli build emitted warning/error diagnostic ({bad_marker!r}) for {lang}:\n"
                    f"{build_proc.stdout}\n{build_proc.stderr}"
                )
        if "p0 checks passed, 0 p1 warnings" not in combined_out:
            raise RuntimeError(
                f"kindling-cli build did not report clean MOBI structural check for {lang}:\n"
                f"{build_proc.stdout}\n{build_proc.stderr}"
            )

        verify_compiled_mobi(
            resolved_bin,
            opf_path,
            tmp_mobi_path,
            grouped,
            expected_map_count=len(map_hrefs),
        )
        tmp_mobi_path.chmod(0o644)
        os.replace(tmp_mobi_path, mobi_path)
    except BaseException:
        tmp_mobi_path.unlink(missing_ok=True)
        raise

    return opf_path, mobi_path, grouped, warnings


def discover_complete_languages(locales_dir: Path = DEFAULT_LOCALES_DIR) -> list[str]:
    langs: list[str] = []
    for path in sorted(locales_dir.glob("*.json")):
        data = load_json(path)
        if isinstance(data, dict) and data.get("complete") is True:
            langs.append(path.stem)
    return langs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build Greek Mythology & Hades I/II Kindle dictionaries (.mobi)."
    )
    parser.add_argument(
        "--lang",
        type=str,
        default="all",
        help="Language code to build (e.g. 'fr', 'en') or 'all' for all complete locales",
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=DEFAULT_CATALOG_PATH,
        help="Path to canonical catalog.json",
    )
    parser.add_argument(
        "--locales-dir",
        type=Path,
        default=DEFAULT_LOCALES_DIR,
        help="Directory containing <lang>.json locale files",
    )
    parser.add_argument(
        "--build-dir",
        type=Path,
        default=DEFAULT_BUILD_DIR,
        help="Intermediate OPF/XHTML output directory",
    )
    parser.add_argument(
        "--dist-dir",
        type=Path,
        default=DEFAULT_DIST_DIR,
        help="Output directory for compiled .mobi dictionaries",
    )
    parser.add_argument(
        "--allow-incomplete",
        action="store_true",
        help="Allow building a draft locale ('complete': false) with >= 1 translated entry",
    )
    parser.add_argument(
        "--opf-only",
        action="store_true",
        help="Generate and validate OPF/XHTML only without invoking kindling-cli",
    )
    parser.add_argument(
        "--no-maps",
        action="store_true",
        help="Omit embedded e-ink GIF locator maps from geographic place entries",
    )
    parser.add_argument(
        "--map-size",
        type=str,
        default=f"{MAP_WIDTH}x{MAP_HEIGHT}",
        help=f"Locator map dimensions as WxH (default: {MAP_WIDTH}x{MAP_HEIGHT})",
    )
    parser.add_argument(
        "--verify-upstream-hashes",
        action="store_true",
        help="Verify all 4 pinned kindling-cli v0.46.2 SHA-256 digests against GitHub Releases API",
    )
    args = parser.parse_args(argv)

    try:
        if args.verify_upstream_hashes:
            verify_upstream_hashes()
            print(
                f"Upstream SHA-256 verification OK ({len(KINDLING_ASSETS)} {KINDLING_VERSION} binaries)."
            )
            return 0

        if args.lang == "all":
            target_langs = discover_complete_languages(args.locales_dir)
            if not target_langs:
                print(f"No complete locales found in {args.locales_dir}", file=sys.stderr)
                return 1
            allow_inc = False
        else:
            target_langs = [args.lang]
            allow_inc = args.allow_incomplete

        map_width, map_height = parse_map_size(args.map_size)
        kbin = None if args.opf_only else ensure_kindling_binary()
        for lang in target_langs:
            opf_path, mobi_path, grouped, warnings = build_language_dictionary(
                lang,
                catalog_path=args.catalog,
                locales_dir=args.locales_dir,
                build_dir=args.build_dir,
                dist_dir=args.dist_dir,
                allow_incomplete=allow_inc,
                opf_only=args.opf_only,
                include_maps=not args.no_maps,
                map_width=map_width,
                map_height=map_height,
                kindling_bin=kbin,
            )
            for warn in warnings:
                print(f"  [note] {warn}", file=sys.stderr)
            total_iforms = sum(len(g.iforms) for g in grouped)
            total_maps = sum(1 for g in grouped for s in g.senses if s.map_href)
            if mobi_path is not None:
                size_kb = mobi_path.stat().st_size / 1024.0
                print(
                    f"Built {mobi_path} ({size_kb:.1f} KB, {len(grouped)} entries, "
                    f"{total_iforms} inflections, {total_maps} maps)."
                )
            else:
                print(
                    f"Generated {opf_path} ({len(grouped)} entries, "
                    f"{total_iforms} inflections, {total_maps} maps)."
                )
        return 0
    except Exception as exc:
        print(f"Build FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
