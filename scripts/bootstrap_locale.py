#!/usr/bin/env python3
"""Verify Wikidata QIDs in catalog.json and bootstrap new contributor locale skeletons."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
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
USER_AGENT = (
    "KindleGreekMythologyDictionary/1.0 "
    "(https://github.com/open-source/kindle-dictionary-greek-mythology; Python-urllib)"
)
BATCH_SIZE = 75
SPARQL_TIMEOUT_SECONDS = 30
MAX_RETRIES = 3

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

DEFAULT_CATEGORY_LABELS_EN = {
    "primordial": "Primordial Deity",
    "titan": "Titan",
    "olympian": "Olympian Deity",
    "underworld": "Underworld Deity",
    "deity": "Deity / Nymph",
    "hero": "Hero / Heroine",
    "mortal": "Mortal Figure",
    "creature": "Mythical Creature",
    "group_place": "Mythical Group / Place",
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

    # Aggregated per-QID sets (avoiding SPARQL Cartesian products).
    redirects: dict[str, str] = {}
    p31_by_qid: dict[str, set[str]] = {q: set() for q in all_qids}
    labels_by_qid: dict[str, dict[str, set[str]]] = {
        q: {"fr": set(), "en": set()} for q in all_qids
    }
    descs_by_qid: dict[str, list[str]] = {q: [] for q in all_qids}
    myth_claim_qids: set[str] = set()

    for batch in chunked(all_qids, BATCH_SIZE):
        values = " ".join(f"wd:{q}" for q in batch)

        # Query 1: Redirects, direct P31 instances, and mythological domain claims.
        q_types = f"""
        SELECT ?item ?redirect ?p31 ?mythLink WHERE {{
          VALUES ?item {{ {values} }}
          OPTIONAL {{ ?item owl:sameAs ?redirect . }}
          OPTIONAL {{ ?item wdt:P31 ?p31 . }}
          OPTIONAL {{
            {{
              VALUES ?mythProp {{ wdt:P361 wdt:P1080 wdt:P1441 }}
              ?item ?mythProp ?mythLink .
            }} UNION {{
              VALUES ?mythProj {{ wd:Q10859476 wd:Q8485907 }}
              ?item wdt:P6104 ?mythProj .
              BIND(?mythProj AS ?mythLink)
            }}
          }}
        }}
        """
        for row in run_sparql_query(q_types):
            qid = _qid_from_uri(row["item"]["value"])
            if "redirect" in row:
                target = _qid_from_uri(row["redirect"]["value"])
                if target != qid:
                    redirects[qid] = target
            if "p31" in row:
                p31_by_qid[qid].add(_qid_from_uri(row["p31"]["value"]))
            if "mythLink" in row:
                myth_claim_qids.add(qid)

        # Query 2: Labels, altLabels, and descriptions in FR and EN.
        q_terms = f"""
        SELECT ?item ?lang ?term ?kind WHERE {{
          VALUES ?item {{ {values} }}
          {{
            ?item rdfs:label ?term .
            BIND("label" AS ?kind)
          }} UNION {{
            ?item skos:altLabel ?term .
            BIND("alt" AS ?kind)
          }} UNION {{
            ?item schema:description ?term .
            BIND("desc" AS ?kind)
          }}
          BIND(LANG(?term) AS ?lang)
          FILTER(?lang IN ("fr", "en"))
        }}
        """
        for row in run_sparql_query(q_terms):
            qid = _qid_from_uri(row["item"]["value"])
            lang = row["lang"]["value"]
            term = row["term"]["value"]
            kind = row["kind"]["value"]
            if kind in ("label", "alt"):
                labels_by_qid[qid][lang].add(term)
            elif kind == "desc":
                descs_by_qid[qid].append(term.lower())

    errors: list[str] = []
    for qid, cat_entry in qid_to_entry.items():
        slug = cat_entry["id"]
        ctx = f"{slug} ({qid})"

        if qid in redirects:
            errors.append(f"{ctx}: QID is an unmerged Wikidata redirect to {redirects[qid]}")
            continue

        p31s = p31_by_qid[qid]
        terms_fr = labels_by_qid[qid]["fr"]
        terms_en = labels_by_qid[qid]["en"]
        if not p31s and not terms_fr and not terms_en:
            errors.append(f"{ctx}: QID does not exist or returned empty data from Wikidata")
            continue

        forbidden_hits = sorted(p31s & FORBIDDEN_INSTANCE_QIDS)
        if forbidden_hits:
            errors.append(
                f"{ctx}: QID matches forbidden disambiguation/non-mythological P31 class {forbidden_hits}"
            )
            continue

        desc_blob = " | ".join(descs_by_qid[qid])
        has_myth_signal = (qid in myth_claim_qids) or any(
            kw in desc_blob for kw in MYTH_DESCRIPTION_KEYWORDS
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
