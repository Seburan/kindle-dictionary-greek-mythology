# Kindle Dictionary — Greek Mythology & Hades I/II (FR & EN)

🌐 **English** | [**Français**](docs/README.fr.md)

Open-source custom **Kindle dictionary** (*Fictionary*, `.mobi` format) designed to identify Greek mythology gods, Titans, heroes, mortals, creatures, and places on the fly while reading on an Amazon Kindle—with factual parallels to Supergiant Games' ***Hades*** and ***Hades II***.

Originally built to accompany readings of Murielle Szac's four-book series (*La mythologie grecque en cent épisodes*: ***Le Feuilleton d'Hermès***, ***Le Feuilleton de Thésée***, ***Le Feuilleton d'Ulysse***, and ***Le Feuilleton d'Artémis***), it works with **any** English or French book on Greek mythology (*The Iliad*, *The Odyssey*, *Mythos*, Percy Jackson, Ovid, etc.).

---

## ✨ Features

* **360+ Greek mythology entries (including 83 real-world geographic places)** spanning primordial deities, Titans, Olympians, the Underworld, *The Iliad*, *The Odyssey*, Cretan/Athenian/Theban cycles, Argonauts, hunters, mythical monsters, ancient cities, sacred mountains, islands, and regions across Murielle Szac's four *Feuilletons*, plus the mythological cast of *Hades* and *Hades II*.
* **Format tailored for the Kindle lookup popup:** fast reading in a clear newcomer-friendly register (suitable for both adults and younger readers), without an infantilizing tone and without needlessly spoiling quest endings:
  * **Category & domain/attributes** (Olympian, Titan, Hero, Mythical Creature, Geographical Place…),
  * **Direct lineage** for characters, or **geographic orientation (`Location:`)** + compact **e-ink locator mini-map** (`720×480 px` lossless 8-color grayscale `GIF89a`, auto-scaled by Kindle for both lookup popups and full-width 300 PPI book view, with automatic Aegean / Eastern Mediterranean framing) for real-world places,
  * **Concise summary** (2 to 3 sentences),
  * **Conditional *"In Hades"* / *"Dans Hadès"* note** whenever the figure or region appears in *Hades* or *Hades II* (role in the House of Hades, the Crossroads, Thessaly, or Olympus, and notable differences from ancient myth).
* **Native Kindle lookup optimizations (EN & FR):**
  * Automatic **English possessives** (`Hermes'`, `Hermes's`, `Odysseus'`, `Achilles'`, `Athens'`),
  * Automatic **French elisions** (`d'Hermès`, `l'Olympe`, `qu'Ulysse`, `d'Artémis`, `d'Épidaure`, supporting both straight `'` and typographic `’` apostrophes),
  * **Ligatures, diacritics, and Greek/Roman aliases** (`Œdipe` / `Oedipe`, `Heracles` / `Hercules`, `Odysseus` / `Ulysses`, `Melinoë` / `Melinoe`, `Minotaur` / `Asterion`, `Troy` / `Ilium`, `Sparta` / `Lacedaemon`),
  * **Numbered multi-sense entries (`1.`, `2.`)** for mythological homonyms (`Ajax`, `Talos`, `Nausithous`, `Menoeceus`, `Mount Ida`, `Argos`; plus `Hippolyte` & `Taygète` in FR, `Megara` in EN).

---

## 📖 Installing on a Kindle (USB Sideload)

> **Important:** Do **not** use wireless *Send to Kindle* (email or app). Amazon converts wireless uploads into ordinary books and strips their contextual lookup index, preventing them from being selected as a popup dictionary.

1. Download **`greek-mythology-en.mobi`** (and/or **`greek-mythology-fr.mobi`**) from the repository's [**Releases**](../../releases) page (or build them locally).
2. Connect your Kindle to your computer using a **USB data cable** *(recent Kindles running firmware ≥ 5.16 use MTP for file transfer on Linux and macOS)*.
3. Open the Kindle's internal storage and copy the `.mobi` file(s) into:
   ```text
   documents/dictionaries/
   ```
   *(If the `dictionaries` subfolder does not exist inside `documents`, create it or place the file directly inside `documents/`.)*
4. Safely eject the Kindle and unplug the USB cable.
5. Open a book (e.g. *The Iliad* or *Le Feuilleton de Thésée*) and **tap and hold** a character name (e.g. `Achilles` or `d'Hermès`):
   * In the bottom-right corner of the lookup popup, tap the **current dictionary name**,
   * Select **Greek Mythology Dictionary (Classics & Hades)** (or **Dictionnaire de la Mythologie Grecque (Feuilletons & Hadès)** for French books).
   * Kindle remembers your preferred dictionary separately per book language (`en` vs `fr`), and you can switch back to the standard language dictionary at any time from the same dropdown (or manage default order in *Settings → Language & Dictionaries → Dictionaries*).

---

## 🛠️ Build & Test Locally

Zero third-party Python packages are required—everything runs on **Python ≥ 3.10 standard library** plus the open-source [**Kindling**](https://github.com/ciscoriordan/kindling) (`kindling-cli` `v0.46.2`, MIT license) compiler, which `scripts/build_dict.py` automatically downloads into `.cache/bin/` and verifies against pinned SHA-256 checksums.

```bash
# 1. Validate catalog.json and all completed locales (FR & EN)
python3 scripts/validate_data.py

# 2. Build dist/greek-mythology-fr.mobi and dist/greek-mythology-en.mobi (supports --map-size WxH or --no-maps)
python3 scripts/build_dict.py --lang all

# 3. Run the offline unit & end-to-end lookup simulation test suite
python3 -m unittest discover -s tests -v
```

Optional maintainer checks (requires internet access):

```bash
# Verify every Wikidata QID in data/catalog.json against disambiguation/homonym poisoning
python3 scripts/bootstrap_locale.py --verify-catalog

# Verify all 4 pinned Linux/macOS/Windows kindling-cli SHA-256 digests against GitHub Releases
python3 scripts/build_dict.py --verify-upstream-hashes
```

*(On platforms without a pre-built `kindling-cli` binary such as `linux-aarch64`, install via `cargo install kindling-mobi --version 0.46.2` and export `KINDLING_BIN=$(which kindling-cli)`.)*

---

## ✅ Quality Assurance & Hardware Verification

Alongside the automated test suite (`tests/test_dictionary.py`: schema & UTF-16 bounds, collation collision guards, XML/OPF validation, binary `INDX` dump checks, and `kindling-cli lookup` simulations), both compiled `.mobi` dictionaries have been manually verified via USB sideload (`documents/dictionaries/`) on physical Amazon Kindle hardware across ***Le Feuilleton de Thésée*** (`fr`) and ***The Iliad*** (`en`):

| Test Area | Corpus & Sample Queries Tested on Kindle | Result |
| :--- | :--- | :--- |
| **USB sideload & popup registration** | `greek-mythology-fr.mobi` (*Le Feuilleton de Thésée*) & `greek-mythology-en.mobi` (*The Iliad*: `Achilles`) | ✅ Passed |
| **French elisions & case folding (`d'`, `l'`, `qu'`)** | `qu'Héraclès`, `d'Héraclès`, `l'hydre` | ✅ Passed |
| **Latin ligatures & diacritics (`Œ` / `œ`)** | `Œdipe` / `Oedipe` lookup & popup rendering | ✅ Passed |
| **Merged multi-sense homonyms (`1.`, `2.`)** | `Hippolyte` (2 senses in FR) & `Ajax` (2 senses in *The Iliad*, EN) | ✅ Passed |
| **English possessives (`'s` / `-s'`)** | `Achilles'` (*The Iliad*, EN) | ✅ Passed |
| **Conditional *Hades* note & per-language memory** | Cards with/without *Dans Hadès* / *In Hades*; automatic `fr` ↔ `en` dictionary switching per book language | ✅ Passed |
| **Geographic places & e-ink GIF mini-maps** | `Location:` / `Localisation :` header + `720×480` lossless `GIF89a` locator map rendering on physical Kindle Voyage (auto-fitted in lookup popup & 100% width in full dictionary view) | ✅ Passed |

---

## 🌍 Contributing a New Language (3 Steps)

Adding a new language (for example Spanish `es`, Italian `it`, German `de`, or Brazilian Portuguese `pt-BR`) requires **zero Python changes**:

1. **Bootstrap the localized skeleton from Wikidata (`CC0`):**
   ```bash
   python3 scripts/bootstrap_locale.py --lang es
   ```
   This queries Wikidata's SPARQL API in bounded batches and generates `data/locales/es.json` (`"complete": false`) pre-populated with official localized headwords, sanitized `skos:altLabel` aliases, and translated parent names.

2. **Translate entries incrementally and test `.mobi` builds early:**
   Edit `data/locales/es.json` (`metadata` labels, `epithet`, `lineage`, `location` for `place` entries, `summary`, and `hades_note` for entries whose catalog `sources` include `hades1` or `hades2`). As soon as **at least 1 entry** has a non-empty `summary`, you can validate and compile a testable `.mobi`:
   ```bash
   python3 scripts/validate_data.py --lang es --allow-incomplete
   python3 scripts/build_dict.py --lang es --allow-incomplete
   ```

3. **Mark complete for CI & Releases:**
   Once all catalog entries are translated in `data/locales/es.json`, flip `"complete": false` to `"complete": true` and run:
   ```bash
   python3 scripts/validate_data.py
   python3 scripts/build_dict.py --lang all
   python3 -m unittest discover -s tests -v
   ```

---

## 📜 Sources, Transparency & Licensing

* **Code & Build Scripts (`scripts/`, `tests/`, `.github/`):** Licensed under the [**MIT License**](LICENSE).
* **Structured Data & Compiled Dictionaries (`data/`, `.mobi` releases):** Dedicated to the public domain under [**CC0 1.0 Universal**](LICENSE-DATA).
* **Provenance & Methodology:**
  * Entity identifiers (`QID`), multilingual headwords, orthographic variants, genealogical links, and geographic coordinates are grounded in [**Wikidata**](https://www.wikidata.org/) (`CC0 1.0`) and classical public-domain sources (Hesiod, Homer, Pseudo-Apollodorus, Ovid). Coastline polygons for e-ink locator maps (`data/map_coastlines.json`) are simplified from [**Natural Earth 1:10m**](https://www.naturalearthdata.com/) (Public Domain).
  * Entry summaries and factual *Hades* / *Hades II* comparison notes are original concise syntheses generated with AI assistance from verified mythological and game facts, reviewed and validated programmatically without copying text from Bayard Jeunesse books, Wikipedia (`CC BY-SA`), in-game Codex entries, or `CC BY-NC-SA` community wikis.
  * Unaffiliated project: *Le Feuilleton d'Hermès / de Thésée / d'Ulysse / d'Artémis* (Murielle Szac, Bayard Jeunesse), *Hades* / *Hades II* (Supergiant Games), and *Kindle* (Amazon) are trademarks/works of their respective owners.
