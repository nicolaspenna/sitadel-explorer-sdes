# AGENT HANDOFF — Sitadel Explorer (`sitadel-explorer/`)

> **Destination** : Documentation technique complète destinée à la prochaine IA ou développeur intervenant sur ce dépôt.  
> **Dernier état vérifié** : Audit complet terminé, refactorisation modulaire appliquée, 12 correctifs P0 validés, cache disque `2026-11` préchauffé, page **Suivi actualisation** (`/suivi-actualisation`, `30 366` dossiers `2026-11 vs 2026-10` dans `sitadel_updates.db`), 3e onglet **Carte** (`/carte`, MapLibre GL + tuiles MVT `.pbf` + R-Tree `sitadel_map.db`, `32 215` permis géolocalisés) et déploiement en ligne isolé (`https://cyram-sitadel-sdes.web.app`, Firebase Hosting target `sitadel` + Cloud Run `sitadel-explorer-api` `europe-west1` + persistance GCS privée `gs://cyram-a606c-sitadel-data`) opérationnels. Dépôt GitHub public : `nicolaspenna/sitadel-explorer-sdes`.

---

## 1. Démarrage rapide & Commandes de vérification

### Environnement Python (`uv` obligatoire sur Windows)
Dans cet environnement Windows, `python.exe` peut pointer vers le stub Microsoft Store : **toujours exécuter via `uv run`**.

```powershell
# Installer / synchroniser les dépendances
uv sync --directory backend

# Tests unitaires hors-ligne rapides (dictionnaires, cache, compilateur, RNE/INPI mockés, suivi actualisation, carte/MVT)
uv run --directory backend pytest -v -k "not live"

# Suite complète incluant appels réels DiDo SDES + API Recherche d'Entreprises (réseau requis)
uv run --directory backend pytest -v

# Tests unitaires JavaScript natifs (Node >= 20, sans dépendance npm)
node --test frontend/tests/frontend.test.mjs

# Archiver le dernier différentiel mensuel DiDo dans backend/data/sitadel_updates.db
uv run --directory backend python scripts/sync_updates.py

# Géocoder et pré-indexer la carte dans backend/data/sitadel_map.db (depuis les actualisations ou filtres DiDo)
uv run --directory backend python scripts/index_map_geo.py --from-updates

# Lancer le serveur unifié (Backend API + Frontend ES Modules sur localhost)
uv run --directory backend uvicorn app.main:app --host 127.0.0.1 --port 8000
```

URLs locales :
- Explorateur principal : **`http://127.0.0.1:8000`** (`GET /health` ou `GET /api/health` pour vérifier l'état)
- Suivi actualisation mensuelle : **`http://127.0.0.1:8000/suivi-actualisation`**
- Carte interactive & Parcellaire : **`http://127.0.0.1:8000/carte`**
- Patrimoine & Sociétés (style Pappers Immobilier) : **`http://127.0.0.1:8000/patrimoine`**

---

## 2. Règles Cardinales & Invariants Non Négociables

1. **Zéro Invention (Traçabilité SDES / RNE stricte)** :
   - Ne JAMAIS deviner un `datafileRid`, nom de colonne, opérateur DiDo, code ou libellé métier.
   - Toute colonne, unité et nomenclature doit provenir des fichiers audités dans `docs_sdes/`.
   - Exclusions connues à préserver explicitement :
     - `CJ_DEM` (catégorie juridique Sirène) n'a pas de table de libellés dans les fichiers SDES → afficher `Code {valeur}` + note explicative explicite.
     - Dans `logements`, `TYPE_PRINCIP_LOCAUX_TRANSFORMES == 5` est présent dans l'API `2026-11` mais absent du `.xls` → afficher `Code 5 (non documenté dans le dictionnaire SDES)`.
     - Particuliers anonymisés (arrêté du 16 mars 2021) : `DENOM_DEM`, `SIREN_DEM`, `SIRET_DEM` sont vides → afficher explicitement la mention RGPD sans extrapolation.
2. **Clé composite obligatoire `(dataset, permit_id)`** :
   - Un projet mixte logements + locaux possède le même `NUM_DAU` dans `logements` et `locaux`. Ne jamais identifier un dossier uniquement par son `permit_id`.
3. **Bijection des 180 colonnes sur 10 catégories** :
   - Au démarrage, `DictionaryRegistry` exécute `verify_category_coverage()` (`backend/app/dictionaries/category_map.py`). Toute nouvelle colonne apparaissant dans l'API doit être affectée explicitement à l'une des 10 catégories (`CATEGORIES`), sinon le démarrage lève `RuntimeError` intentionnellement.
4. **Périmètre fichier strict** :
   - Tout le projet réside à la racine de ce dépôt (`backend/`, `frontend/`, `docs_sdes/`) : ne pas modifier de fichiers externes au dépôt.
5. **Singletons ES Modules sans `?v=`** :
   - `backend/app/main.py` utilise `NoCacheStaticFiles` (`Cache-Control: no-cache`, `ETag` conservé) sur `/css` et `/js` et `/` pour éviter les problèmes de cache navigateur **sans** paramètres `?v=...` dans les imports JS. Ne JAMAIS réintroduire de `?v=` dans un `import` JS : deux URL distinctes pour `state.js` scinderaient le singleton `store`.
6. **Isolation de production (`cyram.fr` intouchable)** :
   - Sur le projet Firebase `cyram-a606c`, le site principal `cyram-a606c` sert `cyram.fr` et `www.cyram.fr` : **ne JAMAIS déployer dessus**.
   - Toujours déployer le frontend avec `--only hosting:sitadel` (cible liée à `cyram-sitadel-sdes` dans `.firebaserc`).
   - Conserver `frontend/robots.txt` (`Disallow: /`) et `SITADEL_NOINDEX=1` (`X-Robots-Tag: noindex, nofollow, noarchive`), ainsi qu'aucun lien depuis `cyram.fr`.
   - Ne jamais commiter de chemins locaux Windows personnels, ni `.venv/`, `.cache/`, ou fichiers `.db` dans le dépôt GitHub public.

---

## 3. Carte d'architecture modulaire

### Backend (`sitadel-explorer/backend/app/`)

| Module | Lignes | Responsabilité |
| :--- | :---: | :--- |
| `main.py` | 166 | Création FastAPI, CORS, middleware `SITADEL_NOINDEX`, `/robots.txt`, handlers d'exceptions, `lifespan` (`restore_startup_assets`, `Updates*`, `GeoClient`, `MapGeoStore`, `MapService`), `NoCacheStaticFiles` pour `/css`, `/js`, `/`, `/suivi-actualisation` et `/carte` |
| `core/config.py` | 158 | Constantes officielles vérifiées (`DATASETS`, RIDs, `ACTIVE_MILLESIME`, `UPDATES_DB_PATH`, `MAP_DB_PATH`, endpoints GeoPF/Etalab/GeoAPI, TTL caches, sémaphores, timeouts) |
| `core/cache.py` | 145 | `TTLCache` LRU async-safe (cache les `None` via `_MISSING`, `asyncio.shield` pour waiters, gestion `CancelledError`) + `DiskCache` (écriture atomique hors event loop via `asyncio.to_thread`, temp UUID, retries `PermissionError` Windows) |
| `core/exceptions.py` | 77 | Hiérarchie `SitadelAppError` (`SDESValidationError`, `ProjectNotFoundError`, `SDESTimeoutError`, `SDESRateLimitError`, `SDESUpstreamError`) |
| `core/gcs_sync.py` | 240 | Persistance optionnelle des snapshots `.gz` sur GCS (`SITADEL_GCS_BUCKET`, inactif en local) : `restore_startup_assets` en streaming gzip au cold start Cloud Run + `backup_sqlite_to_gcs` via `sqlite3.Connection.backup()` (compatible WAL) |
| `core/utils.py` | 86 | Utilitaires purs partagés (`to_int`, `to_float`, `strip_accents_lower`, `repair_display_text`, `clean_siren`, `fmt_number_fr`, `fmt_date_fr`, `stable_query_key`) |
| `dictionaries/category_map.py` | 266 | Mapping bijectif officiel des 180 colonnes uniques vers les 10 catégories métier + unités (`get_column_unit`) + assertion `verify_category_coverage` |
| `dictionaries/loader.py` | 491 | Chargement `.xls` (`xlrd`), `metadata_*.json`, COG Régions/Départements (`2022`), `naf_rev2.csv` (732 sous-classes) et traduction `translate_value` (sans séparateur milliers sur `AN_DEPOT`, `DPC_DERN`, `NUM_CADASTRE*`) |
| `schemas/filters.py` | 238 | `ProjectSearchParams` Pydantic v2 (validation dates calendaires réelles `fromisoformat`, refus bornes inversées, `adv` objet JSON strict, `SortKey` asc/desc) |
| `schemas/project.py` | 157 | Modèles de réponse typés (`ProjectSummary`, `SearchResponse`, `HistogramsResponse`, `ProjectDetail`) |
| `clients/sdes_client.py` | 474 | Client `httpx.AsyncClient` DiDo (sémaphore `3`, intervalle `0.05s`, retry 429/5xx, garde JSON 200, cache COG disque verrouillé, `fetch_dataset_millesimes`, `fetch_csv_rows`) |
| `clients/inpi_parser.py` | 160 | Parsing pur RNE (`parse_dirigeants`, tri opérationnel, `build_company_links`, `build_person_links`, `build_parent_company_payload`) |
| `clients/inpi_client.py` | 299 | Client `httpx` RNE/INPI `recherche-entreprises.api.gouv.fr` (sémaphore `4`, `0.18s`, dédup `get_or_set`, TTL disque `86400s`, écritures batchées, résolution parents SCCV niveau 2 anti-boucle) |
| `clients/geo_client.py` | 515 | Client `httpx` géo (`geo.api.gouv.fr/communes` avec `DiskCache`, `POST data.geopf.fr/geocodage/search/csv` adresses BAN, `fetch_commune_cadastre_parcels` Etalab `.json.gz` + centroïde shoelace, `lookup_parcel_geopf`, `search_address_ban`) |
| `services/query_compiler.py` | 471 | Compilation `ProjectSearchParams` → `dido_filters` + `date_buckets` + `post_predicates` (routing SIREN/SIRET 9/14 avant `permit_id`, usine de prédicats `[min, max]`, mapping `orderBy`) |
| `services/row_normalizer.py` | 207 | Normalisation multi-fichiers vers `ProjectSummary` + `_RevStr` pour tri texte descendant sans corruption de préfixes |
| `services/histogram_service.py` | 683 | Séries annuelles `2013–2026`, mensuelles `01–12`, facettes dynamiques (agrégation multi-buckets `date_buckets`, préservation `None`, cache disque `global_facets_2026-11.json` verrouillé) |
| `services/search_service.py` | 256 | Orchestration mono/multi-fichiers (`_query_single_dataset`, scan borné jusqu'à `600` lignes avec lecture exhaustive si `scan_order != order_by` ou `total_api <= 600`) |
| `services/detail_builders.py` | 411 | KPIs, synthèse factuelle 3 paragraphes, chronologie Sitadel, parcelles cadastrales, URLs Google Maps, carte Demandeur (`SIRET[:9]` fallback) |
| `services/markdown_exporter.py` | 170 | Export Fiche Synthèse Markdown / Obsidian avec frontmatter YAML échappé via `json.dumps` |
| `services/detail_service.py` | 271 | Assemblage fiche 100 % colonnes avec appels parallèles résilients (`_safe_sibling_count`, `_safe_resolve_commune`, `_safe_governance`) |
| `services/updates_diff.py` | 272 | Coercion CSV DiDo selon Table Schema, énumération `DPC_DERN` inter-annuelle/entière, calcul diff Avant/Après & tags mouvement (`TAG_LABELS`) |
| `services/updates_store.py` | 655 | Stockage SQLite WAL (`backend/data/sitadel_updates.db` : `millesime_runs` + `project_updates`), remplacement atomique, filtres multi-critères, facettes `json_each`, export |
| `services/updates_service.py` | 638 | Orchestrateur synchro DiDo (`/csv` + lots de 250 `in:` contre millésime précédent), progression temps réel et fiche détaillée archivée + RNE/Maps |
| `services/mvt_encoder.py` | 157 | Encodeur Protobuf pur Python Mapbox Vector Tile v2.1 (`lonlat_to_tile_px`, `tile_xyz_to_bbox`, `encode_points_mvt` Point + déduplication typée) |
| `services/parcel_geocoder.py` | 418 | Normalisation parcellaire 14 car. (`COMM + préfixe + section + num`) et cascade hybride `parcel` (Etalab) → `address` (BAN) → `commune` (COG + arrondissements PLM) |
| `services/map_geo_store.py` | 1617 | Stockage SQLite WAL + index R-Tree (`backend/data/sitadel_map.db`), compilateur SQL 100 % filtres + expansion PLM, échantillonnage grille tuiles (`z<=12`), choroplèthes, stats mensuelles/états, inspection au clic filtrée & upgrade cadastre |
| `services/map_service.py` | 469 | Orchestrateur carte (`/api/map/*`), génération tuiles `.pbf`, recherche géo unifiée, hydratation DiDo à la demande (`MAP_ON_DEMAND_HYDRATE_LIMIT = 2500`), upgrade cadastre communal & indexation depuis `sitadel_updates.db` |
| `clients/parcel_owners_client.py` | — | Interrogation DuckDB `httpfs` sur FPMU (`parcelles` + `locaux` + `2019`), résumé communal, détention `≤ 2019` et classification `sci`/`sccv`/`societe`/`public` |
| `services/patrimoine_service.py` | — | Orchestrateur `/patrimoine` (parcelles Majic + RNE `date_creation`, sociétés `/near_point` groupées par adresse, fiche unifiée 4 onglets & recherche unifiée) |
| `api/routes/` | — | `metadata.py`, `projects.py`, `project_detail.py`, `company.py`, `updates.py`, `map.py`, `parcels.py` (`/api/parcels/owners`), `patrimoine.py` (`/api/patrimoine/*`) |
| `scripts/sync_updates.py` | 35 | Point d'entrée CLI pour capturer et archiver un différentiel de millésime dans `backend/data/sitadel_updates.db` |
| `scripts/index_map_geo.py` | 85 | Point d'entrée CLI pour pré-indexer et géocoder les permis (`--from-updates`, `--years`, `--dep`, `--cadastre-commune`) dans `backend/data/sitadel_map.db` |

### Frontend (`sitadel-explorer/frontend/`)

- **Pages HTML & fichiers racine déploiement** : `index.html` (Explorateur), `updates.html` (`/suivi-actualisation`), `carte.html` (`/carte`), `patrimoine.html` (`/patrimoine`), `robots.txt` (`Disallow: /`), avec navigation croisée `.app-nav` (4 onglets). Racine projet : `Dockerfile`, `.dockerignore`, `.firebaserc` (`target: sitadel` -> `cyram-sitadel-sdes`) et `firebase.json` (rewrites `/api/**` et `/health` vers Cloud Run `europe-west1`).
- **CSS** : `tokens.css` (84), `layout.css` (404), `filters.css` (698), `results.css` (789), `detail.css` (688), `detail-governance.css` (240), `updates.css` (321), `map.css` (1010).
- **JS (ES Modules natifs)** :
  - `api.js` (99) : appels `fetch` + `AbortSignal` vers `/api/*`, `/api/updates/*` et `/api/map/*`.
  - `state.js` (444) : `store`, `serializeApiQuery`, `syncUrlWithState`, `hydrateStateFromUrl` (validation stricte types/plages), `buildActiveFilterPills`.
  - `formatters.js` (110) : `escapeHtml`, `formatIntFr`, `formatSiren`, `formatSiret`, `formatDateFr`, `extractSiren`, `buildQuickCompanyUrls`, `showToast`, `copyToClipboard` (avec fallback `execCommand`).
  - `locationAutocomplete.js` (94) : autocomplétion géographique (`#location-input`).
  - `companyHydrator.js` (61) : hydratation RNE niveau 1 par lots de 20 SIREN (`BATCH_SIZE = 20`) + repli explicite `{ found: false }`.
  - `advancedDrawer.js` (216) : tiroir des 10 catégories avec `draftAdv` conservé pendant la recherche `#adv-col-filter`.
  - `filters.js` (349) : odomètre, barres verticales années/mois, facettes à compteurs, synchronisation inputs et `renderHistogramError`.
  - `resultsCards.js` (302) : rendu des vignettes et aperçu dirigeants RNE partagé.
  - `resultsTable.js` (252) : tableau large (`Vue Lignes`), ascenseur horizontal haut/bas synchronisé (`ResizeObserver`), `computeNextSort` (ascendant par défaut pour texte/dossier).
  - `results.js` (295) : pills actives, bandeaux warnings, skeletons/erreur (`renderErrorState`), groupement par catégories, pagination (`startIdx`/`endIdx` sûrs).
  - `detailGovernance.js` (346) : carte RNE/INPI (dirigeants directs + structures mères SCCV niveau 2) & carte latérale Demandeur.
  - `detailSections.js` (314) : Hero + 3 KPIs, Synthèse, encart diff `renderUpdateDiffCardHtml`, carte Google Maps (`Plan`/`Satellite`/`Hybride`), 10 catégories repliables, Chronologie, Traçabilité.
  - `detailDrawer.js` (246) : ouverture/fermeture modale, navigation Précédent/Suivant, `setDetailFetcher` (`contextItem`), reset propre `currentDetailData` + bouton export MD désactivé pendant chargement/erreur.
  - `updatesRender.js` (443) : KPIs cliquables, vignettes/tableau large avec badges `Nouveau`/`Actualisé (N)`, tags mouvement et aperçus Avant/Après.
  - `updatesApp.js` (687) : orchestrateur de la page `/suivi-actualisation` (statut millésimes, polling synchro, filtres URL, tri, export CSV, raccourcis clavier).
  - `mapLayers.js` (137) : couleurs par fichier (`#2563eb`, `#0f766e`, `#b45309`, `#be123c`), par nature/état, badges `cnt` et halo sélection.
  - `mapStyle.js` (511) : style MapLibre GL v8 (OpenMapTiles `planet-vector.json`, `decoupage-administratif.json`, `cadastre.json`, Orthophoto IGN WMTS, source vectorielle `/api/map/tiles/{z}/{x}/{y}.pbf`).
  - `mapEngine.js` (670) : contrôleur MapLibre (hitbox élargie `±8/9px`, purge tooltip sur mouvement, choroplèthe `setFeatureState`, upgrade cadastre auto à `zoom >= 13.5`).
  - `mapCharts.js` (215) : graphiques Chart.js (`#map-linechart` mensuel & `#map-barchart` états) avec destruction propre avant recréation.
  - `mapSidebar.js` (486) : panneau gauche style `explore.data.gouv.fr` (fil d'Ariane, KPIs avec `?`, tableau 4 fichiers, et fiches permis filtrées au clic + aperçu RNE/INPI).
  - `mapApp.js` (1036) : orchestrateur `/carte` (hydratation URL `datasets=all`, synchronisation filtre ↔ tuiles ↔ inspection ↔ onglet `Explorateur`, recherche géo BAN/Cadastre, hydratation DiDo).
  - `app.js` (349) : point d'entrée de l'explorateur principal, synchronisation du lien `#nav-link-carte`, gestion d'erreurs UI et raccourcis clavier.

---

## 4. Flux de données principaux

1. **Recherche (`/api/projects`)** :
   `parse_search_params_from_query` → `SearchService.search` → pour chaque dataset sélectionné : `compile_dataset_query` → branchement :
   - **Direct (`/count` + `/page` en parallèle)** avec projection `columns=` réduite (`SUMMARY_CANDIDATE_COLS`).
   - **Multi-buckets discrets** (2–5 années ou 2–6 mois) : fan-out parallèle `contains:YYYY-` / `contains:YYYY-MM-` fusionné et trié côté serveur.
   - **Scan borné (`MAX_DUAL_RANGE_SCAN_PAGES = 6`, soit max 600 lignes)** : déclenché sur double borne `[min, max]` ou `SUPERFICIE_TERRAIN` string (`amenager`/`demolir`). Si `total_api <= 600` ou `scan_order != order_by`, toutes les pages disponibles de la fenêtre sont lues avant le tri Python final.
2. **Histogrammes & Facettes (`/api/projects/histograms`)** :
   - Si recherche globale (`is_unfiltered_except_date`) : lecture instantanée depuis `backend/.cache/global_facets_2026-11.json` (`:years`, `:months:{year}`, `:facets:all`).
   - Si `base_total <= 100` : 1 seul appel `/page?pageSize=100` calcule années, mois et facettes localement sans rafale de `/count`.
   - Si `date_buckets` actif sur facettes : agrégation bornée (`len(buckets) * len(codes) <= 24`), sinon `None` (`count=None` côté UI, jamais transformé en `0`).
3. **Fiche détaillée (`/api/projects/{dataset}/{permit_id}`)** :
   - `fetch_page` sans `columns=` → 100 % des colonnes officielles (`142 / 141 / 84 / 81`).
   - En parallèle résilient : détection projet mixte (`logements ↔ locaux`), résolution nom officiel commune (`resolve_commune` COG), gouvernance RNE/INPI (`fetch_company_governance(..., resolve_parents=True)` avec résolution niveau 2 jusqu'à 5 sociétés mères, anti-boucle via `seen_parents`).
4. **Enrichissement dirigeants en liste (`/api/companies/batch`)** :
   - Backend plafonné à 20 SIREN uniques par requête (niveau 1 rapide). Le frontend (`companyHydrator.js`) découpe automatiquement les pages de 50 ou 100 projets en lots séquentiels de 20.
5. **Suivi mensuel & Archivage différentiel (`/suivi-actualisation`, `/api/updates/*`)** :
   - Capture via DiDo `/csv` (`withColumnName=true`) des lignes ayant `DPC_DERN` dans `]prev_dpc, new_dpc]` (`enumerate_dpc_months`, garde-fou 6 mois ; `DPC_DERN` entier sur `demolir` vs `AAAA-MM` sur les 3 autres), puis recherche par lots de `250` identifiants (`in:...`) dans le millésime précédent.
   - `compute_row_diff` (`updates_diff.py`) classe `new` vs `updated`, attribue les tags (`etat`, `doc`, `daact`, `annulation`, `volumes`, `demandeur`, `autre`) et persiste en SQLite WAL (`backend/data/sitadel_updates.db` : `millesime_runs`, `project_updates`) avec facettes `json_each` et export CSV UTF-8 (`;` + BOM).
6. **Cartographie MVT & Parcellaire (`/carte`, `/api/map/*`)** :
   - L'API SDES DiDo ne publiant aucune coordonnée géographique, `parcel_geocoder.py` résout les permis selon une cascade à 3 niveaux sans extrapolation (`parcel` via centroïde shoelace `cadastre-{comm}-parcelles.json.gz` d'Etalab -> `address` via batch CSV Géoplateforme `data.geopf.fr/geocodage/search/csv` -> `commune` via `geo.api.gouv.fr`), en persistant l'index R-Tree SQLite (`backend/data/sitadel_map.db`).
   - Les tuiles vectorielles MVT `.pbf` (`/api/map/tiles/{z}/{x}/{y}.pbf`, couche `"permits"`), les choroplèthes, les stats latérales et l'inspection au clic (`/api/map/inspect`) partagent tous `_build_filter_where` (+ expansion PLM Paris/Lyon/Marseille) afin de respecter **100 % des filtres actifs** sur MapLibre GL JS (OpenMapTiles `planet-vector.json`, `decoupage-administratif.json`, `cadastre.json` et bascule Orthophoto IGN WMTS).
   - Au zoom cadastral (`>= 13.5`) ou au clic sur une parcelle, `POST /api/map/upgrade-commune/{comm_code}` télécharge le cadastre Etalab de la commune une seule fois et recale automatiquement ses permis au centroïde exact de parcelle.

---

## 5. Pièges API externes & Caches à connaître

### API Tabulaire DiDo (`data.statistiques.developpement-durable.gouv.fr/dido/api/v1`)
- **Un seul opérateur par colonne et par requête** : `COL=gte:X&COL=lte:Y` provoque HTTP 400 (`stringValue.split is not a function`).
- **Booléens (`REC_ARCHI`, `I_*`, `RES_*`)** : `eq:true` renvoie HTTP 400 ; utiliser exclusivement `in:true` / `in:false`.
- **`pageSize`** : valeurs strictement autorisées `{10, 20, 50, 100}`.
- **Divergences de schémas vérifiées entre les 4 fichiers** :
  - `logements` (`NUM_DAU`/`ETAT_DAU`, `142` cols) vs `locaux` (`NUM_DAU`/`ETAT_DAU`, `141` cols) vs `amenager` (`NUM_PA`/`ETAT_PA`, `84` cols) vs `demolir` (`NUM_PD`/`ETAT_PD`, `81` cols).
  - `DESTINATION_PRINCIPALE` : `2` = *Non résidentiel* dans `logements`, mais *Hôtels* dans `locaux`.
  - `SUPERFICIE_TERRAIN` (`amenager`, `demolir`) et `DATE_REELLE_DOC`/`DATE_REELLE_DAACT`/`DR_DEPOT` (`amenager`) sont typées `string` par DiDo (`gte`/`lte` indisponibles côté API → filtrage serveur via `post_predicates`).
  - `demolir` n'a ni `TYPE_DAU`, ni `DATE_REELLE_DOC`, ni `DATE_REELLE_DAACT`.
- **Rate limiting** : sémaphore DiDo fixé à `3` (`MIN_REQUEST_INTERVAL_SECONDS = 0.05s`) avec gestion `Retry-After`. Ne pas augmenter sans tester le taux de 429 sur les histogrammes.

### API Recherche d'Entreprises (`recherche-entreprises.api.gouv.fr`)
- Utilisée sans authentification pour RNE / INPI (`nature_juridique == "6541"` identifie les SCCV).
- Concurrence limitée à `4` et intervalle `0.18s` (~5,5 req/s, sous le quota public ~7 req/s).
- Cache disque `backend/.cache/rne_companies.json` : format `{ "SIREN": { "cached_at": <epoch>, "data": <dict> } }` avec expiration `RNE_CACHE_TTL_SECONDS = 86400` (compatibilité descendante conservée pour d'éventuelles anciennes entrées brutes non enveloppées).

### Préchauffage du cache global `global_facets_{millesime}.json`
- Les comptages globaux des 4 fichiers (`3 071 049` dossiers sur `2013–2026`) sont persistés dans `backend/.cache/global_facets_2026-11.json` (clés `:years`, `:months:{year}`, `:facets:all`).
- Lors d'un changement de millésime, supprimer l'ancien `global_facets_*.json` ou préchauffer le nouveau en appelant `/api/projects/histograms?datasets=...` sur chacun des 4 datasets.

---

## 6. Recettes d'extension courantes

1. **Passer au prochain millésime SDES (ex. `2026-12` — prochaine mise à jour annoncée par DiDo : `30/12/2026`)** :
   - **Important** : l'API DiDo ne conserve que **1 à 2 millésimes glissants** en ligne (`2026-10` est déjà purgé depuis le `2026-12-18`). L'archive `2026-11 vs 2026-10` (`30 366` dossiers) est donc **irremplaçable** : ne jamais supprimer `sitadel_updates.db` ni `gs://cyram-a606c-sitadel-data/sitadel_updates.db.gz`.
   - **Étape A — Capturer le différentiel immédiatement dès parution** :
     - Soit en ligne via `/suivi-actualisation` (auto-sauvegarde `sitadel_updates.db.gz` vers `gs://cyram-a606c-sitadel-data/` en fin de synchro),
     - Soit en local via `uv run --directory backend python scripts/sync_updates.py`.
   - **Étape B — Mettre à jour les référentiels & le code** :
     - Télécharger dans `docs_sdes/` les nouveaux `metadata_*.json`, `swagger_*_{millesime}.json` et `.xls`.
     - Mettre à jour `ACTIVE_MILLESIME`, `AVAILABLE_MILLESIMES`, `TEMPORAL_COVERAGE_END`, `YEAR_MAX` et les noms de fichiers dans `backend/app/core/config.py`.
     - Lancer `uv run --directory backend pytest -v -k "not live"` : si `verify_category_coverage()` échoue sur une nouvelle colonne, l'ajouter explicitement dans `backend/app/dictionaries/category_map.py`.
   - **Étape C — Ré-indexer la carte & préchauffer les facettes globales** :
     - `uv run --directory backend python scripts/index_map_geo.py --from-updates`
     - Supprimer l'ancien `backend/.cache/global_facets_*.json` puis préchauffer le nouveau en appelant `/api/projects/histograms?datasets=...` sur les 4 fichiers.
   - **Étape D — Mettre à jour les snapshots GCS (`gs://cyram-a606c-sitadel-data`)** :
     - Si la synchro/indexation a été faite en local, créer des copies cohérentes via `sqlite3.Connection.backup()` + gzip de `sitadel_updates.db.gz`, `sitadel_map.db.gz` et `global_facets_{MILLESIME}.json.gz`, puis les uploader :
       ```powershell
       gcloud storage cp *.gz gs://cyram-a606c-sitadel-data/ --project cyram-a606c --quiet
       ```
     - **Piège important** : `restore_startup_assets()` ne réécrase jamais un fichier déjà présent sur une instance Cloud Run chaude. Un redéploiement Cloud Run (Étape E) démarre une nouvelle révision fraîche qui recharge automatiquement les nouveaux `.gz` depuis GCS.
   - **Étape E — Pousser, redéployer & vérifier** :
     - `git push origin main` (après contrôle qu'aucun chemin local ni `.db`/`.cache` n'est stagé).
     - `gcloud run deploy sitadel-explorer-api --source . --project cyram-a606c --region europe-west1 --allow-unauthenticated --memory 2Gi --cpu 1 --min-instances 0 --max-instances 1 --no-cpu-throttling --timeout 300 --set-env-vars "SITADEL_NOINDEX=1,SITADEL_GCS_BUCKET=cyram-a606c-sitadel-data" --quiet`
     - Uniquement si le frontend a changé : `npx -y firebase-tools@latest deploy --only hosting:sitadel --project cyram-a606c` *(jamais sans `:sitadel` pour ne pas toucher `cyram.fr` !)*
     - Vérifier `GET /api/health`, `/api/updates/status`, `/api/map/status` et `/robots.txt` (`X-Robots-Tag: noindex, nofollow, noarchive`) sur `https://cyram-sitadel-sdes.web.app`.
2. **Ajouter un nouveau critère de tri ou filtre rapide** :
   - Déclarer dans `SortKey` / `ProjectSearchParams` (`backend/app/schemas/filters.py`), compiler dans `query_compiler.py` (`compile_dataset_query` / `map_order_by`), gérer dans `row_normalizer.py`, puis ajouter la whitelist/option dans `frontend/js/state.js` et `frontend/index.html`.
3. **Notes d'environnement & tests navigateur** :
   - Dans l'éditeur/webview Antigravity, les captures d'écran (`capture`) peuvent échouer tant qu'une `<iframe>` Google Maps cross-origin (`google.com`) est montée dans la modale détail (`SUBFRAME_TREE_UNAVAILABLE`), bien que le DOM et Chrome/Edge natifs fonctionnent normalement. Toujours inspecter les vues principales/tableau/tiroir avant d'ouvrir une carte Google Maps si un screenshot est attendu.
