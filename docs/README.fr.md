# Dictionnaire Kindle — Mythologie Grecque & Hadès I/II (FR & EN)

🌐 [**English**](../README.md) | **Français**

**Dictionnaire Kindle** personnalisé et open source (*Fictionary*, au format `.mobi`) conçu pour identifier instantanément les dieux, Titans, héros, mortels, créatures et lieux de la mythologie grecque au fil de la lecture sur une liseuse Amazon Kindle — avec des parallèles factuels vers les jeux vidéo ***Hades*** et ***Hades II*** de Supergiant Games.

Initialement créé pour accompagner la lecture en famille de la tétralogie de Murielle Szac (*La mythologie grecque en cent épisodes* : ***Le Feuilleton d'Hermès***, ***Le Feuilleton de Thésée***, ***Le Feuilleton d'Ulysse*** et ***Le Feuilleton d'Artémis***), il fonctionne avec **n'importe quel** livre francophone ou anglophone traitant de mythologie grecque (*L'Iliade*, *L'Odyssée*, *Mythos*, Percy Jackson, Ovide, etc.).

---

## ✨ Ce que contient le dictionnaire

* **Plus de 360 entrées de mythologie grecque (dont 83 lieux géographiques réels)** couvrant les divinités primordiales, les Titans, les Olympiens, les Enfers, *L'Iliade*, *L'Odyssée*, les cycles crétois, athénien et thébain, les Argonautes, les cités antiques, montagnes sacrées, îles et régions des quatre *Feuilletons* de Murielle Szac ainsi que le casting mythologique d'*Hadès* et *Hadès II*.
* **Format pensé pour la fenêtre popup du Kindle :** lecture rapide en quelques secondes dans un registre clair pour néophytes (adultes comme plus jeunes lecteurs), sans ton infantilisant et sans divulgâcher inutilement le dénouement des quêtes :
  * **Catégorie et domaine/attributs** (Olympien, Titan, Héros, Créature mythique, Lieu géographique…),
  * **Filiation directe** pour les personnages, ou **repère géographique (`Localisation :`)** + **mini-carte de situation e-ink** (`GIF89a` sans perte 8 niveaux de gris `720×480 px`, ajustée automatiquement par le Kindle dans le popup comme en pleine largeur 300 PPI en mode livre, à cadrage automatique Mer Égée / Méditerranée orientale) pour les lieux réels,
  * **Résumé synthétique** (2 à 3 phrases),
  * **Encart conditionnel « Dans Hadès » / « In Hades »** dès que la figure ou région apparaît dans *Hadès* ou *Hadès II* (rôle dans la Maison d'Hadès, aux Croisées, en Thessalie ou sur l'Olympe, et différences notables avec le mythe antique).
* **Optimisations natives de recherche sur Kindle (FR & EN) :**
  * **Élisions françaises automatiques** (`d'Hermès`, `l'Olympe`, `qu'Ulysse`, `d'Artémis`, `d'Épidaure`, compatibles avec les apostrophes droites `'` comme typographiques `’`),
  * **Possessifs anglais automatiques** (`Hermes'`, `Hermes's`, `Odysseus'`, `Achilles'`, `Athens'`),
  * **Ligatures, diacritiques et variantes gréco-romaines** (`Œdipe` / `Oedipe`, `Héraclès` / `Hercule`, `Ulysse` / `Odysseus`, `Mélinoé` / `Melinoe`, `Minotaure` / `Astérion`, `Troie` / `Ilion`, `Sparte` / `Lacédémone`),
  * **Fiches multi-sens numérotées (`1.`, `2.`)** pour les homonymes mythologiques (`Ajax`, `Talos`, `Nausithoos`, `Ménécée`, `Ida`, `Argos` ; ainsi que `Hippolyte` et `Taygète` en FR, `Megara` en EN).

---

## 📖 Installation sur votre Kindle (par câble USB)

> **Important :** N'utilisez **pas** le service sans-fil *Send to Kindle* (email ou application). Amazon convertit les envois sans-fil en livres ordinaires et désactive leur index de recherche contextuelle, ce qui empêche de les sélectionner comme dictionnaire au survol d'un mot.

1. Téléchargez **`greek-mythology-fr.mobi`** (et/ou **`greek-mythology-en.mobi`**) depuis la page [**Releases**](../../../releases) du dépôt GitHub (ou compilez-les localement).
2. Branchez votre Kindle à votre ordinateur avec un **câble USB** de transfert de données *(sur les Kindle récents avec firmware ≥ 5.16 sous Linux et macOS, le transfert passe par MTP)*.
3. Ouvrez le stockage interne du Kindle et copiez le ou les fichiers `.mobi` dans le dossier :
   ```text
   documents/dictionaries/
   ```
   *(Si le sous-dossier `dictionaries` n'existe pas dans `documents`, créez-le ou déposez le fichier directement dans `documents/`.)*
4. Éjectez proprement le Kindle et débranchez le câble USB.
5. Ouvrez un livre (ex. *Le Feuilleton de Thésée* ou *The Iliad*) et **maintenez le doigt appuyé** sur un nom propre (ex. `Thésée`, `d'Hermès` ou `Achilles`) :
   * Dans le coin inférieur droit de la fenêtre popup, appuyez sur le **nom du dictionnaire actuel**,
   * Sélectionnez **Dictionnaire de la Mythologie Grecque (Feuilletons & Hadès)** (ou **Greek Mythology Dictionary (Classics & Hades)** sur vos livres en anglais).
   * Le Kindle mémorise séparément votre dictionnaire préféré par langue de livre (`fr` vs `en`), et vous pouvez revenir à tout moment au dictionnaire de langue standard via le même menu déroulant (ou régler l'ordre par défaut dans *Paramètres → Langue et dictionnaires → Dictionnaires*).

---

## 🛠️ Compiler et tester localement

Aucun paquet Python tiers n'est requis : toute la chaîne repose sur la **bibliothèque standard Python ≥ 3.10** et le compilateur open source [**Kindling**](https://github.com/ciscoriordan/kindling) (`kindling-cli` `v0.46.2`, licence MIT), que `scripts/build_dict.py` télécharge automatiquement dans `.cache/bin/` et vérifie par empreinte SHA-256 épinglée.

```bash
# 1. Valider catalog.json et toutes les locales complètes (FR & EN)
python3 scripts/validate_data.py

# 2. Compiler dist/greek-mythology-fr.mobi et dist/greek-mythology-en.mobi (options --map-size WxH ou --no-maps)
python3 scripts/build_dict.py --lang all

# 3. Exécuter la suite de tests unitaires et de simulation de recherche hors-ligne
python3 -m unittest discover -s tests -v
```

Vérifications optionnelles pour les mainteneurs (accès Internet requis) :

```bash
# Vérifier chaque QID Wikidata de data/catalog.json contre les pages d'homonymie/faux amis
python3 scripts/bootstrap_locale.py --verify-catalog

# Vérifier les 4 empreintes SHA-256 Linux/macOS/Windows de kindling-cli face à GitHub Releases
python3 scripts/build_dict.py --verify-upstream-hashes
```

*(Sur les architectures sans binaire `kindling-cli` précompilé comme `linux-aarch64`, installez-le via `cargo install kindling-mobi --version 0.46.2` puis exportez `KINDLING_BIN=$(which kindling-cli)`.)*

---

## ✅ Assurance qualité et validation matérielle

En complément de la suite de tests automatisés (`tests/test_dictionary.py` : schéma et plafond UTF-16, prévention des collisions de collation binaire, validation XML/OPF, inspection des tables `INDX` via `dump` et simulations `kindling-cli lookup`), les deux dictionnaires `.mobi` ont été validés manuellement après transfert USB (`documents/dictionaries/`) sur une liseuse Amazon Kindle physique avec ***Le Feuilleton de Thésée*** (`fr`) et ***The Iliad*** (`en`) :

| Domaine testé | Corpus et requêtes vérifiées sur Kindle | Résultat |
| :--- | :--- | :--- |
| **Transfert USB et activation dans le popup** | `greek-mythology-fr.mobi` (*Le Feuilleton de Thésée*) & `greek-mythology-en.mobi` (*The Iliad* : `Achilles`) | ✅ Validé |
| **Élisions françaises et casse (`d'`, `l'`, `qu'`)** | `qu'Héraclès`, `d'Héraclès`, `l'hydre` | ✅ Validé |
| **Ligatures latines et diacritiques (`Œ` / `œ`)** | Recherche et rendu popup sur `Œdipe` / `Oedipe` | ✅ Validé |
| **Homonymes fusionnés multi-sens (`1.`, `2.`)** | `Hippolyte` (2 sens en FR) & `Ajax` (2 sens dans *The Iliad*, EN) | ✅ Validé |
| **Possessifs anglais (`'s` / `-s'`)** | `Achilles'` (*The Iliad*, EN) | ✅ Validé |
| **Encart conditionnel *Hadès* & mémoire par langue** | Fiches avec/sans *Dans Hadès* / *In Hades* ; bascule automatique `fr` ↔ `en` selon la langue du livre | ✅ Validé |
| **Lieux géographiques & mini-cartes GIF e-ink** | Ligne `Localisation :` + rendu des mini-cartes `GIF89a` `720×480` sur Kindle Voyage physique (plafond optimal dans le popup et 100 % largeur en vue livre) | ✅ Validé |

---

## 🌍 Contribuer une nouvelle langue (en 3 étapes)

Ajouter une nouvelle langue (par exemple l'espagnol `es`, l'italien `it`, l'allemand `de` ou le portugais brésilien `pt-BR`) ne nécessite **aucune modification du code Python** :

1. **Amorcer le squelette localisé depuis Wikidata (`CC0`) :**
   ```bash
   python3 scripts/bootstrap_locale.py --lang es
   ```
   Cette commande interroge l'API SPARQL de Wikidata par lots bornés et génère `data/locales/es.json` (`"complete": false`) pré-rempli avec les vedettes localisées officielles, les alias `skos:altLabel` assainis et les noms traduits des parents.

2. **Traduire progressivement et tester très tôt la compilation `.mobi` :**
   Éditez `data/locales/es.json` (libellés `metadata`, `epithet`, `lineage`, `location` pour les entrées `place`, `summary`, ainsi que `hades_note` pour les entrées dont `sources` contient `hades1` ou `hades2`). Dès qu'**au moins 1 fiche** possède un `summary` non vide, vous pouvez valider et compiler un `.mobi` testable :
   ```bash
   python3 scripts/validate_data.py --lang es --allow-incomplete
   python3 scripts/build_dict.py --lang es --allow-incomplete
   ```

3. **Marquer la locale comme complète pour la CI et les Releases :**
   Une fois toutes les entrées du catalogue traduites dans `data/locales/es.json`, passez `"complete": false` à `"complete": true` puis lancez :
   ```bash
   python3 scripts/validate_data.py
   python3 scripts/build_dict.py --lang all
   python3 -m unittest discover -s tests -v
   ```

---

## 📜 Sources, transparence et licences

* **Code et scripts de build (`scripts/`, `tests/`, `.github/`) :** Sous [**licence MIT**](../LICENSE).
* **Données structurées et dictionnaires compilés (`data/`, fichiers `.mobi`) :** Dédiés au domaine public sous [**CC0 1.0 Universal**](../LICENSE-DATA).
* **Provenance et méthodologie :**
  * Les identifiants d'entités (`QID`), vedettes multilingues, variantes orthographiques, liens généalogiques et coordonnées géographiques s'appuient sur [**Wikidata**](https://www.wikidata.org/) (`CC0 1.0`) et sur les sources antiques du domaine public (Hésiode, Homère, Pseudo-Apollodore, Ovide). Les polygones côtiers des mini-cartes e-ink (`data/map_coastlines.json`) sont simplifiés à partir de [**Natural Earth 1:10m**](https://www.naturalearthdata.com/) (Domaine Public).
  * Les résumés et les notes factuelles de comparaison *Hadès* / *Hadès II* sont des synthèses originales concises rédigées avec assistance IA à partir de faits mythologiques et vidéoludiques vérifiés, relues et validées par programme sans copie de texte issu des ouvrages Bayard Jeunesse, de Wikipédia (`CC BY-SA`), du Codex interne des jeux ou de wikis communautaires sous licence `CC BY-NC-SA`.
  * Projet indépendant non affilié : *Le Feuilleton d'Hermès / de Thésée / d'Ulysse / d'Artémis* (Murielle Szac, Bayard Jeunesse), *Hades* / *Hades II* (Supergiant Games) et *Kindle* (Amazon) sont des marques ou œuvres appartenant à leurs titulaires respectifs.
