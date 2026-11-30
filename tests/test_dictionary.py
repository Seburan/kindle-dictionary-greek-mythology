#!/usr/bin/env python3
"""Offline unit and end-to-end MOBI lookup tests for kindle-dictionary-greek-mythology."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import re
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
        self.assertGreaterEqual(count, validate_data.MIN_CATALOG_ENTRIES)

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

        # Ajax merged in BOTH FR and EN!
        self.assertEqual(len(fr_by_hw["Ajax"].senses), 2)
        self.assertEqual(len(en_by_hw["Ajax"].senses), 2)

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

        # Distinct entries must NOT collide onto the same text_pos!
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

        # Hippolyta and Hippolytus remain distinct in English!
        hippolyta_pos = self.assertLookupResolves(self.en_mobi, "Hippolyta")
        hippolytus_pos = self.assertLookupResolves(self.en_mobi, "Hippolytus")
        self.assertNotEqual(hippolyta_pos, hippolytus_pos)

        deino_pos = self.assertLookupResolves(self.en_mobi, "Deino")
        ino_pos = self.assertLookupResolves(self.en_mobi, "Ino")
        self.assertNotEqual(deino_pos, ino_pos)


if __name__ == "__main__":
    unittest.main()
