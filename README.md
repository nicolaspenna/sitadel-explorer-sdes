# Sitadel Explorer — Application Web d'Exploration de l'API SDES (Sitadel)

Application full-stack modulaire (**FastAPI** + **HTML5 / CSS3 / JS ES Modules natifs**) dédiée à l'exploration en temps réel de la base ouverte des autorisations d'urbanisme **Sitadel** diffusée par le **SDES** via l'API **DiDo** (millésime vérifié : **`2026-11`**, couverture temporelle `2013-01-01` → `2026-10-31`), enrichie par la gouvernance des entreprises **RNE / INPI** (dirigeants directs et sociétés mères derrière les SCCV) et la cartographie **Google Maps**.

> **Pour une prise en main rapide par une autre IA ou développeur**, consulter le guide détaillé [AGENT_HANDOFF.md](AGENT_HANDOFF.md).

---

## 1. Prérequis & Lancement en local (`localhost`)

### Prérequis
- **Python >= 3.11** et **`uv`** (testé avec `uv 0.11.14` et `CPython 3.14.9`)
- **Node.js >= 20** (optionnel, uniquement pour les tests unitaires frontend natifs `node --test`, testé avec `v24.12.0`)
- Connexion Internet pour interroger en direct :
  - `https://data.statistiques.developpement-durable.gouv.fr/dido/api/v1` (Sitadel & COG)
  - `https://recherche-entreprises.api.gouv.fr` (dirigeants RNE / INPI)
  - `https://data.geopf.fr`, `https://cadastre.data.gouv.fr`, `https://openmaptiles.geo.data.gouv.fr` & `https://geo.api.gouv.fr` (géocodage BAN/parcellaire, cadastre Etalab, tuiles OpenMapTiles & Orthophoto IGN pour l'onglet Carte)

### Installation & Démarrage

```powershell
cd sitadel-explorer/backend
uv sync
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000

# Optionnel : lancer manuellement une capture différentielle DiDo vers SQLite ou l'indexation cartographique
uv run python scripts/sync_updates.py
uv run python scripts/index_map_geo.py --from-updates
```

Ouvrir ensuite dans le navigateur :
- **Explorateur Sitadel** : **http://127.0.0.1:8000**
- **Suivi actualisation (nouveaux & modifiés entre millésimes)** : **http://127.0.0.1:8000/suivi-actualisation**
- **Carte interactive & Parcellaire (tuiles MVT + UX explore.data.gouv.fr)** : **http://127.0.0.1:8000/carte**
- **Patrimoine & Sociétés (style Pappers Immobilier : Majic PM + RNE/INPI + 2019)** : **http://127.0.0.1:8000/patrimoine**

*(Le serveur FastAPI sert à la fois l'API REST `/api/*` et le frontend statique `sitadel-explorer/frontend/` avec en-tête `Cache-Control: no-cache` + `ETag` via `NoCacheStaticFiles`, sans étape de build JS ni contournement `?v=`.)*

### Exécution des tests

```powershell
# Suite backend complète (tests unitaires hors-ligne + intégration réelle SDES & RNE/INPI)
cd sitadel-explorer/backend
uv run pytest -v

# Tests backend hors-ligne uniquement (ultra-rapides)
uv run pytest -v -k "not live"

# Tests unitaires frontend (JS natif sans dépendances)
node --test ../frontend/tests/frontend.test.mjs
```

### Déploiement Cloud (Firebase Hosting + Cloud Run + GCS)
- **Site isolé & non indexé** : `https://cyram-sitadel-sdes.web.app` (2ᵉ site Firebase Hosting sur `cyram-a606c`, cible stricte `hosting:sitadel` dans `.firebaserc` et `firebase.json` — **ne touche jamais `cyram.fr`**). Protégé par `frontend/robots.txt` (`Disallow: /`) et `SITADEL_NOINDEX=1` (`X-Robots-Tag: noindex, nofollow, noarchive`).
- **Backend conteneurisé** : `Dockerfile` (Python 3.12 + `uv` + SQLite R-Tree) déployé sur Cloud Run (`sitadel-explorer-api`, `europe-west1`, `2Gi` RAM, rewrites `/api/**` et `/health`).
- **Persistance des archives** : bucket GCS privé `gs://cyram-a606c-sitadel-data` (`SITADEL_GCS_BUCKET`). Restauration automatique au cold start et sauvegarde WAL-safe après chaque synchronisation/hydratation (`backend/app/core/gcs_sync.py`, inactif en local).
- **Runbook de mise à jour mensuelle (ex. `2026-12`)** : voir la section 6 de [AGENT_HANDOFF.md](AGENT_HANDOFF.md).

---

## 2. Architecture du projet

```text
sitadel-explorer/
├── AGENT_HANDOFF.md              # Documentation d'architecture & invariants pour une prochaine IA
├── FICHE_SYNTHESE_AGENT.md       # Fiche process / mode agent (méthode Eliott Meunier)
├── README.md                     # Documentation d'installation, API, schémas & limites
├── docs_sdes/                    # Documents officiels téléchargés en Phase 0
│   ├── attachments/              # 4 dictionnaires .xls + Note de présentation PDF
│   ├── api_specs/                # Swagger globaux & par fichier + metadata JSON 2026-11
│   ├── referentiels/             # COG Régions/Départements 2022 + NAF Rév.2 (732 codes)
│   ├── parsed/                   # Audits & benchmarks JSON générés en Phase 0
│   └── RAPPORT_AUDIT_PHASE0.md   # Rapport d'audit technique validé
├── backend/
│   ├── pyproject.toml
│   ├── data/
│   │   ├── sitadel_updates.db    # Archive SQLite locale (différentiel mensuel entre millésimes)
│   │   └── sitadel_map.db        # Index géospatial SQLite WAL + R-Tree + cache Cadastre Etalab
│   ├── scripts/
│   │   ├── sync_updates.py       # Script CLI d'archivage d'un nouveau millésime DiDo
│   │   └── index_map_geo.py      # Script CLI d'indexation cartographique & géocodage hybride
│   ├── app/
│   │   ├── main.py               # Point d'entrée FastAPI, lifespan, NoCacheStaticFiles, /suivi-actualisation & /carte
│   │   ├── core/                 # config.py, cache.py, exceptions.py, utils.py
│   │   ├── clients/              # sdes_client.py, inpi_client.py, inpi_parser.py, geo_client.py
│   │   ├── dictionaries/         # loader.py (.xls/JSON/COG/NAF) & category_map.py (180 cols -> 10 cat.)
│   │   ├── schemas/              # filters.py & project.py (Pydantic v2)
│   │   ├── services/             # search_service.py, query_compiler.py, row_normalizer.py,
│   │   │                         # histogram_service.py, detail_service.py, detail_builders.py, markdown_exporter.py,
│   │   │                         # updates_diff.py, updates_store.py, updates_service.py,
│   │   │                         # mvt_encoder.py, parcel_geocoder.py, map_geo_store.py, map_service.py
│   │   └── api/routes/           # metadata.py, projects.py, project_detail.py, company.py, updates.py, map.py
│   └── tests/                    # Tests unitaires & d'intégration réels (4 fichiers + RNE/INPI + suivi actualisation + carte)
└── frontend/
    ├── index.html
    ├── updates.html              # Page dédiée « Suivi actualisation »
    ├── carte.html                # 3e onglet « Carte » (MapLibre GL JS + UX explore.data.gouv.fr)
    ├── css/                      # tokens.css, layout.css, filters.css, results.css, detail.css, detail-governance.css, updates.css, map.css
    ├── js/                       # app.js, updatesApp.js, updatesRender.js, mapApp.js, mapEngine.js, mapLayers.js,
    │                             # mapStyle.js, mapSidebar.js, mapCharts.js, api.js, state.js, formatters.js,
    │                             # locationAutocomplete.js, companyHydrator.js, advancedDrawer.js, filters.js,
    │                             # results.js, resultsCards.js, resultsTable.js,
    │                             # detailDrawer.js, detailGovernance.js, detailSections.js
    └── tests/                    # frontend.test.mjs (node --test)
```

---

## 3. Endpoints API & Pages exposés

| Route | Description |
| :--- | :--- |
| `GET /`, `GET /suivi-actualisation` & `GET /carte` | Applications web **Explorateur**, **Suivi actualisation** et **Carte interactive** (`Cache-Control: no-cache`) |
| `GET /api/health` | Vérifie le chargement des dictionnaires SDES, millésime actif et volumes |
| `GET /api/metadata` | Schémas des 4 fichiers, 10 catégories, opérateurs autorisés et référentiels |
| `GET /api/locations/suggest?q=...` | Autocomplétion unifiée Régions, Départements, Communes (COG 2024) et Codes postaux |
| `GET /api/projects?...` | Recherche filtrée, triable et paginée sur 1 ou plusieurs fichiers (`logements`, `locaux`, `amenager`, `demolir`, `all`) |
| `GET /api/projects/histograms?...` | Histogrammes verticaux (`2013–2026`, 12 mois) et compteurs de facettes latérales |
| `GET /api/projects/{dataset}/{permit_id}` | Fiche exhaustive (100 % colonnes), détection mixte, localisation Google Maps, RNE/INPI niveau 2 et `agent_markdown` |
| `GET /api/companies/batch?sirens=...` | Synthèse dirigeants RNE/INPI niveau 1 (max 20 SIREN/appel ; découpé automatiquement côté UI) |
| `GET /api/companies/{siren}` | Fiche gouvernance RNE/INPI complète avec résolution niveau 2 des sociétés mères SCCV |
| `GET /api/updates/status` | Millésimes archivés localement, millésimes disponibles sur DiDo et progression d'une synchronisation |
| `POST /api/updates/sync` | Lance en arrière-plan l'archivage différentiel du dernier millésime DiDo contre le précédent |
| `GET /api/updates/summary` | Agrégats d'actualisation (nouveaux vs actualisés, tags, sociétés identifiées, logements, surfaces, top départements) |
| `GET /api/updates/projects` | Recherche filtrée, triable et paginée sur les projets nouveaux ou actualisés d'un millésime archivé |
| `GET /api/updates/projects/{millesime}/{dataset}/{permit_id}` | Fiche exhaustive archivée + gouvernance RNE/INPI + Maps + diff champ par champ Avant/Après |
| `GET /api/updates/export.csv` | Export CSV UTF-8 (BOM + `;`) de la sélection filtrée d'actualisations |
| `GET /api/map/status` | État d'indexation de `sitadel_map.db` (compteurs par fichier, niveau de précision et communes cadastrées) |
| `GET /api/map/tiles/{z}/{x}/{y}.pbf` | Tuiles vectorielles Mapbox Vector Tile (`permits`) filtrées par critères utilisateur (`Cache-Control: no-store`) |
| `GET /api/map/choropleth` | Agrégats choroplèthes par département ou commune et bornes min/médiane/max selon les filtres actifs |
| `GET /api/map/stats` | Indicateurs territoire/emprise (KPIs, répartition 4 fichiers, série mensuelle et répartition par état) |
| `GET /api/map/inspect` | Retourne les permis situés sur le point ou la parcelle cliquée dans le filtre actif (inclut co-localisés) |
| `GET /api/map/search-geo?q=...` | Recherche géo unifiée : parcelle 14 car. (Géoplateforme), régions/départements COG, communes et adresses BAN |
| `POST /api/map/hydrate` | Télécharge depuis DiDo (plafond 2 500 dossiers récents par appel), géocode et indexe dans `sitadel_map.db` |
| `POST /api/map/upgrade-commune/{comm_code}` | Télécharge `cadastre-{comm}-parcelles.json.gz` (Etalab) et recale les permis de la commune sur leurs parcelles |
| `GET /api/parcels/owners` | Vérifie les propriétaires personnes morales Majic (FPMU Parquet via DuckDB `httpfs`) d'une à 3 parcelles |
| `GET /api/patrimoine/commune/{comm_code}` | Parcelles Majic filtrées par type (SCI/SCCV/sociétés/public), détention `≤ 2019`, ancienneté RNE `≥ N ans`, surface & permis |
| `GET /api/patrimoine/companies` | Sociétés RNE/INPI autour d'un point (`/near_point`) groupées par adresse avec filtrage forme & ancienneté |
| `GET /api/patrimoine/parcel/{parcel_id}` | Fiche parcelle unifiée (Majic + `≤ 2019` + sociétés INPI à l'adresse + dirigeants liés + permis Sitadel) |
| `GET /api/patrimoine/search?q=...` | Recherche unifiée parcelles, adresses BAN, communes et entreprises RNE (nom ou SIREN) |

---

## 4. Tableau récapitulatif des 4 datasets SDES intégrés (`2026-11`)

Jeu parent : [Liste des permis de construire et autres autorisations d’urbanisme](https://www.statistiques.developpement-durable.gouv.fr/catalogue?page=dataset&datasetId=6513f0189d7d312c80ec5b5b) (`datasetId = 6513f0189d7d312c80ec5b5b`, licence `fr-lo`, base API `https://data.statistiques.developpement-durable.gouv.fr/dido/api/v1`).

| Fichier | Clé | `datafileRid` | Millésime actif | Lignes (`2026-11`) | Colonnes API | Clé ID / État | Endpoints DiDo utilisés |
| :--- | :--- | :--- | :---: | :---: | :---: | :--- | :--- |
| **Logements** | `logements` | `8b35affb-55fc-4c1f-915b-7750f974446a` | `2026-11` | 1 950 492 | 142 | `NUM_DAU` / `ETAT_DAU` | `/page`, `/count`, `/csv` |
| **Locaux non résidentiels** | `locaux` | `f8f0700f-806c-40a7-83b1-f21cf507e7c4` | `2026-11` | 802 474 | 141 | `NUM_DAU` / `ETAT_DAU` | `/page`, `/count`, `/csv` |
| **Permis d'aménager** | `amenager` | `96883f50-538b-41f9-a059-c6eb97e6a23a` | `2026-11` | 110 215 | 84 | `NUM_PA` / `ETAT_PA` | `/page`, `/count`, `/csv` |
| **Permis de démolir** | `demolir` | `1a9a2f0c-56fe-4e69-84a7-fbbda2121f02` | `2026-11` | 207 868 | 81 | `NUM_PD` / `ETAT_PD` | `/page`, `/count`, `/csv` |

Référentiels et API complémentaires :
- `GET /v1/referentiels/cog` (autocomplétion des communes millésime `2024`, résolution de codes INSEE historiques)
- `GET /v1/referentiels/naf` (préchargé localement dans `naf_rev2.csv`, 732 codes NAF Rév. 2)
- `GET https://recherche-entreprises.api.gouv.fr/search` (RNE / INPI : dirigeants personnes physiques & personnes morales, détection SCCV `nature_juridique == 6541`)

---

## 5. Fonctionnalités UX & Limites connues de l'API officielle

1. **Un seul opérateur par colonne et par requête DiDo** : passer simultanément `COL=gte:X&COL=lte:Y` déclenche une erreur HTTP 400 (`stringValue.split is not a function`).
   - *Choix retenu* : `contains:YYYY-` / `contains:YYYY-MM-` (fan-out parallèle jusqu'à 5–6 buckets) pour les histogrammes, et borne basse côté DiDo + filtrage secondaire borné à 600 lignes triées côté serveur (`query_compiler.py` / `search_service.py`) pour les doubles plages `[min, max]`.
2. **`pageSize` strictement restreint à `{10, 20, 50, 100}`** : validé par Pydantic (`filters.py`) et contrôlé dans l'UI.
3. **Booléens (`REC_ARCHI`, `I_*`, `RES_*`)** : DiDo refuse `eq:true` (HTTP 400) ; le compilateur traduit systématiquement en `in:true` / `in:false`.
4. **Divergences de schémas entre fichiers** :
   - `DESTINATION_PRINCIPALE` a deux tables distinctes (`logements` vs `locaux`), gérées par dataset dans `loader.py`.
   - `TYPE_PRINCIP_LOCAUX_TRANSFORMES == 5` dans `logements` n'est pas documenté dans les `.xls` SDES : affiché explicitement comme `Code 5 (non documenté dans le dictionnaire SDES)`.
   - `SUPERFICIE_TERRAIN` (`amenager`, `demolir`) est typée `string` par l'API ; `query_compiler.py` applique automatiquement le filtrage numérique côté serveur.
   - `CJ_DEM` (Catégorie juridique Sirène) n'étant pas inclus dans les documents SDES ni `/v1/referentiels`, le code brut est affiché avec une mention explicite (règle Zéro Invention).
5. **Interface Prospection & Vue Lignes large** :
   - Vue **Vignettes** et vue **Lignes** élargie (`Masquer filtres`, en-têtes collants, double ascenseur horizontal synchronisé haut/bas + boutons `‹`/`›` + `Shift + molette`).
   - Aperçu dirigeants RNE/INPI hydraté automatiquement par lots de 20 SIREN, liens directs Google / LinkedIn / Data INPI / Annuaire, et encart Google Maps interactif (`Plan` / `Satellite` / `Hybride`) dans la fiche détaillée.
6. **Performance & Résilience** :
   - Exécution parallèle `/page` (avec projection `columns=` réduite en vue liste) + `/count`.
   - Sémaphore DiDo plafonné à **3** requêtes concurrentes (`0.05s`) et RNE/INPI plafonné à **4** (`0.18s`).
   - Caches TTL mémoire (`TTLCache` async-safe avec `asyncio.shield`) + persistance disque (`DiskCache` non bloquant via thread worker) dans `backend/.cache/`.
