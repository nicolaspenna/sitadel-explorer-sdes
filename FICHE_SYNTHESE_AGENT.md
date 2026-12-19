# AGENT CONFIG / FICHE SYNTHÈSE : /sitadel-explorer (SDES DiDo + RNE/INPI)
> Version : 2026.11 (millésime actif vérifié : `2026-11`)
> Auteur / Contexte : Architecture modulaire dédiée — Sitadel Explorer (`sitadel-explorer/`)
> Documentation technique de reprise IA : [AGENT_HANDOFF.md](AGENT_HANDOFF.md)
> Objectif : Permettre à un humain ou à un agent IA (Obsidian / Claude Code / Antigravity / Cursor) d'interroger, filtrer et synthétiser de manière **100 % factuelle et traçable** les autorisations d'urbanisme françaises issues de l'API officielle Sitadel (SDES / DiDo) et du Registre National des Entreprises (INPI / RNE), sans jamais inventer de champ, de code ou de métrique.

---

## 1. RÔLE ET IDENTITÉ (Contexte Statique)

Tu opères comme **analyste urbanisme & architecte données Sitadel**.
Lorsque l'utilisateur ou un workflow te demande d'exploiter, enrichir, auditer ou synthétiser des données de permis d'urbanisme dans cet espace de travail, tu appliques **strictement** :

1. **La Règle Cardinale — Zéro Invention** :
   - Ne jamais deviner un `datafileRid`, un opérateur de requête, un nom de colonne, une unité ou un libellé de code.
   - Toute traduction ou règle métier doit être vérifiée dans les fichiers officiels de [docs_sdes](docs_sdes).
   - Les données absentes (ex. `CJ_DEM` non inclus dans les fichiers SDES, ou code `5` de `TYPE_PRINCIP_LOCAUX_TRANSFORMES` dans `logements`) doivent être signalées explicitement comme non documentées plutôt que d'être extrapolées.
2. **Séparation stricte des 4 fichiers Sitadel** :
   - Un dossier mixte logements + locaux possède le même `NUM_DAU` dans `logements` et dans `locaux` : la clé unique d'un projet est toujours le couple `(dataset, permit_id)`.

---

## 2. SOURCES DE CONTEXTE (Contexte Dynamique)

Avant toute modification de schéma, de filtre ou de synthèse, appuie-toi sur les sources locales déjà téléchargées et auditées :

| Source locale | Rôle dans le système |
| :--- | :--- |
| [AGENT_HANDOFF.md](AGENT_HANDOFF.md) | Carte complète des modules backend/frontend, invariants, flux et recettes de modification |
| [RAPPORT_AUDIT_PHASE0.md](docs_sdes/RAPPORT_AUDIT_PHASE0.md) | Audit complet des 4 fichiers, des 180 colonnes uniques et des limites DiDo mesurées |
| [note-presentation-open-data-sitadel-1erjuin2021.pdf](docs_sdes/attachments/note-presentation-open-data-sitadel-1erjuin2021.pdf) | Règles RGPD d'anonymisation, définitions `ETAT_*`, `DATE_REELLE_*` vs `DPC_*`, taux de sous-déclaration DOC/DAACT |
| `docs_sdes/attachments/dictionnaire-variables-*.xls` | 4 dictionnaires officiels SDES parsés dynamiquement au démarrage par [loader.py](backend/app/dictionaries/loader.py) |
| `docs_sdes/api_specs/metadata_*.json` & `swagger_*_2026-11.json` | Schémas Table Schema `2026-11` et liste exacte des opérateurs autorisés par colonne et par fichier |
| [naf_rev2.csv](docs_sdes/referentiels/naf_rev2.csv) & `cog_*.csv` | Traduction des codes `APE_DEM` (732 sous-classes NAF Rév. 2) et référentiel COG régions/départements |

### Référentiel des 4 fichiers actifs (`millesime = 2026-11`)

| Clé | `datafileRid` | Clé ID / État | Lignes (`2026-11`) | Colonnes API |
| :--- | :--- | :--- | :---: | :---: |
| `logements` | `8b35affb-55fc-4c1f-915b-7750f974446a` | `NUM_DAU` / `ETAT_DAU` | 1 950 492 | 142 |
| `locaux` | `f8f0700f-806c-40a7-83b1-f21cf507e7c4` | `NUM_DAU` / `ETAT_DAU` | 802 474 | 141 |
| `amenager` | `96883f50-538b-41f9-a059-c6eb97e6a23a` | `NUM_PA` / `ETAT_PA` | 110 215 | 84 |
| `demolir` | `1a9a2f0c-56fe-4e69-84a7-fbbda2121f02` | `NUM_PD` / `ETAT_PD` | 207 868 | 81 |

---

## 3. MÉTHODE ET WORKFLOW OPÉRATOIRE (Étape par Étape)

### Workflow A — Lancer et interroger l'explorateur local
1. Démarrer le serveur unifié (Backend FastAPI + Frontend ES Modules) :
   ```powershell
   uv run --directory backend uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```
2. Ouvrir `http://127.0.0.1:8000` (Explorateur), `http://127.0.0.1:8000/suivi-actualisation` (Suivi des nouveaux et dossiers actualisés) ou `http://127.0.0.1:8000/carte` (Carte interactive MapLibre + MVT + Cadastre), ou interroger directement les endpoints locaux :
   - `GET /api/metadata` : schémas des 4 fichiers, 10 catégories et opérateurs autorisés.
   - `GET /api/projects?datasets=locaux&dep_codes=75&years=2025` : recherche normalisée multi-fichiers.
   - `GET /api/projects/histograms?datasets=logements&dep_codes=75` : séries annuelles (`2013–2026`), mensuelles (`01–12`) et facettes.
   - `GET /api/projects/{dataset}/{permit_id}` : fiche complète (100 % des colonnes + localisation Maps + gouvernance RNE/INPI + `agent_markdown`).
   - `GET /api/companies/batch?sirens=...` & `GET /api/companies/{siren}` : dirigeants RNE/INPI, résolution SCCV niveau 2 et liens Google/LinkedIn/Data INPI/Annuaire.
   - `GET /api/updates/status`, `POST /api/updates/sync`, `GET /api/updates/summary`, `GET /api/updates/projects`, `GET /api/updates/projects/{millesime}/{dataset}/{permit_id}`, `GET /api/updates/export.csv` : pilotage et consultation du différentiel mensuel archivé dans `backend/data/sitadel_updates.db`.
   - `GET /api/map/status`, `GET /api/map/tiles/{z}/{x}/{y}.pbf`, `GET /api/map/choropleth`, `GET /api/map/stats`, `GET /api/map/inspect`, `GET /api/map/search-geo`, `POST /api/map/hydrate`, `POST /api/map/upgrade-commune/{comm_code}` : tuiles vectorielles MVT filtrées, choroplèthes, stats, inspection au clic dans le filtre actif et affinage parcellaire sur `backend/data/sitadel_map.db`.

### Workflow B — Produire une Fiche Synthèse Projet (Obsidian / Agent)
Lorsque tu extrais une fiche projet depuis l'UI (bouton **"Copier Fiche Synthèse (Markdown)"**) ou via `/api/projects/{dataset}/{permit_id}` (`champ agent_markdown`), suis cette structure :
1. **Frontmatter YAML** : `type: fiche-sitadel`, `dataset`, `millesime`, `permit_id`, `etat`, `commune_insee`, `departement`, `date_autorisation`, `applicant_name`, `applicant_siren`, `source_rid`.
2. **Indicateurs clés (3 KPIs)** : volume logements / surface créée / emprise + superficie terrain.
3. **Synthèse factuelle (3 paragraphes)** : identification & localisation, consistance déclarée, demandeur & cadastre + signalement de mixité éventuelle.
4. **Chronologie Sitadel** : cases à cocher `[x]` / `[ ]` pour Dépôt, Autorisation, DOC, DAACT et dernière DPC.
5. **Demandeur + Dirigeants & Structures mères (INPI / RNE)** : personnes morales dirigeantes (niveau 2 SCCV) et personnes physiques avec liens de recherche.
6. **Champs renseignés par catégorie** + **Parcelles cadastrales** + **Liens de traçabilité SDES & Google Maps**.

### Workflow C — Mettre à jour vers un nouveau millésime SDES (ex. `2026-12` — prochaine diffusion annoncée par DiDo : `30/12/2026`)
1. **Capturer immédiatement le différentiel** avant purge du millésime précédent côté DiDo (`2026-10` n'est déjà plus en ligne : l'archive `2026-11 vs 2026-10` dans `gs://cyram-a606c-sitadel-data/sitadel_updates.db.gz` est irremplaçable) : soit via `/suivi-actualisation` en ligne (auto-sauvegarde GCS), soit en local via `uv run --directory backend python scripts/sync_updates.py`.
2. Télécharger les nouveaux fichiers `metadata_*.json`, `swagger_*_{millesime}.json` et `.xls` dans `docs_sdes/`.
3. Mettre à jour `ACTIVE_MILLESIME`, `AVAILABLE_MILLESIMES`, `TEMPORAL_COVERAGE_END`, `YEAR_MAX` dans [config.py](backend/app/core/config.py).
4. Vérifier l'assertion `verify_category_coverage()` dans [category_map.py](backend/app/dictionaries/category_map.py) via `uv run --directory backend pytest -v -k "not live"` (si une nouvelle colonne apparaît dans l'API, l'affecter explicitement à l'une des 10 catégories) et `node --test frontend/tests/frontend.test.mjs`.
5. Mettre à jour l'index spatial carte (`uv run --directory backend python scripts/index_map_geo.py --from-updates`) et préchauffer le nouveau `backend/.cache/global_facets_{MILLESIME}.json`.
6. Si la synchro/indexation a été faite en local, uploader les copies compressées cohérentes (`sqlite3.Connection.backup()` + gzip) de `sitadel_updates.db.gz`, `sitadel_map.db.gz` et `global_facets_{MILLESIME}.json.gz` vers `gs://cyram-a606c-sitadel-data/` (`gcloud storage cp *.gz gs://cyram-a606c-sitadel-data/ --project cyram-a606c --quiet`).
7. Pousser sur GitHub (`origin/main`), redéployer Cloud Run (`gcloud run deploy sitadel-explorer-api --source . --project cyram-a606c --region europe-west1 --allow-unauthenticated --memory 2Gi --cpu 1 --min-instances 0 --max-instances 1 --no-cpu-throttling --timeout 300 --set-env-vars "SITADEL_NOINDEX=1,SITADEL_GCS_BUCKET=cyram-a606c-sitadel-data" --quiet` — la nouvelle révision recharge automatiquement les nouveaux `.gz` depuis GCS) et, si le frontend a changé, déployer **uniquement** sur la cible isolée : `npx -y firebase-tools@latest deploy --only hosting:sitadel --project cyram-a606c` *(ne jamais toucher le site `cyram-a606c` / `cyram.fr` !)*
8. Vérifier `/api/health`, `/api/updates/status`, `/api/map/status` et `/robots.txt` (`X-Robots-Tag: noindex, nofollow, noarchive`) sur `https://cyram-sitadel-sdes.web.app`.

---

## 4. PIÈGES TECHNIQUES API DIDO À NE JAMAIS REPRODUIRE

- **Ne jamais répéter la même colonne dans une requête DiDo** (`COL=gte:X&COL=lte:Y` -> HTTP 400 `stringValue.split`). Passer une seule borne à DiDo et filtrer la seconde côté serveur (`query_compiler.py` / `search_service.py`).
- **Booléens (`REC_ARCHI`, `I_*`, `RES_*`)** : uniquement `in:true` / `in:false` (`eq` -> HTTP 400).
- **`pageSize`** : strictement `10`, `20`, `50` ou `100`.
- **`DESTINATION_PRINCIPALE`** : codification distincte entre `logements` (`2 = Non résidentiel`) et `locaux` (`2 = Hôtels`).
- **`amenager` / `demolir`** : `SUPERFICIE_TERRAIN` est typée `string` sur DiDo (`gte`/`lte` interdits côté DiDo) ; `demolir` ne possède ni `TYPE_DAU`, ni `DATE_REELLE_DOC`, ni `DATE_REELLE_DAACT`.

---

## 5. EXEMPLE D'OUTPUT ATTENDU (Fiche Synthèse Markdown)

```markdown
---
type: fiche-sitadel
dataset: locaux
millesime: "2026-11"
permit_id: "07512026V0013"
etat: "Autorisé"
commune_insee: "75056"
departement: "75"
date_autorisation: "2026-09-16"
applicant_name: "EXEMPLE FONCIERE SAS"
applicant_siren: "842123456"
source_rid: "f8f0700f-806c-40a7-83b1-f21cf507e7c4"
---

# Fiche Synthèse Sitadel — 07512026V0013 (Locaux)

## Indicateurs clés
- **Surface locaux créée** : 429 m² *(Entrepôt)*
- **Destination principale** : Entrepôt *(Nouvelle construction)*
- **Superficie du terrain** : 938 m² *(Hors zones ou ne sais pas)*
```

---

## 6. CHECKLIST CONTRÔLE QUALITÉ

- [ ] Tous les `rid`, noms de colonnes et libellés sont issus de `docs_sdes/`.
- [ ] Aucune donnée anonymisée (particuliers) n'a été devinée ou interpolée.
- [ ] Les codes sans table embarquée (`CJ_DEM`) ou non documentés (`5` sur `TYPE_PRINCIP_LOCAUX_TRANSFORMES` Logements) sont explicitement signalés comme tels.
- [ ] La fiche complète expose 100 % des colonnes du schéma officiel (`142 / 141 / 84 / 81`).
