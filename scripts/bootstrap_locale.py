#!/usr/bin/env python3
"""Verify Wikidata QIDs in catalog.json and bootstrap new contributor locale skeletons."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from validate_data import (  # noqa: E402
    DEFAULT_CATALOG_PATH,
    DEFAULT_LOCALES_DIR,
    LANG_CODE_RE,
    MAX_KINDLE_UTF16_UNITS,
    VALID_CATEGORIES,
    find_forbidden_text_issue,
    kindle_weight_key,
    load_json,
    utf16_units,
    validate_catalog_data,
    validate_locale_data,
)

SPARQL_ENDPOINT = "https://query.wikidata.org/sparql"
WIKIDATA_API_ENDPOINT = "https://www.wikidata.org/w/api.php"
USER_AGENT = (
    "KindleGreekMythologyDictionary/1.1 "
    "(https://github.com/Seburan/kindle-dictionary-greek-mythology; Python-urllib)"
)
BATCH_SIZE = 75
WBAPI_BATCH_SIZE = 50
SPARQL_TIMEOUT_SECONDS = 30
MAX_RETRIES = 3

# Explicit mythological P31 instance classes accepted even when descriptions are blank.
MYTH_INSTANCE_QIDS = frozenset(
    {
        "Q22988604",  # mythological Greek character
        "Q4271324",   # mythical character
        "Q22989102",  # Greek deity
        "Q1470705",   # mythical creature
        "Q24334685",  # mythological serpent
    }
)

# Disambiguation and common non-mythological homonym traps (moons, asteroids, continents, taxa, etc.)
FORBIDDEN_INSTANCE_QIDS = frozenset(
    {
        "Q4167410",   # Wikimedia disambiguation page
        "Q22808320",  # Wikimedia human name disambiguation page
        "Q11266439",  # Wikimedia template
        "Q4167836",   # Wikimedia category
        "Q2537",      # natural satellite (e.g. Io moon Q3123)
        "Q3863",      # asteroid (e.g. 433 Eros)
        "Q634",       # planet
        "Q5107",      # continent (e.g. Europe Q46)
        "Q6256",      # country
        "Q16521",     # biological taxon
        "Q11344",     # chemical element
        "Q11173",     # chemical compound
    }
)

PLACE_DESCRIPTION_KEYWORDS = (
    "greece",
    "greek",
    "peloponnese",
    "attica",
    "boeotia",
    "argolis",
    "thessaly",
    "arcadia",
    "achaea",
    "corinthia",
    "messenia",
    "fokida",
    "phocis",
    "aegean",
    "ionian",
    "mediterranean",
    "cyclades",
    "crete",
    "sicily",
    "anatolia",
    "turkey",
    "asia minor",
    "black sea",
    "caucasus",
    "egypt",
    "phoenicia",
    "tauris",
    "thrace",
    "polis",
    "ancient",
    "archaeological",
    "island",
    "archipelago",
    "mountain",
    "volcano",
    "stratovolcano",
    "cape",
    "peninsula",
    "sea",
    "strait",
    "lake",
    "city",
    "town",
    "settlement",
    "region",
    "kingdom",
    "realm",
    "sanctuary",
    "oracle",
    "grèce",
    "grec",
    "île",
    "archipel",
    "mont",
    "montagne",
    "volcan",
    "mer",
    "détroit",
    "lac",
    "cité",
    "ville",
    "région",
    "royaume",
    "sanctuaire",
    "antique",
    "péloponnèse",
    "crète",
    "sicile",
    "égypte",
)

MYTH_DESCRIPTION_KEYWORDS = (
    "myth",
    "deity",
    "god",
    "goddess",
    "titan",
    "nymph",
    "hero",
    "king",
    "queen",
    "princess",
    "prince",
    "monster",
    "creature",
    "giant",
    "centaur",
    "cyclops",
    "iliad",
    "odyssey",
    "trojan",
    "greek",
    "underworld",
    "hades",
    "muse",
    "fury",
    "furies",
    "gorgon",
    "wind",
    "oracle",
    "seer",
    "argonaut",
    "amazon",
    "dieu",
    "déesse",
    "divinité",
    "héros",
    "héroïne",
    "roi",
    "reine",
    "princesse",
    "monstre",
    "créature",
    "géant",
    "centaure",
    "cyclope",
    "nymphe",
    "titan",
    "iliade",
    "odyssée",
    "troie",
    "enfers",
    "grec",
)

def _build_keyword_pattern(keywords: tuple[str, ...]) -> re.Pattern[str]:
    """Compile word-boundary anchored regex so short terms ('mer', 'lac', 'roi') avoid false matches."""
    parts = [rf"(?<!\w){re.escape(kw)}(?!\w)" if len(kw) <= 3 else rf"(?<!\w){re.escape(kw)}" for kw in keywords]
    return re.compile("|".join(parts), re.IGNORECASE)


MYTH_DESCRIPTION_RE = _build_keyword_pattern(MYTH_DESCRIPTION_KEYWORDS)
PLACE_DESCRIPTION_RE = _build_keyword_pattern(PLACE_DESCRIPTION_KEYWORDS)

DEFAULT_CATEGORY_LABELS_EN = {
    "primordial": "Primordial Deity",
    "titan": "Titan",
    "olympian": "Olympian Deity",
    "underworld": "Underworld Deity",
    "deity": "Deity / Nymph",
    "hero": "Hero / Heroine",
    "mortal": "Mortal Figure",
    "creature": "Mythical Creature",
    "group_place": "Mythical Group / Realm",
    "place": "Geographical Place",
}


def run_sparql_query(
    query: str,
    *,
    timeout: int = SPARQL_TIMEOUT_SECONDS,
    max_retries: int = MAX_RETRIES,
) -> list[dict[str, Any]]:
    """Execute a Wikidata SPARQL query with timeout and exponential backoff on 429/5xx."""
    params = urllib.parse.urlencode({"query": query})
    url = f"{SPARQL_ENDPOINT}?{params}"
    headers = {
        "Accept": "application/sparql-results+json",
        "User-Agent": USER_AGENT,
    }

    last_exc: Exception | None = None
    for attempt in range(max_retries):
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
                return payload.get("results", {}).get("bindings", [])
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code in (429, 500, 502, 503, 504) and attempt + 1 < max_retries:
                retry_after = exc.headers.get("Retry-After")
                delay = float(retry_after) if (retry_after and retry_after.isdigit()) else (2.0 ** attempt)
                time.sleep(min(delay, 15.0))
                continue
            raise RuntimeError(f"Wikidata SPARQL HTTP {exc.code}: {exc.reason}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            last_exc = exc
            if attempt + 1 < max_retries:
                time.sleep(2.0 ** attempt)
                continue
            raise RuntimeError(f"Wikidata SPARQL connection failed: {exc}") from exc

    raise RuntimeError(f"Wikidata SPARQL failed after {max_retries} attempts: {last_exc}")


def chunked(items: list[str], size: int = BATCH_SIZE) -> list[list[str]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def _qid_from_uri(uri: str) -> str:
    return uri.rsplit("/", 1)[-1]


def fetch_wikidata_entities(
    qids: list[str],
    *,
    languages: str = "fr|en",
    timeout: int = SPARQL_TIMEOUT_SECONDS,
    max_retries: int = MAX_RETRIES,
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """Fetch Wikidata entities in bounded batches via MediaWiki wbgetentities API."""
    entities: dict[str, dict[str, Any]] = {}
    redirects: dict[str, str] = {}
    headers = {
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }

    for batch in chunked(qids, WBAPI_BATCH_SIZE):
        params = urllib.parse.urlencode(
            {
                "action": "wbgetentities",
                "ids": "|".join(batch),
                "props": "labels|aliases|descriptions|claims",
                "languages": languages,
                "format": "json",
            }
        )
        url = f"{WIKIDATA_API_ENDPOINT}?{params}"
        last_exc: Exception | None = None
        payload: dict[str, Any] | None = None

        for attempt in range(max_retries):
            req = urllib.request.Request(url, headers=headers, method="GET")
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    parsed = json.loads(resp.read().decode("utf-8"))
                if isinstance(parsed, dict) and "error" in parsed:
                    err_obj = parsed["error"]
                    err_code = err_obj.get("code", "unknown") if isinstance(err_obj, dict) else str(err_obj)
                    err_info = err_obj.get("info", "") if isinstance(err_obj, dict) else ""
                    if err_code in ("maxlag", "ratelimited", "readonly") and attempt + 1 < max_retries:
                        time.sleep(2.0 ** attempt)
                        continue
                    raise RuntimeError(f"Wikidata API error ({err_code}): {err_info}")
                payload = parsed
                break
            except urllib.error.HTTPError as exc:
                last_exc = exc
                if exc.code in (429, 500, 502, 503, 504) and attempt + 1 < max_retries:
                    retry_after = exc.headers.get("Retry-After")
                    delay = (
                        float(retry_after)
                        if (retry_after and retry_after.isdigit())
                        else (2.0 ** attempt)
                    )
                    time.sleep(min(delay, 15.0))
                    continue
                raise RuntimeError(f"Wikidata API HTTP {exc.code}: {exc.reason}") from exc
            except (urllib.error.URLError, TimeoutError) as exc:
                last_exc = exc
                if attempt + 1 < max_retries:
                    time.sleep(2.0 ** attempt)
                    continue
                raise RuntimeError(f"Wikidata API connection failed: {exc}") from exc

        if payload is None:
            raise RuntimeError(f"Wikidata API failed after {max_retries} attempts: {last_exc}")

        for req_qid, ent in payload.get("entities", {}).items():
            if not isinstance(ent, dict):
                continue
            actual_id = ent.get("id")
            if actual_id and actual_id != req_qid:
                redirects[req_qid] = actual_id
            entities[req_qid] = ent

    return entities, redirects


def _extract_claim_qids(claims: dict[str, Any], prop: str) -> set[str]:
    found: set[str] = set()
    for stmt in claims.get(prop, []):
        if stmt.get("rank") == "deprecated":
            continue
        snak = stmt.get("mainsnak", {})
        if snak.get("snaktype", "value") != "value":
            continue
        val = snak.get("datavalue", {}).get("value")
        if isinstance(val, dict) and isinstance(val.get("id"), str):
            found.add(val["id"])
    return found


def _has_active_coordinate_claim(claims: dict[str, Any]) -> bool:
    for stmt in claims.get("P625", []):
        if stmt.get("rank") == "deprecated":
            continue
        snak = stmt.get("mainsnak", {})
        if snak.get("snaktype", "value") != "value":
            continue
        val = snak.get("datavalue", {}).get("value")
        if isinstance(val, dict) and "latitude" in val and "longitude" in val:
            return True
    return False


def verify_catalog_against_wikidata(
    catalog_path: Path = DEFAULT_CATALOG_PATH,
    locales_dir: Path = DEFAULT_LOCALES_DIR,
) -> list[str]:
    """Verify every QID in catalog.json against Wikidata anti-poisoning and FR/EN labels."""
    catalog_data = load_json(catalog_path)
    cat_errors = validate_catalog_data(catalog_data)
    if cat_errors:
        return cat_errors
    entries = catalog_data.get("entries", [])
    fr_path = locales_dir / "fr.json"
    en_path = locales_dir / "en.json"
    fr_entries = load_json(fr_path).get("entries", {}) if fr_path.is_file() else {}
    en_entries = load_json(en_path).get("entries", {}) if en_path.is_file() else {}

    qid_to_entry: dict[str, dict[str, Any]] = {e["wikidata_id"]: e for e in entries}
    all_qids = [e["wikidata_id"] for e in entries]

    entities_by_qid, redirects = fetch_wikidata_entities(all_qids)
    myth_projects = frozenset({"Q10859476", "Q8485907"})

    errors: list[str] = []
    for qid, cat_entry in qid_to_entry.items():
        slug = cat_entry["id"]
        category = cat_entry["category"]
        ctx = f"{slug} ({qid})"

        if qid in redirects:
            errors.append(f"{ctx}: QID is an unmerged Wikidata redirect to {redirects[qid]}")
            continue

        ent = entities_by_qid.get(qid)
        if not ent or "missing" in ent:
            errors.append(f"{ctx}: QID does not exist or returned empty data from Wikidata")
            continue

        claims = ent.get("claims", {})
        p31s = _extract_claim_qids(claims, "P31")
        has_p625 = _has_active_coordinate_claim(claims)
        has_myth_claim = bool(
            _extract_claim_qids(claims, "P361")
            or _extract_claim_qids(claims, "P1080")
            or _extract_claim_qids(claims, "P1441")
            or (_extract_claim_qids(claims, "P6104") & myth_projects)
        )

        terms_by_lang: dict[str, set[str]] = {"fr": set(), "en": set()}
        descs: list[str] = []
        for lang in ("fr", "en"):
            lbl = ent.get("labels", {}).get(lang, {}).get("value")
            if lbl:
                terms_by_lang[lang].add(lbl)
            for alt in ent.get("aliases", {}).get(lang, []):
                aval = alt.get("value")
                if aval:
                    terms_by_lang[lang].add(aval)
            dval = ent.get("descriptions", {}).get(lang, {}).get("value")
            if dval:
                descs.append(dval.lower())

        terms_fr = terms_by_lang["fr"]
        terms_en = terms_by_lang["en"]
        if not p31s and not terms_fr and not terms_en:
            errors.append(f"{ctx}: QID returned empty claims and labels from Wikidata")
            continue

        forbidden_hits = sorted(p31s & FORBIDDEN_INSTANCE_QIDS)
        if forbidden_hits:
            errors.append(
                f"{ctx}: QID matches forbidden disambiguation/non-mythological P31 class {forbidden_hits}"
            )
            continue

        desc_blob = " | ".join(descs)
        if category == "place":
            has_place_signal = has_p625 and bool(PLACE_DESCRIPTION_RE.search(desc_blob))
            if not has_place_signal:
                errors.append(
                    f"{ctx}: 'place' QID lacks Wikidata P625 coordinates or geographic signal "
                    f"(P625={has_p625}, desc={desc_blob!r})"
                )
        else:
            has_myth_signal = (
                has_myth_claim
                or bool(p31s & MYTH_INSTANCE_QIDS)
                or bool(MYTH_DESCRIPTION_RE.search(desc_blob))
            )
            if not has_myth_signal:
                errors.append(
                    f"{ctx}: QID lacks mythological/classical signal in claims or descriptions ({desc_blob!r})"
                )

        # Verify alignment with fr.json and en.json headword/aliases when available.
        for lang, loc_map, wd_terms in (
            ("fr", fr_entries, terms_fr),
            ("en", en_entries, terms_en),
        ):
            if slug in loc_map and wd_terms:
                loc_item = loc_map[slug]
                local_candidates = [loc_item.get("headword", "")] + list(loc_item.get("aliases", []))
                local_keys = {kindle_weight_key(c) for c in local_candidates if c}
                wd_keys = {kindle_weight_key(t) for t in wd_terms if t}
                if not (local_keys & wd_keys):
                    errors.append(
                        f"{ctx} [{lang}]: local labels {local_candidates!r} do not match any "
                        f"Wikidata {lang} label/altLabel {sorted(wd_terms)[:6]!r}"
                    )

    return errors


def sanitize_candidate_label(raw: str) -> str | None:
    """Clean and validate a candidate Wikidata label/altLabel against Kindle bounds."""
    cleaned = " ".join(raw.strip().split())
    if not cleaned:
        return None
    if find_forbidden_text_issue(cleaned) is not None:
        return None
    if utf16_units(cleaned) > MAX_KINDLE_UTF16_UNITS:
        return None
    if kindle_weight_key(cleaned) == "":
        return None
    return cleaned


def sanitize_bootstrapped_entries(
    catalog_entries: list[dict[str, Any]],
    raw_by_slug: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Build collision-free skeleton locale entries that pass validate_data --allow-incomplete.

    - Applies deterministic headword fallback: label[lang] -> label[en] -> label[fr] -> slug.
    - Groups homonyms by kindle_weight_key(headword).
    - Filters skos:altLabel candidates: drops empty/zero-weight, >127 UTF-16 units, HTML/control
      chars, exact duplicate of own headword, and any kindle_weight_key() collision against a
      distinct non-merged entry's headword or already retained alias.
    """
    chosen_headwords: dict[str, str] = {}
    headword_groups: dict[str, list[str]] = {}

    for item in catalog_entries:
        slug = item["id"]
        info = raw_by_slug.get(slug, {})
        headword: str | None = None
        for candidate in (
            info.get("label_target"),
            info.get("label_en"),
            info.get("label_fr"),
            slug.replace("_", " ").title(),
        ):
            if isinstance(candidate, str):
                sanitized = sanitize_candidate_label(candidate)
                if sanitized is not None:
                    headword = sanitized
                    break
        if headword is None:
            raise ValueError(f"Failed to resolve fallback headword for {slug!r}")
        chosen_headwords[slug] = headword
        hw_key = kindle_weight_key(headword)
        headword_groups.setdefault(hw_key, []).append(slug)

    slug_to_group = {
        slug: gkey for gkey, slugs in headword_groups.items() for slug in slugs
    }
    # Track explicit alias weight keys claimed by each group_key to prevent cross-entry collisions.
    claimed_alias_owner: dict[str, str] = {}

    out_entries: dict[str, dict[str, Any]] = {}
    for item in catalog_entries:
        slug = item["id"]
        info = raw_by_slug.get(slug, {})
        headword = chosen_headwords[slug]
        own_group = slug_to_group[slug]

        seen_exact: set[str] = {headword}
        clean_aliases: list[str] = []
        for raw_alt in sorted(info.get("alt_labels", set())):
            alt = sanitize_candidate_label(raw_alt)
            if alt is None or alt in seen_exact:
                continue
            akey = kindle_weight_key(alt)
            # Reject if colliding with a distinct non-merged entry's headword.
            if akey in headword_groups and akey != own_group:
                continue
            # Reject if colliding with an alias already claimed by a distinct non-merged entry.
            owner = claimed_alias_owner.get(akey)
            if owner is not None and owner != own_group:
                continue
            claimed_alias_owner[akey] = own_group
            seen_exact.add(alt)
            clean_aliases.append(alt)

        parents = sorted(info.get("parents", set()))
        lineage_hint = ", ".join(p for p in parents if find_forbidden_text_issue(p) is None)

        out_entries[slug] = {
            "headword": headword,
            "aliases": clean_aliases,
            "epithet": "",
            "lineage": lineage_hint,
            "location": "",
            "summary": "",
            "hades_note": None,
        }

    return out_entries


def bootstrap_locale(
    lang: str,
    *,
    catalog_path: Path = DEFAULT_CATALOG_PATH,
    output_path: Path | None = None,
    force: bool = False,
) -> Path:
    """Query Wikidata in bounded batches and write a validated starter locale skeleton."""
    if not LANG_CODE_RE.match(lang):
        raise ValueError(f"Invalid language code: {lang!r}")

    target_path = output_path or (DEFAULT_LOCALES_DIR / f"{lang}.json")
    if target_path.exists() and not force:
        raise FileExistsError(f"{target_path} already exists (pass --force to overwrite)")

    catalog_data = load_json(catalog_path)
    cat_errors = validate_catalog_data(catalog_data)
    if cat_errors:
        raise ValueError("Invalid catalog.json:\n  - " + "\n  - ".join(cat_errors))
    catalog_entries = catalog_data["entries"]
    qid_to_slug = {e["wikidata_id"]: e["id"] for e in catalog_entries}
    all_qids = [e["wikidata_id"] for e in catalog_entries]

    raw_by_slug: dict[str, dict[str, Any]] = {
        e["id"]: {
            "label_target": None,
            "label_en": None,
            "label_fr": None,
            "alt_labels": set(),
            "parents": set(),
        }
        for e in catalog_entries
    }

    exact_target_slugs: set[str] = set()
    parents_by_slug: dict[str, dict[str, dict[str, str]]] = {
        e["id"]: {} for e in catalog_entries
    }

    # RDF/Wikidata language tags in LANG(?term) are normalized to lowercase (e.g. 'pt-br', 'zh-hans').
    target_lang = lang.lower()
    base_lang = target_lang.split("-", 1)[0]
    langs_filter = ", ".join(f'"{c}"' for c in sorted({target_lang, base_lang, "en", "fr"}))
    parent_langs_filter = ", ".join(f'"{c}"' for c in sorted({target_lang, base_lang}))

    for batch in chunked(all_qids, BATCH_SIZE):
        values = " ".join(f"wd:{q}" for q in batch)

        # Query A: Labels and altLabels without Cartesian join.
        q_labels = f"""
        SELECT ?item ?lLang ?term ?kind WHERE {{
          VALUES ?item {{ {values} }}
          {{
            ?item rdfs:label ?term .
            BIND("label" AS ?kind)
          }} UNION {{
            ?item skos:altLabel ?term .
            BIND("alt" AS ?kind)
          }}
          BIND(LANG(?term) AS ?lLang)
          FILTER(?lLang IN ({langs_filter}))
        }}
        """
        for row in run_sparql_query(q_labels):
            qid = _qid_from_uri(row["item"]["value"])
            slug = qid_to_slug[qid]
            rec = raw_by_slug[slug]
            term_lang = row["lLang"]["value"].lower()
            term = row["term"]["value"]
            kind = row["kind"]["value"]
            if kind == "label":
                if term_lang == target_lang:
                    rec["label_target"] = term
                    exact_target_slugs.add(slug)
                elif term_lang == base_lang and slug not in exact_target_slugs:
                    rec["label_target"] = term
                if term_lang == "en":
                    rec["label_en"] = term
                if term_lang == "fr":
                    rec["label_fr"] = term
            elif kind == "alt" and term_lang in (target_lang, base_lang):
                rec["alt_labels"].add(term)

        # Query B: Deduplicated father (P22) and mother (P25) labels preferring target_lang over base_lang.
        q_parents = f"""
        SELECT ?item ?parent ?pLang ?parentLabel WHERE {{
          VALUES ?item {{ {values} }}
          {{ ?item wdt:P22 ?parent . }} UNION {{ ?item wdt:P25 ?parent . }}
          ?parent rdfs:label ?parentLabel .
          BIND(LANG(?parentLabel) AS ?pLang)
          FILTER(?pLang IN ({parent_langs_filter}))
        }}
        """
        for row in run_sparql_query(q_parents):
            qid = _qid_from_uri(row["item"]["value"])
            parent_qid = _qid_from_uri(row["parent"]["value"])
            p_lang = row["pLang"]["value"].lower()
            slug = qid_to_slug[qid]
            parents_by_slug[slug].setdefault(parent_qid, {})[p_lang] = row["parentLabel"]["value"]

    for slug, by_parent_qid in parents_by_slug.items():
        for lang_map in by_parent_qid.values():
            chosen_parent = lang_map.get(target_lang) or lang_map.get(base_lang)
            if chosen_parent:
                raw_by_slug[slug]["parents"].add(chosen_parent)

    entries_obj = sanitize_bootstrapped_entries(catalog_entries, raw_by_slug)
    skeleton = {
        "schema_version": 1,
        "language": lang,
        "complete": False,
        "metadata": {
            "title": f"Greek Mythology Kindle Dictionary ({lang})",
            "creator": "Contributors to kindle-dictionary-greek-mythology",
            "description": (
                f"Custom Kindle dictionary for Greek mythology and Hades I & II ({lang} draft)."
            ),
            "ui_labels": {
                "lineage": "Lineage",
                "location": "Location",
                "hades": "In Hades",
            },
            "category_labels": {
                cat: DEFAULT_CATEGORY_LABELS_EN[cat] for cat in sorted(VALID_CATEGORIES)
            },
        },
        "entries": entries_obj,
    }

    validation_errors = validate_locale_data(
        catalog_data,
        skeleton,
        locale_name=target_path.name,
        allow_incomplete=True,
    )
    if validation_errors:
        raise RuntimeError(
            "Generated skeleton failed validation:\n  - " + "\n  - ".join(validation_errors)
        )

    target_path.parent.mkdir(parents=True, exist_ok=True)
    with target_path.open("w", encoding="utf-8") as fh:
        json.dump(skeleton, fh, ensure_ascii=False, indent=2)
        fh.write("\n")

    return target_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify Wikidata QIDs or bootstrap a new language skeleton from Wikidata."
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--verify-catalog",
        action="store_true",
        help="Verify all catalog.json Wikidata QIDs against anti-poisoning and label checks",
    )
    group.add_argument(
        "--lang",
        type=str,
        help="Target language code to bootstrap (e.g. 'es', 'it', 'de')",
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
        help="Directory containing locale JSON files",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Custom output path for bootstrapped locale JSON",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite target locale file if it already exists",
    )
    args = parser.parse_args(argv)

    try:
        if args.verify_catalog:
            errors = verify_catalog_against_wikidata(args.catalog, args.locales_dir)
            if errors:
                print(
                    f"Wikidata catalog verification FAILED with {len(errors)} issue(s):",
                    file=sys.stderr,
                )
                for err in errors:
                    print(f"  - {err}", file=sys.stderr)
                return 1
            catalog_count = len(load_json(args.catalog).get("entries", []))
            print(f"Wikidata catalog verification OK ({catalog_count} QIDs verified).")
            return 0

        out_path = bootstrap_locale(
            args.lang,
            catalog_path=args.catalog,
            output_path=args.output,
            force=args.force,
        )
        print(f"Bootstrapped locale skeleton written to {out_path}")
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
