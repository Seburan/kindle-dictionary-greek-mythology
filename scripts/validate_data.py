#!/usr/bin/env python3
"""Validate canonical Greek mythology catalog and localized dictionary datasets."""

from __future__ import annotations

import argparse
from pathlib import Path
import json
import re
import sys
import unicodedata
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CATALOG_PATH = REPO_ROOT / "data" / "catalog.json"
DEFAULT_LOCALES_DIR = REPO_ROOT / "data" / "locales"

MIN_CATALOG_ENTRIES = 230
MAX_KINDLE_UTF16_UNITS = 127

# Geographic bounds for real-world Greek mythology places (Sicily to Caucasus, Egypt to Tauris).
MIN_PLACE_LAT = 28.0
MAX_PLACE_LAT = 46.5
MIN_PLACE_LON = 10.0
MAX_PLACE_LON = 46.0

VALID_CATEGORIES = frozenset(
    {
        "primordial",
        "titan",
        "olympian",
        "underworld",
        "deity",
        "hero",
        "mortal",
        "creature",
        "group_place",
        "place",
    }
)

VALID_SOURCES = frozenset(
    {
        "hermes",
        "thesee",
        "ulysse",
        "artemis",
        "hades1",
        "hades2",
    }
)

HADES_SOURCES = frozenset({"hades1", "hades2"})

SLUG_RE = re.compile(r"^[a-z][a-z0-9_]*$")
QID_RE = re.compile(r"^Q[1-9][0-9]*$")
LANG_CODE_RE = re.compile(r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")

# Multi-character and special Latin letter expansions matching Kindle's binary index weights.
_LIGATURE_MAP = str.maketrans(
    {
        "Œ": "oe",
        "œ": "oe",
        "Æ": "ae",
        "æ": "ae",
        "ß": "ss",
        "ẞ": "ss",
        "Ĳ": "ij",
        "ĳ": "ij",
        "Ø": "o",
        "ø": "o",
        "Ð": "d",
        "ð": "d",
        "Þ": "t",
        "þ": "t",
        "Ł": "l",
        "ł": "l",
        "Đ": "d",
        "đ": "d",
        "Ŀ": "l",
        "ŀ": "l",
        "Ħ": "h",
        "ħ": "h",
        "Ŧ": "t",
        "ŧ": "t",
        "Ŋ": "n",
        "ŋ": "n",
        "ı": "i",
        "ſ": "s",
    }
)


def utf16_units(text: str) -> int:
    """Return length of text in 16-bit UTF-16 code units (Kindle INDX cap is 127)."""
    return len(text.encode("utf-16-le")) // 2


def expand_ligatures(text: str) -> str:
    """Expand Latin ligatures (Œ/œ -> Oe/oe, Æ/æ -> Ae/ae) while preserving case."""
    return (
        text.replace("Œ", "Oe")
        .replace("œ", "oe")
        .replace("Æ", "Ae")
        .replace("æ", "ae")
    )


def kindle_weight_key(label: str) -> str:
    """Compute canonical lookup collision key matching Kindle's binary INDX collation.

    Kindle's Latin lookup engine expands ligatures (œ->oe, æ->ae, ß->ss), folds case
    and diacritics (NFD base letters without Mn marks), ignores zero-weight punctuation
    and symbols (apostrophes, hyphens, periods, etc.), and weighs whitespace as space.
    """
    if not label:
        return ""
    expanded = label.translate(_LIGATURE_MAP)
    decomposed = unicodedata.normalize("NFD", expanded)

    out_chars: list[str] = []
    for ch in decomposed:
        cp = ord(ch)
        cat = unicodedata.category(ch)
        # Combining marks stripped after NFD decomposition.
        if cat == "Mn":
            continue
        # Spacing modifier letters (U+02B0..U+02FF, including U+02BC 'ʼ') weigh nothing.
        if 0x02B0 <= cp <= 0x02FF:
            continue
        # Punctuation, symbols, and control/format characters weigh nothing on Kindle.
        if cat[0] in ("P", "S", "C"):
            continue
        if ch.isspace() or cat.startswith("Z"):
            out_chars.append(" ")
        else:
            out_chars.append(ch.lower())

    return " ".join("".join(out_chars).split())


def find_forbidden_text_issue(text: str) -> str | None:
    """Check for control characters or raw HTML/XML angle brackets in JSON text fields."""
    for ch in text:
        cp = ord(ch)
        if cp < 32 or (0x7F <= cp <= 0x9F):
            return f"contains control character U+{cp:04X}"
    if "<" in text or ">" in text:
        return "contains raw '<' or '>' character (HTML markup is forbidden in JSON data)"
    return None


def validate_label_bounds(label: str, context: str, errors: list[str]) -> bool:
    """Validate an indexable headword or alias against Kindle binary and hygiene bounds."""
    if not isinstance(label, str):
        errors.append(f"{context}: expected string, got {type(label).__name__}")
        return False
    if not label or label != label.strip():
        errors.append(f"{context}: label must be non-empty without leading/trailing whitespace ({label!r})")
        return False
    issue = find_forbidden_text_issue(label)
    if issue:
        errors.append(f"{context} ({label!r}): {issue}")
        return False
    units = utf16_units(label)
    if units > MAX_KINDLE_UTF16_UNITS:
        errors.append(
            f"{context} ({label!r}): exceeds Kindle limit of {MAX_KINDLE_UTF16_UNITS} UTF-16 units ({units})"
        )
        return False
    if kindle_weight_key(label) == "":
        errors.append(
            f"{context} ({label!r}): has empty Kindle weight key (zero-weight punctuation only)"
        )
        return False
    return True


def validate_catalog_data(
    catalog_data: Any,
    *,
    min_entries: int = MIN_CATALOG_ENTRIES,
) -> list[str]:
    """Validate structure, uniqueness, QIDs, categories, and sources of catalog.json."""
    errors: list[str] = []
    if not isinstance(catalog_data, dict):
        return ["catalog.json root must be a JSON object"]

    entries = catalog_data.get("entries")
    if not isinstance(entries, list):
        return ["catalog.json 'entries' must be a list"]

    if len(entries) < min_entries:
        errors.append(
            f"catalog.json contains {len(entries)} entries, fewer than required minimum {min_entries}"
        )

    seen_ids: set[str] = set()
    seen_qids: dict[str, str] = {}

    for idx, entry in enumerate(entries):
        ctx = f"catalog.entries[{idx}]"
        if not isinstance(entry, dict):
            errors.append(f"{ctx}: must be an object")
            continue

        slug = entry.get("id")
        if not isinstance(slug, str) or not SLUG_RE.match(slug):
            errors.append(f"{ctx}: invalid 'id' {slug!r} (expected ASCII snake_case slug)")
            continue
        if slug in seen_ids:
            errors.append(f"{ctx}: duplicate catalog id {slug!r}")
        seen_ids.add(slug)

        qid = entry.get("wikidata_id")
        if not isinstance(qid, str) or not QID_RE.match(qid):
            errors.append(f"catalog[{slug}]: invalid 'wikidata_id' {qid!r} (expected Q<digits>)")
        elif qid in seen_qids:
            errors.append(
                f"catalog[{slug}]: duplicate 'wikidata_id' {qid} (already used by {seen_qids[qid]!r})"
            )
        else:
            seen_qids[qid] = slug

        category = entry.get("category")
        if category not in VALID_CATEGORIES:
            errors.append(
                f"catalog[{slug}]: invalid 'category' {category!r} (expected one of {sorted(VALID_CATEGORIES)})"
            )

        coords = entry.get("coords")
        if category == "place":
            if (
                not isinstance(coords, list)
                or len(coords) != 2
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in coords)
            ):
                errors.append(
                    f"catalog[{slug}]: 'place' entry requires numeric 'coords': [lat, lon]"
                )
            else:
                lat, lon = float(coords[0]), float(coords[1])
                if not (MIN_PLACE_LAT <= lat <= MAX_PLACE_LAT and MIN_PLACE_LON <= lon <= MAX_PLACE_LON):
                    errors.append(
                        f"catalog[{slug}]: 'coords' {[lat, lon]} outside Mediterranean mythology bounds "
                        f"(lat {MIN_PLACE_LAT}..{MAX_PLACE_LAT}, lon {MIN_PLACE_LON}..{MAX_PLACE_LON})"
                    )
        elif coords is not None:
            errors.append(
                f"catalog[{slug}]: 'coords' is only allowed when category is 'place'"
            )

        sources = entry.get("sources")
        if not isinstance(sources, list) or not sources:
            errors.append(f"catalog[{slug}]: 'sources' must be a non-empty list")
        else:
            if len(sources) != len(set(sources)):
                errors.append(f"catalog[{slug}]: duplicate values in 'sources' {sources!r}")
            invalid_src = [s for s in sources if s not in VALID_SOURCES]
            if invalid_src:
                errors.append(f"catalog[{slug}]: invalid sources {invalid_src!r}")

    return errors


def validate_locale_data(
    catalog_data: dict[str, Any],
    locale_data: Any,
    *,
    locale_name: str = "<locale>",
    allow_incomplete: bool = False,
) -> list[str]:
    """Validate a locale JSON object against catalog.json and Kindle index rules."""
    errors: list[str] = []
    if not isinstance(locale_data, dict):
        return [f"{locale_name}: root must be a JSON object"]

    lang = locale_data.get("language")
    if not isinstance(lang, str) or not LANG_CODE_RE.match(lang):
        errors.append(f"{locale_name}: invalid 'language' code {lang!r}")

    complete = locale_data.get("complete")
    if not isinstance(complete, bool):
        errors.append(f"{locale_name}: 'complete' must be a boolean")
        complete = True

    if not complete and not allow_incomplete:
        errors.append(
            f"{locale_name}: locale is marked 'complete': false (pass --allow-incomplete to validate drafts)"
        )

    metadata = locale_data.get("metadata")
    if not isinstance(metadata, dict):
        errors.append(f"{locale_name}: missing 'metadata' object")
    else:
        for req_meta in ("title", "creator", "description"):
            val = metadata.get(req_meta)
            if not isinstance(val, str) or not val.strip():
                errors.append(f"{locale_name}: metadata.{req_meta} must be a non-empty string")
            else:
                issue = find_forbidden_text_issue(val)
                if issue:
                    errors.append(f"{locale_name}: metadata.{req_meta} {issue}")

        ui_labels = metadata.get("ui_labels")
        if not isinstance(ui_labels, dict):
            errors.append(f"{locale_name}: metadata.ui_labels must be an object")
        else:
            for ui_key in ("lineage", "location", "hades"):
                uval = ui_labels.get(ui_key)
                if not isinstance(uval, str) or not uval.strip():
                    errors.append(f"{locale_name}: metadata.ui_labels.{ui_key} must be non-empty")
                else:
                    issue = find_forbidden_text_issue(uval)
                    if issue:
                        errors.append(f"{locale_name}: metadata.ui_labels.{ui_key} {issue}")

        cat_labels = metadata.get("category_labels")
        if not isinstance(cat_labels, dict):
            errors.append(f"{locale_name}: metadata.category_labels must be an object")
        else:
            missing_cats = sorted(VALID_CATEGORIES - set(cat_labels.keys()))
            if missing_cats:
                errors.append(f"{locale_name}: metadata.category_labels missing {missing_cats}")
            for ckey, cval in cat_labels.items():
                if not isinstance(cval, str) or not cval.strip():
                    errors.append(f"{locale_name}: metadata.category_labels.{ckey} must be non-empty")
                else:
                    issue = find_forbidden_text_issue(cval)
                    if issue:
                        errors.append(f"{locale_name}: metadata.category_labels.{ckey} {issue}")

    entries = locale_data.get("entries")
    if not isinstance(entries, dict):
        errors.append(f"{locale_name}: 'entries' must be an object mapping catalog IDs to entry dicts")
        return errors

    catalog_by_id: dict[str, dict[str, Any]] = {
        item["id"]: item
        for item in catalog_data.get("entries", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    catalog_ids = set(catalog_by_id.keys())
    locale_ids = set(entries.keys())

    unknown_ids = sorted(locale_ids - catalog_ids)
    if unknown_ids:
        errors.append(f"{locale_name}: unknown entry IDs not in catalog.json: {unknown_ids[:10]}")

    missing_ids = sorted(catalog_ids - locale_ids)
    if missing_ids and (complete or not allow_incomplete):
        errors.append(
            f"{locale_name}: missing {len(missing_ids)} catalog IDs (e.g. {missing_ids[:10]})"
        )

    # First pass: per-entry field checks & group homonyms by kindle_weight_key(headword).
    headword_groups: dict[str, list[str]] = {}
    valid_aliases_by_id: dict[str, list[str]] = {}

    for slug in sorted(locale_ids & catalog_ids):
        cat_item = catalog_by_id[slug]
        loc_item = entries[slug]
        ctx = f"{locale_name}[{slug}]"

        if not isinstance(loc_item, dict):
            errors.append(f"{ctx}: entry must be an object")
            continue

        headword = loc_item.get("headword")
        if validate_label_bounds(headword, f"{ctx}.headword", errors):
            hw_key = kindle_weight_key(headword)
            headword_groups.setdefault(hw_key, []).append(slug)

        raw_aliases = loc_item.get("aliases", [])
        if not isinstance(raw_aliases, list):
            errors.append(f"{ctx}.aliases: must be a list of strings")
        else:
            seen_exact_aliases: set[str] = set()
            clean_aliases: list[str] = []
            for a_idx, alias in enumerate(raw_aliases):
                if not validate_label_bounds(alias, f"{ctx}.aliases[{a_idx}]", errors):
                    continue
                if isinstance(headword, str) and alias == headword:
                    errors.append(f"{ctx}.aliases[{a_idx}]: alias {alias!r} duplicates own headword")
                    continue
                if alias in seen_exact_aliases:
                    errors.append(f"{ctx}.aliases[{a_idx}]: duplicate alias {alias!r} on same entry")
                    continue
                seen_exact_aliases.add(alias)
                clean_aliases.append(alias)
            valid_aliases_by_id[slug] = clean_aliases

        for opt_str_field in ("epithet", "lineage", "location", "summary"):
            fval = loc_item.get(opt_str_field, "")
            if fval is None:
                fval = ""
            if not isinstance(fval, str):
                errors.append(f"{ctx}.{opt_str_field}: must be a string")
            else:
                issue = find_forbidden_text_issue(fval)
                if issue:
                    errors.append(f"{ctx}.{opt_str_field}: {issue}")

        hades_note = loc_item.get("hades_note")
        if hades_note is not None and not isinstance(hades_note, str):
            errors.append(f"{ctx}.hades_note: must be a string or null")
            hades_note_str = ""
        else:
            hades_note_str = (hades_note or "")
            if hades_note_str:
                issue = find_forbidden_text_issue(hades_note_str)
                if issue:
                    errors.append(f"{ctx}.hades_note: {issue}")

        summary_str = loc_item.get("summary") if isinstance(loc_item.get("summary"), str) else ""
        epithet_str = loc_item.get("epithet") if isinstance(loc_item.get("epithet"), str) else ""
        location_str = loc_item.get("location") if isinstance(loc_item.get("location"), str) else ""
        is_translated = bool(summary_str.strip())
        has_hades = bool(set(cat_item.get("sources", [])) & HADES_SOURCES)
        is_place = cat_item.get("category") == "place"

        if complete and not is_translated:
            errors.append(f"{ctx}.summary: must be non-empty when locale 'complete' is true")

        if not is_place and location_str.strip():
            errors.append(
                f"{ctx}.location: must be empty for non-'place' entries (category={cat_item.get('category')!r})"
            )

        if is_translated:
            if complete and not epithet_str.strip():
                errors.append(f"{ctx}.epithet: must be non-empty when locale 'complete' is true")
            if complete and is_place and not location_str.strip():
                errors.append(
                    f"{ctx}.location: must be non-empty for 'place' entries when locale 'complete' is true"
                )
            if has_hades and not hades_note_str.strip():
                errors.append(
                    f"{ctx}.hades_note: required because catalog sources include Hades ({cat_item.get('sources')})"
                )
            elif not has_hades and hades_note_str.strip():
                errors.append(
                    f"{ctx}.hades_note: must be empty/null when neither 'hades1' nor 'hades2' is in sources"
                )
        else:
            # Untranslated skeleton entry (only valid under complete=false + --allow-incomplete).
            if hades_note_str.strip():
                errors.append(
                    f"{ctx}.hades_note: cannot populate hades_note while summary is still empty"
                )
            if is_place and location_str.strip():
                errors.append(
                    f"{ctx}.location: cannot populate location while summary is still empty"
                )

    # Second pass: cross-entry collision checks across DISTINCT non-merged headword groups.
    slug_to_group: dict[str, str] = {}
    for gkey, slugs in headword_groups.items():
        for slug in slugs:
            slug_to_group[slug] = gkey

    # Map explicit alias weight key -> (owner_group_key, owner_slug, raw_alias)
    claimed_alias_keys: dict[str, tuple[str, str, str]] = {}

    for slug in sorted(valid_aliases_by_id.keys()):
        own_group = slug_to_group.get(slug)
        if own_group is None:
            continue
        for alias in valid_aliases_by_id[slug]:
            akey = kindle_weight_key(alias)
            # Check collision against any foreign non-merged entry's headword.
            if akey in headword_groups and akey != own_group:
                foreign_slugs = headword_groups[akey]
                errors.append(
                    f"{locale_name}[{slug}]: explicit alias {alias!r} (key={akey!r}) collides with "
                    f"headword of distinct non-merged entry {foreign_slugs}"
                )
                continue
            # Check collision against an explicit alias on another non-merged entry.
            prev = claimed_alias_keys.get(akey)
            if prev is not None and prev[0] != own_group:
                errors.append(
                    f"{locale_name}[{slug}]: explicit alias {alias!r} (key={akey!r}) collides with "
                    f"explicit alias {prev[2]!r} on distinct non-merged entry {prev[1]!r}"
                )
            elif prev is None:
                claimed_alias_keys[akey] = (own_group, slug, alias)

    return errors


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def validate_repository(
    catalog_path: Path = DEFAULT_CATALOG_PATH,
    locales_dir: Path = DEFAULT_LOCALES_DIR,
    *,
    allow_incomplete: bool = False,
    only_lang: str | None = None,
) -> list[str]:
    """Validate catalog.json and all (or one selected) locale JSON files."""
    errors: list[str] = []
    if not catalog_path.is_file():
        return [f"Catalog file not found: {catalog_path}"]

    try:
        catalog_data = load_json(catalog_path)
    except json.JSONDecodeError as exc:
        return [f"{catalog_path}: invalid JSON: {exc}"]

    errors.extend(validate_catalog_data(catalog_data))
    if errors:
        return errors

    if not locales_dir.is_dir():
        return [f"Locales directory not found: {locales_dir}"]

    if only_lang:
        locale_paths = [locales_dir / f"{only_lang}.json"]
        if not locale_paths[0].is_file():
            return [f"Locale file not found: {locale_paths[0]}"]
    else:
        locale_paths = sorted(locales_dir.glob("*.json"))
        if not locale_paths:
            return [f"No locale JSON files found in {locales_dir}"]

    for lpath in locale_paths:
        try:
            locale_data = load_json(lpath)
        except json.JSONDecodeError as exc:
            errors.append(f"{lpath.name}: invalid JSON: {exc}")
            continue
        errors.extend(
            validate_locale_data(
                catalog_data,
                locale_data,
                locale_name=lpath.name,
                allow_incomplete=allow_incomplete,
            )
        )

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate Greek mythology Kindle dictionary catalog and locale datasets."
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
        "--lang",
        type=str,
        default=None,
        help="Validate only a specific language code (e.g. 'fr', 'en', 'es')",
    )
    parser.add_argument(
        "--allow-incomplete",
        action="store_true",
        help="Allow 'complete': false draft locales with untranslated entries",
    )
    args = parser.parse_args(argv)

    errors = validate_repository(
        catalog_path=args.catalog,
        locales_dir=args.locales_dir,
        allow_incomplete=args.allow_incomplete,
        only_lang=args.lang,
    )
    if errors:
        print(f"Validation FAILED with {len(errors)} error(s):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    scope = f"locale '{args.lang}'" if args.lang else "all locales"
    print(f"Validation OK ({scope}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
