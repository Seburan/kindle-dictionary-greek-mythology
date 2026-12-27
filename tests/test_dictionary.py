#!/usr/bin/env python3
"""Offline unit and end-to-end MOBI lookup tests for kindle-dictionary-greek-mythology."""

from __future__ import annotations

import copy
import hashlib
import io
import json
import math
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import bootstrap_locale  # noqa: E402
import build_dict  # noqa: E402
import render_map  # noqa: E402
import validate_data  # noqa: E402

LOOKUP_POS_RE = re.compile(r"\bat text position (\d+)\s*$")


def run_lookup(kindling_bin: Path, mobi_path: Path, word: str) -> tuple[int, str, int | None]:
    """Invoke kindling-cli lookup and parse (returncode, stdout_line, text_pos)."""
    proc = subprocess.run(
        [str(kindling_bin), "lookup", str(mobi_path), word],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    out = proc.stdout.strip()
    m = LOOKUP_POS_RE.search(out)
    pos = int(m.group(1)) if m else None
    return proc.returncode, out, pos


class TestKindleWeightAndValidation(unittest.TestCase):
    def test_kindle_weight_key_collation_rules(self) -> None:
        self.assertEqual(validate_data.kindle_weight_key("d'Ino"), "dino")
        self.assertEqual(validate_data.kindle_weight_key("Dino"), "dino")
        self.assertEqual(
            validate_data.kindle_weight_key("d'Ino"),
            validate_data.kindle_weight_key("Dino"),
        )
        self.assertEqual(
            validate_data.kindle_weight_key("Éros"),
            validate_data.kindle_weight_key("Eros"),
        )
        self.assertEqual(
            validate_data.kindle_weight_key("Œdipe"),
            validate_data.kindle_weight_key("Oedipe"),
        )
        self.assertEqual(
            validate_data.kindle_weight_key("d’Œdipe"),
            validate_data.kindle_weight_key("d'Oedipe"),
        )
        self.assertEqual(
            validate_data.kindle_weight_key("Hermes'"),
            validate_data.kindle_weight_key("Hermes"),
        )
        self.assertEqual(validate_data.kindle_weight_key("..."), "")
        self.assertEqual(validate_data.kindle_weight_key("---"), "")
        self.assertEqual(validate_data.kindle_weight_key("   "), "")

    def test_zero_weight_html_and_utf16_bounds_rejected(self) -> None:
        errors: list[str] = []
        self.assertFalse(validate_data.validate_label_bounds("...", "ctx", errors))
        self.assertFalse(validate_data.validate_label_bounds("---", "ctx", errors))
        self.assertFalse(validate_data.validate_label_bounds("<b>Zeus</b>", "ctx", errors))
        self.assertFalse(validate_data.validate_label_bounds("Zeus\x07", "ctx", errors))
        # 128 BMP characters = 128 UTF-16 units (> 127)
        self.assertFalse(validate_data.validate_label_bounds("A" * 128, "ctx", errors))
        # 64 astral emojis = 128 UTF-16 surrogate units (> 127)
        self.assertFalse(validate_data.validate_label_bounds("⚡" * 64, "ctx", errors))
        self.assertEqual(len(errors), 6)

    def test_repository_datasets_pass_strict_validation(self) -> None:
        errors = validate_data.validate_repository()
        self.assertEqual(errors, [], msg="\n".join(errors))

        catalog = validate_data.load_json(validate_data.DEFAULT_CATALOG_PATH)
        count = len(catalog["entries"])
        self.assertGreaterEqual(count, 360)
        place_count = sum(1 for e in catalog["entries"] if e["category"] == "place")
        self.assertGreaterEqual(place_count, 80)

    def test_place_schema_coords_and_location_validation(self) -> None:
        base_meta = validate_data.load_json(validate_data.DEFAULT_LOCALES_DIR / "fr.json")["metadata"]
        # 1. Missing coords on 'place', out-of-bounds coords, and coords on non-place are rejected.
        bad_cat = {
            "entries": [
                {"id": "delphi", "wikidata_id": "Q75459", "category": "place", "sources": ["thesee"]},
                {
                    "id": "far_place",
                    "wikidata_id": "Q1234567",
                    "category": "place",
                    "coords": [5.0, 90.0],
                    "sources": ["thesee"],
                },
                {
                    "id": "nan_place",
                    "wikidata_id": "Q1234568",
                    "category": "place",
                    "coords": [math.nan, 23.0],
                    "sources": ["thesee"],
                },
                {
                    "id": "bool_place",
                    "wikidata_id": "Q1234569",
                    "category": "place",
                    "coords": [True, 23.0],
                    "sources": ["thesee"],
                },
                {
                    "id": "zeus",
                    "wikidata_id": "Q34201",
                    "category": "olympian",
                    "coords": [38.0, 23.0],
                    "sources": ["hermes"],
                },
            ]
        }
        cat_errs = validate_data.validate_catalog_data(bad_cat, min_entries=1)
        self.assertTrue(any("delphi" in e and "coords" in e for e in cat_errs), msg=str(cat_errs))
        self.assertTrue(any("far_place" in e and "outside" in e for e in cat_errs), msg=str(cat_errs))
        self.assertTrue(any("nan_place" in e and "outside" in e for e in cat_errs), msg=str(cat_errs))
        self.assertTrue(any("bool_place" in e and "coords" in e for e in cat_errs), msg=str(cat_errs))
        self.assertTrue(any("zeus" in e and "only allowed" in e for e in cat_errs), msg=str(cat_errs))

        # 2. Missing location on complete 'place' & non-empty location on non-'place' (even drafts!) are rejected.
        good_cat = {
            "entries": [
                {
                    "id": "delphi",
                    "wikidata_id": "Q75459",
                    "category": "place",
                    "coords": [38.48, 22.50],
                    "sources": ["thesee"],
                },
                {"id": "connidas", "wikidata_id": "Q16330640", "category": "mortal", "sources": ["thesee"]},
            ]
        }
        bad_loc = {
            "language": "fr",
            "complete": True,
            "metadata": base_meta,
            "entries": {
                "delphi": {
                    "headword": "Delphes",
                    "aliases": [],
                    "epithet": "Sanctuaire d'Apollon",
                    "lineage": "",
                    "location": "",
                    "summary": "Sanctuaire prophétique.",
                    "hades_note": None,
                },
                "connidas": {
                    "headword": "Connidas",
                    "aliases": [],
                    "epithet": "Précepteur",
                    "lineage": "",
                    "location": "Trézène",
                    "summary": "Précepteur de Thésée.",
                    "hades_note": None,
                },
            },
        }
        loc_errs = validate_data.validate_locale_data(good_cat, bad_loc, locale_name="test_places.json")
        self.assertTrue(any("delphi].location" in e for e in loc_errs), msg=str(loc_errs))
        self.assertTrue(any("connidas].location" in e for e in loc_errs), msg=str(loc_errs))

        # Draft (--allow-incomplete): empty summary with populated location is rejected for both place & non-place.
        draft_loc = copy.deepcopy(bad_loc)
        draft_loc["complete"] = False
        draft_loc["entries"]["delphi"]["summary"] = ""
        draft_loc["entries"]["delphi"]["location"] = "Phocide"
        draft_loc["entries"]["connidas"]["summary"] = ""
        draft_errs = validate_data.validate_locale_data(
            good_cat, draft_loc, locale_name="draft.json", allow_incomplete=True
        )
        self.assertTrue(any("delphi].location" in e for e in draft_errs), msg=str(draft_errs))
        self.assertTrue(any("connidas].location" in e for e in draft_errs), msg=str(draft_errs))

    def test_wikidata_api_error_payload_and_deprecated_claims_handled(self) -> None:
        # 1. HTTP-200 MediaWiki {"error": ...} must raise RuntimeError rather than silently returning {}.
        err_bytes = json.dumps({"error": {"code": "badvalue", "info": "invalid ids"}}).encode("utf-8")

        class _FakeResp(io.BytesIO):
            def __enter__(self) -> "_FakeResp":
                return self

            def __exit__(self, *_: object) -> None:
                return None

        with mock.patch.object(
            bootstrap_locale.urllib.request, "urlopen", return_value=_FakeResp(err_bytes)
        ):
            with self.assertRaisesRegex(RuntimeError, "Wikidata API error"):
                bootstrap_locale.fetch_wikidata_entities(["Q75459"], max_retries=1)

        # 2. Deprecated P31 & P625 claims are ignored by verify_catalog_against_wikidata().
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            cat_file = tpath / "catalog.json"
            loc_dir = tpath / "locales"
            loc_dir.mkdir()
            cat_file.write_text(
                json.dumps(
                    {
                        "entries": [
                            {
                                "id": "delphi",
                                "wikidata_id": "Q75459",
                                "category": "place",
                                "coords": [38.48, 22.50],
                                "sources": ["thesee"],
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            fake_entities = {
                "Q75459": {
                    "id": "Q75459",
                    "labels": {"fr": {"value": "Delphes"}, "en": {"value": "Delphi"}},
                    "descriptions": {"en": {"value": "ancient sanctuary in Greece"}},
                    "claims": {
                        "P625": [
                            {
                                "rank": "deprecated",
                                "mainsnak": {
                                    "snaktype": "value",
                                    "datavalue": {"value": {"latitude": 38.48, "longitude": 22.50}},
                                },
                            }
                        ]
                    },
                }
            }
            with mock.patch.object(
                bootstrap_locale, "validate_catalog_data", return_value=[]
            ), mock.patch.object(
                bootstrap_locale, "fetch_wikidata_entities", return_value=(fake_entities, {})
            ):
                errs = bootstrap_locale.verify_catalog_against_wikidata(cat_file, loc_dir)
            self.assertTrue(any("P625=False" in e for e in errs), msg=str(errs))

    def test_explicit_alias_foreign_collision_rejected(self) -> None:
        cat = {
            "entries": [
                {"id": "artemis", "wikidata_id": "Q39503", "category": "olympian", "sources": ["artemis"]},
                {"id": "phoebe", "wikidata_id": "Q183281", "category": "titan", "sources": ["artemis"]},
            ]
        }
        base_meta = validate_data.load_json(validate_data.DEFAULT_LOCALES_DIR / "fr.json")["metadata"]
        loc = {
            "language": "fr",
            "complete": True,
            "metadata": base_meta,
            "entries": {
                "artemis": {
                    "headword": "Artémis",
                    "aliases": ["Phebe"],  # Collides with phoebe's headword "Phébé" via accent-folded weight key!
                    "epithet": "Chasse",
                    "lineage": "Léto",
                    "summary": "Déesse de la chasse.",
                    "hades_note": "",
                },
                "phoebe": {
                    "headword": "Phébé",
                    "aliases": [],
                    "epithet": "Titanide",
                    "lineage": "Ouranos",
                    "summary": "Titanide.",
                    "hades_note": "",
                },
            },
        }
        errs = validate_data.validate_locale_data(cat, loc, locale_name="test.json")
        self.assertTrue(any("collides with headword" in e for e in errs), msg=str(errs))

    def test_bootstrap_sanitization_and_allow_incomplete_lifecycle(self) -> None:
        cat = {
            "entries": [
                {"id": "apollo", "wikidata_id": "Q37340", "category": "olympian", "sources": ["hermes", "hades2"]},
                {"id": "helios", "wikidata_id": "Q134270", "category": "titan", "sources": ["ulysse"]},
                {"id": "phoebe", "wikidata_id": "Q183281", "category": "titan", "sources": ["artemis"]},
            ]
        }
        raw_by_slug = {
            "apollo": {
                "label_target": "Apolo",
                "label_en": "Apollo",
                "label_fr": "Apollon",
                # Shared "Febo" with Helios, foreign headword collision "Febe", HTML, zero-weight, overlong
                "alt_labels": {"Febo", "Febe", "<b>Apolo</b>", "...", "X" * 130, "Apolo"},
                "parents": {"Zeus", "Leto"},
            },
            "helios": {
                "label_target": "Helios",
                "label_en": "Helios",
                "label_fr": "Hélios",
                "alt_labels": {"Febo", "Sol"},
                "parents": {"Hiperión", "Tea"},
            },
            "phoebe": {
                "label_target": None,  # Triggers deterministic fallback -> "Febe" via label_en? Let's test fallback
                "label_en": "Febe",
                "label_fr": "Phébé",
                "alt_labels": set(),
                "parents": set(),
            },
        }
        sanitized = bootstrap_locale.sanitize_bootstrapped_entries(cat["entries"], raw_by_slug)
        self.assertEqual(sanitized["phoebe"]["headword"], "Febe")
        # "Febe" dropped from apollo aliases (collides with phoebe headword)
        self.assertNotIn("Febe", sanitized["apollo"]["aliases"])
        # "Febo" retained on apollo only, dropped from helios to avoid cross-entry collision
        self.assertIn("Febo", sanitized["apollo"]["aliases"])
        self.assertNotIn("Febo", sanitized["helios"]["aliases"])
        self.assertIn("Sol", sanitized["helios"]["aliases"])

        base_meta = validate_data.load_json(validate_data.DEFAULT_LOCALES_DIR / "en.json")["metadata"]
        skeleton = {
            "schema_version": 1,
            "language": "es",
            "complete": False,
            "metadata": base_meta,
            "entries": sanitized,
        }
        # Strict validation rejects complete=false
        strict_errs = validate_data.validate_locale_data(cat, skeleton, allow_incomplete=False)
        self.assertTrue(strict_errs)
        # --allow-incomplete passes out of the box!
        inc_errs = validate_data.validate_locale_data(cat, skeleton, allow_incomplete=True)
        self.assertEqual(inc_errs, [], msg="\n".join(inc_errs))

        # Building a 0-translated skeleton fails fast
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            cat_file = tpath / "catalog.json"
            loc_dir = tpath / "locales"
            loc_dir.mkdir()
            full_cat = copy.deepcopy(validate_data.load_json(validate_data.DEFAULT_CATALOG_PATH))
            cat_file.write_text(json.dumps(full_cat), encoding="utf-8")
            empty_entries = {
                e["id"]: {
                    "headword": e["id"].replace("_", " ").title(),
                    "aliases": [],
                    "epithet": "",
                    "lineage": "",
                    "summary": "",
                    "hades_note": None,
                }
                for e in full_cat["entries"]
            }
            es_doc = {
                "schema_version": 1,
                "language": "es",
                "complete": False,
                "metadata": base_meta,
                "entries": empty_entries,
            }
            (loc_dir / "es.json").write_text(json.dumps(es_doc), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "0 translated entries"):
                build_dict.build_language_dictionary(
                    "es",
                    catalog_path=cat_file,
                    locales_dir=loc_dir,
                    build_dir=tpath / "build",
                    dist_dir=tpath / "dist",
                    allow_incomplete=True,
                    opf_only=True,
                )

            # Translating a Feuilletons-only entry WITHOUT hades_note succeeds!
            non_hades_id = next(
                e["id"] for e in full_cat["entries"]
                if not (set(e["sources"]) & {"hades1", "hades2"})
            )
            hades_id = next(
                e["id"] for e in full_cat["entries"]
                if set(e["sources"]) & {"hades1", "hades2"}
            )
            es_doc["entries"][non_hades_id]["summary"] = "Resumen claro sin Hades."
            (loc_dir / "es.json").write_text(json.dumps(es_doc), encoding="utf-8")
            opf_p, _, grp, _ = build_dict.build_language_dictionary(
                "es",
                catalog_path=cat_file,
                locales_dir=loc_dir,
                build_dir=tpath / "build",
                dist_dir=tpath / "dist",
                allow_incomplete=True,
                opf_only=True,
            )
            self.assertTrue(opf_p.is_file())
            self.assertEqual(len(grp), 1)

            # Translating a Hades entry WITHOUT hades_note fails validation!
            es_doc["entries"][hades_id]["summary"] = "Resumen sin nota Hades."
            errs_missing_hades = validate_data.validate_locale_data(
                full_cat, es_doc, allow_incomplete=True
            )
            self.assertTrue(any("hades_note: required" in e for e in errs_missing_hades))

            # Populating hades_note while summary is empty also fails validation!
            es_doc["entries"][hades_id]["summary"] = ""
            es_doc["entries"][hades_id]["hades_note"] = "Nota huérfana."
            errs_orphan = validate_data.validate_locale_data(
                full_cat, es_doc, allow_incomplete=True
            )
            self.assertTrue(any("while summary is still empty" in e for e in errs_orphan))

    def test_bootstrap_mixed_case_bcp47_subtag_sparql_normalization(self) -> None:
        full_cat = validate_data.load_json(validate_data.DEFAULT_CATALOG_PATH)
        zeus_qid = next(e["wikidata_id"] for e in full_cat["entries"] if e["id"] == "zeus")
        zeus_uri = f"http://www.wikidata.org/entity/{zeus_qid}"
        seen_queries: list[str] = []

        def fake_sparql(query: str, **_: object) -> list[dict[str, dict[str, str]]]:
            seen_queries.append(query)
            self.assertNotIn('"pt-BR"', query)
            self.assertIn('"pt-br"', query)
            self.assertIn('"pt"', query)
            if f"wd:{zeus_qid}" not in query:
                return []
            if "skos:altLabel" in query:
                # Base 'pt' label arrives BEFORE 'pt-br' to verify order-independent precedence.
                return [
                    {
                        "item": {"value": zeus_uri},
                        "lLang": {"value": "pt"},
                        "term": {"value": "Zeus Lusitano"},
                        "kind": {"value": "label"},
                    },
                    {
                        "item": {"value": zeus_uri},
                        "lLang": {"value": "pt-br"},
                        "term": {"value": "Zeus"},
                        "kind": {"value": "label"},
                    },
                    {
                        "item": {"value": zeus_uri},
                        "lLang": {"value": "pt-br"},
                        "term": {"value": "Rei do Olimpo"},
                        "kind": {"value": "alt"},
                    },
                    {
                        "item": {"value": zeus_uri},
                        "lLang": {"value": "pt"},
                        "term": {"value": "Júpiter"},
                        "kind": {"value": "alt"},
                    },
                ]
            if "wdt:P22" in query:
                # Father Q44204 has both @pt ('Crono') and @pt-br ('Cronos'); mother Q108419 has @pt only.
                return [
                    {
                        "item": {"value": zeus_uri},
                        "parent": {"value": "http://www.wikidata.org/entity/Q44204"},
                        "pLang": {"value": "pt"},
                        "parentLabel": {"value": "Crono"},
                    },
                    {
                        "item": {"value": zeus_uri},
                        "parent": {"value": "http://www.wikidata.org/entity/Q44204"},
                        "pLang": {"value": "pt-br"},
                        "parentLabel": {"value": "Cronos"},
                    },
                    {
                        "item": {"value": zeus_uri},
                        "parent": {"value": "http://www.wikidata.org/entity/Q108419"},
                        "pLang": {"value": "pt"},
                        "parentLabel": {"value": "Reia"},
                    },
                ]
            return []

        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "pt-BR.json"
            with mock.patch.object(bootstrap_locale, "run_sparql_query", side_effect=fake_sparql):
                written = bootstrap_locale.bootstrap_locale("pt-BR", output_path=out_file)
            self.assertEqual(written, out_file)
            self.assertGreaterEqual(len(seen_queries), 2)

            doc = validate_data.load_json(out_file)
            self.assertEqual(doc["language"], "pt-BR")
            self.assertFalse(doc["complete"])
            self.assertEqual(doc["entries"]["zeus"]["headword"], "Zeus")
            self.assertIn("Rei do Olimpo", doc["entries"]["zeus"]["aliases"])
            self.assertIn("Júpiter", doc["entries"]["zeus"]["aliases"])
            self.assertEqual(doc["entries"]["zeus"]["lineage"], "Cronos, Reia")
            self.assertEqual(
                validate_data.validate_locale_data(
                    full_cat, doc, locale_name="pt-BR.json", allow_incomplete=True
                ),
                [],
            )


class TestBuilderInflectionsXmlAndAssets(unittest.TestCase):
    def test_intra_entry_preservation_vs_inter_entry_eviction_and_utf16_cap(self) -> None:
        base_meta = validate_data.load_json(validate_data.DEFAULT_LOCALES_DIR / "fr.json")["metadata"]
        cat_entries = [
            {"id": "oedipus", "wikidata_id": "Q130890", "category": "hero", "sources": ["thesee"]},
            {"id": "ino", "wikidata_id": "Q223694", "category": "deity", "sources": ["ulysse"]},
            {"id": "deino", "wikidata_id": "Q1183349", "category": "creature", "sources": ["hermes"]},
            {"id": "longname", "wikidata_id": "Q999999", "category": "mortal", "sources": ["hermes"]},
        ]
        long_hw = "A" * 126  # Valid (126 <= 127), but "qu'" + 126 = 129 (> 127)
        loc_fr = {
            "language": "fr",
            "complete": True,
            "metadata": base_meta,
            "entries": {
                "oedipus": {
                    "headword": "Œdipe",
                    "aliases": [],
                    "epithet": "Roi",
                    "lineage": "",
                    "summary": "Roi de Thèbes & d'Œdipe <test>.",
                    "hades_note": "",
                },
                "ino": {
                    "headword": "Ino",
                    "aliases": ["Leucothée"],
                    "epithet": "Déesse marine",
                    "lineage": "",
                    "summary": "Fille de Cadmos.",
                    "hades_note": "",
                },
                "deino": {
                    "headword": "Dino",
                    "aliases": [],
                    "epithet": "Grée",
                    "lineage": "",
                    "summary": "L'une des trois Grées.",
                    "hades_note": "",
                },
                "longname": {
                    "headword": long_hw,
                    "aliases": [],
                    "epithet": "Test",
                    "lineage": "",
                    "summary": "Entrée longue.",
                    "hades_note": "",
                },
            },
        }
        warnings: list[str] = []
        grouped = build_dict.group_and_expand_entries(cat_entries, loc_fr, warnings_out=warnings)
        by_hw = {g.headword: g for g in grouped}

        # Intra-entry: Oedipe, d'Œdipe, d’Œdipe, d'Oedipe, d’Oedipe all preserved!
        oed_iforms = set(by_hw["Œdipe"].iforms)
        for expected in ("Oedipe", "d'Œdipe", "d’Œdipe", "d'Oedipe", "d’Oedipe"):
            self.assertIn(expected, oed_iforms)

        # Inter-entry: d'Ino and d’Ino evicted because Dino is a distinct entry!
        ino_iforms = set(by_hw["Ino"].iforms)
        self.assertNotIn("d'Ino", ino_iforms)
        self.assertNotIn("d’Ino", ino_iforms)
        self.assertIn("l'Ino", ino_iforms)
        self.assertTrue(any("d'Ino" in w for w in warnings))

        # Post-expansion UTF-16 cap: 129-unit "qu'AAA..." dropped, 128-unit "d'AAA..." dropped!
        for g in grouped:
            for iform in g.iforms:
                self.assertLessEqual(validate_data.utf16_units(iform), 127)

        # Strict ElementTree parsing & XML escaping & no class= attributes
        xhtml = build_dict.render_xhtml(loc_fr, grouped)
        root = ET.fromstring(xhtml.encode("utf-8"))
        self.assertEqual(root.tag, "{http://www.w3.org/1999/xhtml}html")
        self.assertNotIn("class=", xhtml)
        self.assertIn("&amp; d&#x27;Œdipe &lt;test&gt;.", xhtml)

        # English -s possessives preserved intra-entry
        loc_en = {
            "language": "en",
            "complete": True,
            "metadata": base_meta,
            "entries": {
                "oedipus": {
                    "headword": "Hermes",
                    "aliases": ["Ulysses"],
                    "epithet": "Messenger",
                    "lineage": "",
                    "summary": "God of travellers.",
                    "hades_note": "",
                }
            },
        }
        grp_en = build_dict.group_and_expand_entries([cat_entries[0]], loc_en)
        en_iforms = set(grp_en[0].iforms)
        for expected_en in ("Hermes'", "Hermes’", "Hermes's", "Hermes’s", "Ulysses'", "Ulysses's"):
            self.assertIn(expected_en, en_iforms)

    def test_asymmetric_homonym_merging_fr_vs_en(self) -> None:
        cat = validate_data.load_json(validate_data.DEFAULT_CATALOG_PATH)
        fr = validate_data.load_json(validate_data.DEFAULT_LOCALES_DIR / "fr.json")
        en = validate_data.load_json(validate_data.DEFAULT_LOCALES_DIR / "en.json")

        grp_fr = build_dict.group_and_expand_entries(cat["entries"], fr)
        grp_en = build_dict.group_and_expand_entries(cat["entries"], en)

        fr_by_hw = {g.headword: g for g in grp_fr}
        en_by_hw = {g.headword: g for g in grp_en}

        # Hippolyte merged in FR (2 senses), separate Hippolyta & Hippolytus in EN!
        self.assertEqual(len(fr_by_hw["Hippolyte"].senses), 2)
        self.assertIn("Hippolyta", en_by_hw)
        self.assertIn("Hippolytus", en_by_hw)
        self.assertEqual(len(en_by_hw["Hippolyta"].senses), 1)
        self.assertEqual(len(en_by_hw["Hippolytus"].senses), 1)

        # Ajax, Talos, Nausithous, Menoeceus, and Mount Ida merged in BOTH FR and EN!
        self.assertEqual(len(fr_by_hw["Ajax"].senses), 2)
        self.assertEqual(len(en_by_hw["Ajax"].senses), 2)
        self.assertEqual(len(fr_by_hw["Talos"].senses), 2)
        self.assertEqual(len(en_by_hw["Talos"].senses), 2)
        self.assertEqual(len(fr_by_hw["Nausithoos"].senses), 2)
        self.assertEqual(len(en_by_hw["Nausithous"].senses), 2)
        self.assertEqual(len(fr_by_hw["Ménécée"].senses), 2)
        self.assertEqual(len(en_by_hw["Menoeceus"].senses), 2)
        self.assertEqual(len(fr_by_hw["Ida"].senses), 2)
        self.assertEqual(len(en_by_hw["Mount Ida"].senses), 2)

        # Asymmetric place homonyms: Argos (3 FR / 2 EN), Taygète (2 FR / distinct EN), Megara (distinct FR / 2 EN).
        self.assertEqual(len(fr_by_hw["Argos"].senses), 3)
        self.assertEqual(len(en_by_hw["Argos"].senses), 2)
        self.assertEqual(len(fr_by_hw["Taygète"].senses), 2)
        self.assertEqual(len(en_by_hw["Taygete"].senses), 1)
        self.assertEqual(len(en_by_hw["Mount Taygetus"].senses), 1)
        self.assertEqual(len(fr_by_hw["Mégara"].senses), 1)
        self.assertEqual(len(fr_by_hw["Mégare"].senses), 1)
        self.assertEqual(len(en_by_hw["Megara"].senses), 2)

    def test_render_map_gif_determinism_frames_and_pin(self) -> None:
        self.assertEqual(render_map.choose_map_frame(38.48, 22.50)[0], "aegean")
        self.assertEqual(render_map.choose_map_frame(37.57, 14.27)[0], "mediterranean")
        self.assertEqual(render_map.choose_map_frame(42.27, 42.00)[0], "mediterranean")

        self.assertEqual((render_map.MAP_WIDTH, render_map.MAP_HEIGHT), (720, 480))
        self.assertEqual(build_dict.parse_map_size("720x480"), (720, 480))
        self.assertEqual(build_dict.parse_map_size("480X320"), (480, 320))
        with self.assertRaises(ValueError):
            build_dict.parse_map_size("invalid")
        with self.assertRaises(ValueError):
            build_dict.parse_map_size("2000x1500")
        with self.assertRaises(ValueError):
            build_dict.parse_map_size("160x768")
        with self.assertRaises(ValueError):
            build_dict.parse_map_size("1024x120")

        # Defensive encode_grayscale_gif edge cases (bad dims, 1x1, non-palette gray mapping).
        with self.assertRaises(ValueError):
            render_map.encode_grayscale_gif(bytearray(), 0, 0)
        with self.assertRaises(ValueError):
            render_map.encode_grayscale_gif(bytearray([0, 0]), -1, -2)
        one_px = render_map.encode_grayscale_gif(bytearray([123]), 1, 1)
        self.assertEqual(render_map.decode_grayscale_gif(one_px)[:2], (1, 1))

        # Every catalog place pin stays strictly inside the canvas across accepted aspect ratios (1:1 to 2:1).
        catalog = validate_data.load_json(validate_data.DEFAULT_CATALOG_PATH)
        places = [e for e in catalog["entries"] if e["category"] == "place"]
        for w_chk, h_chk in ((720, 480), (480, 480), (800, 400)):
            for pl in places:
                lat, lon = pl["coords"]
                _, fr_chk = render_map.choose_map_frame(lat, lon, width=w_chk, height=h_chk)
                px_chk, py_chk = render_map.project_point(lat, lon, fr_chk, width=w_chk, height=h_chk)
                self.assertTrue(
                    0 <= px_chk < w_chk and 0 <= py_chk < h_chk,
                    msg=f"{pl['id']} projected out of bounds ({px_chk:.1f}, {py_chk:.1f}) for {w_chk}x{h_chk}",
                )

        gif1 = render_map.render_place_map_gif(38.48, 22.50, lang="fr")
        gif2 = render_map.render_place_map_gif(38.48, 22.50, lang="fr")
        self.assertEqual(gif1, gif2)
        self.assertTrue(gif1.startswith(b"GIF89a"))
        self.assertTrue(gif1.endswith(b"\x3B"))

        # Verify Logical Screen Descriptor dimensions & lossless LZW round-trip pin pixel.
        w, h = struct.unpack_from("<HH", gif1, 6)
        self.assertEqual((w, h), (720, 480))
        dw, dh, pixels = render_map.decode_grayscale_gif(gif1)
        self.assertEqual((dw, dh), (720, 480))
        self.assertEqual(len(pixels), w * h)

        _, frame = render_map.choose_map_frame(38.48, 22.50, width=w, height=h)
        px, py = render_map.project_point(38.48, 22.50, frame, width=w, height=h)
        px_i, py_i = int(round(px)), int(round(py))
        self.assertEqual(pixels[py_i * w + px_i], render_map.COLOR_PIN)

        # Custom resolution rendering also produces valid GIF89a with exact target pin.
        small_gif = render_map.render_place_map_gif(37.57, 14.27, lang="en", width=360, height=240)
        sw, sh, spixels = render_map.decode_grayscale_gif(small_gif)
        self.assertEqual((sw, sh), (360, 240))
        _, sframe = render_map.choose_map_frame(37.57, 14.27, width=360, height=240)
        spx, spy = render_map.project_point(37.57, 14.27, sframe, width=360, height=240)
        self.assertEqual(spixels[int(round(spy)) * sw + int(round(spx))], render_map.COLOR_PIN)

    def test_map_manifest_xhtml_and_no_maps_toggle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            build_dir = tpath / "build"
            dist_dir = tpath / "dist"
            opf_path, _, grouped, _ = build_dict.build_language_dictionary(
                "fr",
                build_dir=build_dir,
                dist_dir=dist_dir,
                opf_only=True,
                include_maps=True,
            )
            maps_dir = build_dir / "fr" / "maps"
            expected_maps = sum(1 for g in grouped for s in g.senses if s.category == "place")
            self.assertEqual(len(list(maps_dir.glob("*.gif"))), expected_maps)
            opf_text = opf_path.read_text(encoding="utf-8")
            xhtml_text = (build_dir / "fr" / "entries.xhtml").read_text(encoding="utf-8")
            self.assertEqual(opf_text.count('media-type="image/gif"'), expected_maps)
            self.assertIn('href="maps/delphi.gif"', opf_text)
            self.assertIn('<img src="maps/delphi.gif" alt="Delphes"/>', xhtml_text)
            self.assertNotIn('width="', xhtml_text)
            self.assertNotIn('height="', xhtml_text)
            self.assertIn("<b>Localisation :</b>", xhtml_text)

            # Pre-seed stale .png file to confirm stale cleanup removes both .png and .gif files.
            (maps_dir / "stale_legacy.png").write_bytes(b"stale")
            # Rebuild in-place with include_maps=False: stale GIFs/PNGs cleaned & zero <img> emitted.
            opf_path2, _, _, _ = build_dict.build_language_dictionary(
                "fr",
                build_dir=build_dir,
                dist_dir=dist_dir,
                opf_only=True,
                include_maps=False,
            )
            self.assertEqual(list(maps_dir.glob("*")), [])
            self.assertEqual(opf_path2.read_text(encoding="utf-8").count('media-type="image/gif"'), 0)
            xhtml_no_maps = (build_dir / "fr" / "entries.xhtml").read_text(encoding="utf-8")
            self.assertNotIn("<img ", xhtml_no_maps)
            self.assertIn("<b>Localisation :</b>", xhtml_no_maps)

    def test_kindling_assets_and_atomic_hash_mismatch_cleanup(self) -> None:
        expected_platforms = {
            ("linux", "x86_64"),
            ("darwin", "arm64"),
            ("darwin", "x86_64"),
            ("win32", "x86_64"),
        }
        self.assertEqual(set(build_dict.KINDLING_ASSETS.keys()), expected_platforms)
        hex64 = re.compile(r"^[0-9a-f]{64}$")
        for plat, (name, digest) in build_dict.KINDLING_ASSETS.items():
            self.assertTrue(name.startswith("kindling-cli-"), msg=str(plat))
            self.assertRegex(digest, hex64)

        self.assertEqual(build_dict.normalize_platform("linux", "AMD64"), ("linux", "x86_64"))
        self.assertEqual(build_dict.normalize_platform("darwin", "aarch64"), ("darwin", "arm64"))

        # Simulate hash mismatch against local file:// URL and assert temp cleanup
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            fake_src = tpath / "fake_bin"
            fake_src.write_bytes(b"corrupted binary payload")
            dest = tpath / "out" / "kindling-cli"
            wrong_sha = hashlib.sha256(b"different").hexdigest()
            with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
                build_dict.download_and_verify_binary(
                    fake_src.as_uri(),
                    wrong_sha,
                    dest,
                    max_attempts=1,
                )
            self.assertFalse(dest.exists())
            leftovers = list(dest.parent.iterdir())
            self.assertEqual(leftovers, [])

            # Invalid KINDLING_BIN override is rejected cleanly
            old_env = build_dict.os.environ.get("KINDLING_BIN")
            try:
                build_dict.os.environ["KINDLING_BIN"] = str(tpath / "missing_bin")
                with self.assertRaisesRegex(RuntimeError, "KINDLING_BIN"):
                    build_dict.ensure_kindling_binary(cache_dir=tpath)
            finally:
                if old_env is None:
                    build_dict.os.environ.pop("KINDLING_BIN", None)
                else:
                    build_dict.os.environ["KINDLING_BIN"] = old_env

        # Zero-length INDX entry span in dump is rejected
        bad_dump = 'indx[3].entries[0] = { label = "Zeus", label_bytes = 0x01, control = 0x03, tag[1] = [100], tag[2] = [0] }\n'
        with self.assertRaisesRegex(RuntimeError, "Zero-length INDX entry span"):
            build_dict.parse_kindling_dump_indx(bad_dump)

    def test_atomic_mobi_staging_cleans_up_on_post_build_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            build_dir = tpath / "build"
            dist_dir = tpath / "dist"
            fake_bin = tpath / "fake-kindling"

            def run_with_self_check_warning(
                _bin: Path, args: list[str], **_: object
            ) -> subprocess.CompletedProcess[str]:
                if args[0] == "build":
                    out_file = Path(args[args.index("-o") + 1])
                    out_file.write_bytes(b"UNVERIFIED_PARTIAL_MOBI")
                    return subprocess.CompletedProcess(
                        args=args,
                        returncode=0,
                        stdout="Warning: self-check failed\nMOBI check: 16 P0 checks passed, 0 P1 warnings\n",
                        stderr="",
                    )
                raise AssertionError(f"Unexpected subcommand: {args}")

            # 1. Fresh dist_dir: neither final .mobi nor any .tmp file remains on diagnostic failure.
            with mock.patch.object(
                build_dict, "_run_kindling", side_effect=run_with_self_check_warning
            ):
                with self.assertRaisesRegex(RuntimeError, "self-check"):
                    build_dict.build_language_dictionary(
                        "fr",
                        build_dir=build_dir,
                        dist_dir=dist_dir,
                        kindling_bin=fake_bin,
                    )
            self.assertEqual(list(dist_dir.iterdir()), [])

            # 2. Pre-existing .mobi in dist_dir: preserved intact and no .tmp left when dump check fails.
            existing_mobi = dist_dir / "greek-mythology-fr.mobi"
            existing_mobi.write_bytes(b"PREVIOUS_VALID_MOBI")

            def run_with_incomplete_dump(
                _bin: Path, args: list[str], **_: object
            ) -> subprocess.CompletedProcess[str]:
                if args[0] == "build":
                    out_file = Path(args[args.index("-o") + 1])
                    out_file.write_bytes(b"CORRUPTED_NEW_BUILD")
                    return subprocess.CompletedProcess(
                        args=args,
                        returncode=0,
                        stdout="MOBI check: 16 P0 checks passed, 0 P1 warnings\n",
                        stderr="",
                    )
                if args[0] == "validate":
                    return subprocess.CompletedProcess(args=args, returncode=0, stdout="OK\n", stderr="")
                if args[0] == "dump":
                    return subprocess.CompletedProcess(
                        args=args,
                        returncode=0,
                        stdout='indx[0].entries[0] = { label = "Zeus", label_bytes = 0x01, control = 0x03, tag[1] = [100], tag[2] = [10] }\n',
                        stderr="",
                    )
                raise AssertionError(f"Unexpected subcommand: {args}")

            with mock.patch.object(
                build_dict, "_run_kindling", side_effect=run_with_incomplete_dump
            ):
                with self.assertRaisesRegex(RuntimeError, "INDX distinct target text_pos count"):
                    build_dict.build_language_dictionary(
                        "fr",
                        build_dir=build_dir,
                        dist_dir=dist_dir,
                        kindling_bin=fake_bin,
                    )
            self.assertEqual(list(dist_dir.iterdir()), [existing_mobi])
            self.assertEqual(existing_mobi.read_bytes(), b"PREVIOUS_VALID_MOBI")

    def test_github_workflow_contract_without_pyyaml(self) -> None:
        wf_path = REPO_ROOT / ".github" / "workflows" / "build.yml"
        self.assertTrue(wf_path.is_file())
        content = wf_path.read_text(encoding="utf-8")

        self.assertIn("branches: [main]", content)
        self.assertIn("tags: ['v*']", content)
        self.assertIn("permissions:\n  contents: read", content)
        self.assertIn("uses: actions/checkout@v7", content)
        self.assertIn("uses: actions/setup-python@v7", content)
        self.assertIn("uses: actions/cache@v6", content)
        self.assertIn("uses: actions/upload-artifact@v7", content)
        self.assertIn("name: kindle-dictionaries", content)
        self.assertIn("needs: build-and-test", content)
        self.assertIn("if: startsWith(github.ref, 'refs/tags/v')", content)
        self.assertIn("permissions:\n      contents: write", content)
        self.assertIn("uses: actions/download-artifact@v8", content)
        self.assertNotIn("@v4", content)
        self.assertNotIn("@v5", content)
        self.assertIn("path: dist", content)
        self.assertIn("GH_TOKEN: ${{ github.token }}", content)
        self.assertIn("GH_REPO: ${{ github.repository }}", content)
        self.assertIn('if gh release view "$GITHUB_REF_NAME"', content)
        self.assertIn("--clobber", content)
        self.assertIn("else", content)
        self.assertIn('gh release create "$GITHUB_REF_NAME"', content)
        self.assertNotIn("&& gh release upload", content)


class TestEndToEndMobiBuildAndLookup(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.kindling_bin = build_dict.ensure_kindling_binary()
        tmp_dir = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp_dir.cleanup)
        tmp_root = Path(tmp_dir.name)
        build_dir = tmp_root / "build"
        dist_dir = tmp_root / "dist"
        _, fr_mobi, _, _ = build_dict.build_language_dictionary(
            "fr",
            build_dir=build_dir,
            dist_dir=dist_dir,
            kindling_bin=cls.kindling_bin,
        )
        _, en_mobi, _, _ = build_dict.build_language_dictionary(
            "en",
            build_dir=build_dir,
            dist_dir=dist_dir,
            kindling_bin=cls.kindling_bin,
        )
        assert fr_mobi is not None and en_mobi is not None
        cls.fr_mobi = fr_mobi
        cls.en_mobi = en_mobi

    def assertLookupResolves(self, mobi: Path, word: str) -> int:
        rc, out, pos = run_lookup(self.kindling_bin, mobi, word)
        self.assertEqual(rc, 0, msg=f"Lookup failed for {word!r}: {out}")
        self.assertIsNotNone(pos, msg=f"No text_pos parsed for {word!r}: {out}")
        assert pos is not None
        return pos

    def assertSameLookupTarget(self, mobi: Path, canonical: str, *variants: str) -> None:
        canon_pos = self.assertLookupResolves(mobi, canonical)
        for var in variants:
            var_pos = self.assertLookupResolves(mobi, var)
            self.assertEqual(
                var_pos,
                canon_pos,
                msg=f"{var!r} resolved to text_pos {var_pos} != {canonical!r} text_pos {canon_pos}",
            )

    def test_french_mobi_lookups(self) -> None:
        self.assertSameLookupTarget(
            self.fr_mobi, "Hermès", "d'Hermès", "d’Hermès", "Hermes", "Mercure"
        )
        self.assertSameLookupTarget(
            self.fr_mobi, "Thésée", "Thesee"
        )
        self.assertSameLookupTarget(
            self.fr_mobi, "Œdipe", "Oedipe", "d'Œdipe", "d’Œdipe", "d'Oedipe"
        )
        self.assertSameLookupTarget(
            self.fr_mobi, "Artémis", "d'Artémis", "l'Artémis", "Diane"
        )
        self.assertSameLookupTarget(
            self.fr_mobi, "Héraclès", "Hercule", "d'Hercule", "d'Héraclès"
        )
        self.assertSameLookupTarget(
            self.fr_mobi, "Ulysse", "qu'Ulysse", "d'Ulysse", "Odysseus"
        )
        self.assertSameLookupTarget(
            self.fr_mobi, "Olympe", "l'Olympe", "l’Olympe", "Mont Olympe"
        )
        self.assertSameLookupTarget(
            self.fr_mobi, "Mélinoé", "Melinoe"
        )
        self.assertSameLookupTarget(
            self.fr_mobi, "Hécate", "d'Hécate"
        )
        self.assertSameLookupTarget(
            self.fr_mobi, "Minotaure", "Astérion", "Astérios"
        )
        self.assertSameLookupTarget(
            self.fr_mobi, "Ajax", "Ajax le Grand", "Ajax le Petit"
        )
        self.assertLookupResolves(self.fr_mobi, "Hippolyte")

        # Phase 1 Theseus characters, peoples, elisions & merged homonyms
        self.assertSameLookupTarget(self.fr_mobi, "Pholos", "Pholus")
        self.assertLookupResolves(self.fr_mobi, "Connidas")
        self.assertSameLookupTarget(self.fr_mobi, "Erginos", "d'Erginos", "Erginus")
        self.assertSameLookupTarget(self.fr_mobi, "Minyens", "Minyen")
        self.assertSameLookupTarget(self.fr_mobi, "Pythie", "Oracle de Delphes")
        self.assertSameLookupTarget(self.fr_mobi, "Augias", "d'Augias")
        self.assertSameLookupTarget(self.fr_mobi, "Abdéros", "d'Abdéros", "Abderus")
        self.assertSameLookupTarget(self.fr_mobi, "Hécalé", "d'Hécalé", "Hecale")
        self.assertSameLookupTarget(self.fr_mobi, "Androgée", "d'Androgée", "Androgeus")
        self.assertSameLookupTarget(self.fr_mobi, "Nausithoos", "Nausithous")
        self.assertSameLookupTarget(self.fr_mobi, "Talos", "Perdix", "Géant de bronze")
        self.assertSameLookupTarget(self.fr_mobi, "Léipéphilé", "Leipephile")
        self.assertSameLookupTarget(self.fr_mobi, "Cocalos", "Cocalus")
        self.assertSameLookupTarget(self.fr_mobi, "Ménécée", "Menoeceus")
        self.assertSameLookupTarget(self.fr_mobi, "Hémon", "d'Hémon", "Haemon")
        self.assertSameLookupTarget(self.fr_mobi, "Naubolos", "Naubolus")
        self.assertSameLookupTarget(self.fr_mobi, "Périboée", "Periboea", "Péribée")
        self.assertSameLookupTarget(self.fr_mobi, "Polybe", "Polybus")
        self.assertSameLookupTarget(self.fr_mobi, "Adraste", "d'Adraste", "Adrastus")

        # Phase 1 geographic places (requested + anticipated classical atlas)
        self.assertSameLookupTarget(self.fr_mobi, "Delphes", "Delphi")
        self.assertSameLookupTarget(self.fr_mobi, "Thèbes", "Thebes")
        self.assertSameLookupTarget(self.fr_mobi, "Mycènes", "Mycenae")
        self.assertSameLookupTarget(self.fr_mobi, "Érymanthe", "d'Érymanthe", "Mont Érymanthe")
        self.assertSameLookupTarget(self.fr_mobi, "Cérynie", "Mont Cérynie")
        self.assertSameLookupTarget(self.fr_mobi, "Stymphale", "Lac Stymphale")
        self.assertLookupResolves(self.fr_mobi, "Thrace")
        self.assertSameLookupTarget(self.fr_mobi, "Trézène", "Troezen")
        self.assertSameLookupTarget(self.fr_mobi, "Athènes", "d'Athènes", "Acropole")
        self.assertSameLookupTarget(self.fr_mobi, "Épidaure", "d'Épidaure", "Epidaurus")
        self.assertSameLookupTarget(self.fr_mobi, "Crommyon", "Krommyon")
        self.assertLookupResolves(self.fr_mobi, "Marathon")
        self.assertLookupResolves(self.fr_mobi, "Naxos")
        self.assertSameLookupTarget(self.fr_mobi, "Délos", "Delos", "Ortygie")
        self.assertSameLookupTarget(self.fr_mobi, "Corinthe", "Isthme de Corinthe")
        self.assertSameLookupTarget(self.fr_mobi, "Phicion", "Mont Phicion", "Phikion")
        self.assertSameLookupTarget(self.fr_mobi, "Argos", "Argos Panoptès", "Cité d'Argos")
        self.assertSameLookupTarget(self.fr_mobi, "Sparte", "Lacédémone")
        self.assertSameLookupTarget(self.fr_mobi, "Crète", "Crete")
        self.assertSameLookupTarget(self.fr_mobi, "Cnossos", "Knossos")
        self.assertSameLookupTarget(self.fr_mobi, "Ithaque", "d'Ithaque", "Ithaca")
        self.assertSameLookupTarget(self.fr_mobi, "Troie", "Ilion", "Troade")
        self.assertSameLookupTarget(self.fr_mobi, "Ida", "Mont Ida", "d'Ida")
        self.assertSameLookupTarget(self.fr_mobi, "Taygète", "Mont Taygète")
        self.assertSameLookupTarget(self.fr_mobi, "Sicile", "Trinacrie")
        self.assertSameLookupTarget(self.fr_mobi, "Colchide", "Colchis")
        self.assertSameLookupTarget(self.fr_mobi, "Tauride", "Chersonèse Taurique")
        self.assertSameLookupTarget(self.fr_mobi, "Caucase", "Monts du Caucase")

        # Distinct entries must NOT collide onto the same text_pos!
        megara_person_pos = self.assertLookupResolves(self.fr_mobi, "Mégara")
        megara_city_pos = self.assertLookupResolves(self.fr_mobi, "Mégare")
        self.assertNotEqual(megara_person_pos, megara_city_pos)
        dino_pos = self.assertLookupResolves(self.fr_mobi, "Dino")
        ino_pos = self.assertLookupResolves(self.fr_mobi, "Ino")
        self.assertNotEqual(dino_pos, ino_pos)

        cronos_pos = self.assertLookupResolves(self.fr_mobi, "Cronos")
        chronos_pos = self.assertLookupResolves(self.fr_mobi, "Chronos")
        self.assertNotEqual(cronos_pos, chronos_pos)

        # Lookup miss returns non-zero
        rc, _, pos = run_lookup(self.kindling_bin, self.fr_mobi, "ZzzMotInexistantXyz")
        self.assertNotEqual(rc, 0)
        self.assertIsNone(pos)

    def test_english_mobi_lookups(self) -> None:
        self.assertSameLookupTarget(
            self.en_mobi, "Hermes", "Hermes'", "Hermes’", "Hermes's", "Mercury"
        )
        self.assertSameLookupTarget(
            self.en_mobi, "Odysseus", "Odysseus'", "Ulysses", "Ulysses's"
        )
        self.assertSameLookupTarget(
            self.en_mobi, "Theseus", "Theseus'", "Theseus's"
        )
        self.assertSameLookupTarget(
            self.en_mobi, "Oedipus", "Oedipus'", "Oedipus's"
        )
        self.assertSameLookupTarget(
            self.en_mobi, "Heracles", "Heracles'", "Hercules", "Hercules'"
        )
        self.assertSameLookupTarget(
            self.en_mobi, "Melinoë", "Melinoe", "Melinoë's"
        )
        self.assertSameLookupTarget(
            self.en_mobi, "Hecate", "Hecate's"
        )
        self.assertSameLookupTarget(
            self.en_mobi, "Minotaur", "Asterion", "Asterius"
        )
        self.assertSameLookupTarget(
            self.en_mobi, "Ajax", "Ajax the Great", "Ajax the Lesser"
        )

        # Phase 1 characters & geographic places in English
        self.assertSameLookupTarget(self.en_mobi, "Connidas", "Connidas'")
        self.assertSameLookupTarget(self.en_mobi, "Pholus", "Pholus'")
        self.assertSameLookupTarget(self.en_mobi, "Pythia", "Oracle of Delphi")
        self.assertSameLookupTarget(self.en_mobi, "Androgeus", "Androgeus'")
        self.assertSameLookupTarget(self.en_mobi, "Nausithous", "Nausithous'")
        self.assertSameLookupTarget(self.en_mobi, "Talos", "Perdix", "Bronze Giant")
        self.assertSameLookupTarget(self.en_mobi, "Periboea", "Periboea's")
        self.assertSameLookupTarget(self.en_mobi, "Polybus", "Polybus'")
        self.assertSameLookupTarget(self.en_mobi, "Adrastus", "Adrastus'")
        self.assertSameLookupTarget(self.en_mobi, "Delphi", "Delphi's")
        self.assertSameLookupTarget(self.en_mobi, "Thebes", "Thebes'", "Seven-Gated Thebes")
        self.assertSameLookupTarget(self.en_mobi, "Mycenae", "Mycenae's")
        self.assertSameLookupTarget(self.en_mobi, "Mount Erymanthus", "Erymanthus")
        self.assertSameLookupTarget(self.en_mobi, "Ceryneia", "Keryneia")
        self.assertSameLookupTarget(self.en_mobi, "Stymphalus", "Lake Stymphalia")
        self.assertSameLookupTarget(self.en_mobi, "Troezen", "Troezen's")
        self.assertSameLookupTarget(self.en_mobi, "Athens", "Athens'", "Acropolis")
        self.assertSameLookupTarget(self.en_mobi, "Epidaurus", "Epidaurus'")
        self.assertSameLookupTarget(self.en_mobi, "Crommyon", "Krommyon")
        self.assertSameLookupTarget(self.en_mobi, "Delos", "Ortygia")
        self.assertSameLookupTarget(self.en_mobi, "Corinth", "Corinth's")
        self.assertSameLookupTarget(self.en_mobi, "Mount Phikion", "Phikion")
        self.assertSameLookupTarget(self.en_mobi, "Argos", "City of Argos", "Argos the Dog")
        self.assertSameLookupTarget(self.en_mobi, "Sparta", "Lacedaemon")
        self.assertSameLookupTarget(self.en_mobi, "Crete", "Crete's")
        self.assertSameLookupTarget(self.en_mobi, "Ithaca", "Ithaca's")
        self.assertSameLookupTarget(self.en_mobi, "Troy", "Ilium", "Troad")
        self.assertSameLookupTarget(self.en_mobi, "Mount Ida", "Ida", "Mount Ida of Troy")
        self.assertSameLookupTarget(self.en_mobi, "Megara", "Princess of Thebes", "City of Megara")
        self.assertSameLookupTarget(self.en_mobi, "Sicily", "Thrinacia")
        self.assertSameLookupTarget(self.en_mobi, "Colchis", "Colchis'")
        self.assertSameLookupTarget(self.en_mobi, "Tauris", "Tauria")

        # Hippolyta/Hippolytus and Taygete/Mount Taygetus remain distinct in English!
        hippolyta_pos = self.assertLookupResolves(self.en_mobi, "Hippolyta")
        hippolytus_pos = self.assertLookupResolves(self.en_mobi, "Hippolytus")
        self.assertNotEqual(hippolyta_pos, hippolytus_pos)

        taygete_pos = self.assertLookupResolves(self.en_mobi, "Taygete")
        taygetus_pos = self.assertLookupResolves(self.en_mobi, "Mount Taygetus")
        self.assertNotEqual(taygete_pos, taygetus_pos)

        deino_pos = self.assertLookupResolves(self.en_mobi, "Deino")
        ino_pos = self.assertLookupResolves(self.en_mobi, "Ino")
        self.assertNotEqual(deino_pos, ino_pos)

    def test_end_to_end_no_maps_mobi_builds_with_zero_gif_records(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            _, mobi_no_maps, _, _ = build_dict.build_language_dictionary(
                "fr",
                build_dir=tpath / "build",
                dist_dir=tpath / "dist",
                include_maps=False,
                kindling_bin=self.kindling_bin,
            )
            assert mobi_no_maps is not None
            self.assertLookupResolves(mobi_no_maps, "Delphes")
            self.assertLess(mobi_no_maps.stat().st_size, self.fr_mobi.stat().st_size)


if __name__ == "__main__":
    unittest.main()
