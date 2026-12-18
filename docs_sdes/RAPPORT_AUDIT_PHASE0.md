# Rapport d'Audit Technique — Phase 0 (API Sitadel / SDES DiDo)

**Date d'audit :** 16 décembre 2026  
**Millésime actif vérifié :** `2026-11` (couverture temporelle officielle : `2013-01-01` au `2026-10-31`, diffusé le `2026-11-27T07:45:00Z`)  
**Jeu de données parent :** [Liste des permis de construire et autres autorisations d’urbanisme](https://www.statistiques.developpement-durable.gouv.fr/catalogue?page=dataset&datasetId=6513f0189d7d312c80ec5b5b) (`datasetId = 6513f0189d7d312c80ec5b5b`, producteur `CGDD/SDES/SDSLC/BSOLL`, licence `fr-lo`, fréquence mensuelle, prochaine mise à jour annoncée le `2026-12-30`).  
**Statut :** Phase 0 achevée (exploration documentaire, parsing intégral des 4 dictionnaires `.xls` et de la note PDF, analyse des schémas OpenAPI `2026-11`, benchmarks et tests réels sur l'API DiDo). **En attente de validation avant de démarrer les Phases 1 à 3.**

---

## 1. Synthèse des 4 fichiers de données Sitadel vérifiés

Tous les identifiants (`datafileRid`), millésimes, nombres de colonnes et volumétries ci-dessous ont été vérifiés à la fois dans les métadonnées DiDo (`/v1/datasets/6513f0189d7d312c80ec5b5b`, `/v1/datafiles/{rid}`), dans les spécifications Swagger `2026-11`, et par appel réel à `/count?millesime=2026-11`.

| Clé logique | Titre officiel SDES | `datafileRid` | Millésimes disponibles | Lignes (`2026-11`) vérifiées via `/count` | Lignes (`2026-10`) | Colonnes API (`2026-11`) | Variables `.xls` | Params colonnes Swagger |
| :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **`logements`** | Liste des autorisations d'urbanisme créant des logements | `8b35affb-55fc-4c1f-915b-7750f974446a` | `2026-11`, `2026-10` | **1 950 492** | 1 941 999 | **142** | 140 | 144 |
| **`locaux`** | Liste des autorisations d'urbanisme créant des locaux non résidentiels | `f8f0700f-806c-40a7-83b1-f21cf507e7c4` | `2026-11`, `2026-10` | **802 474** | 805 973 | **141** | 141 *(139 uniques)* | 143 |
| **`amenager`** | Liste des permis d'aménager | `96883f50-538b-41f9-a059-c6eb97e6a23a` | `2026-11`, `2026-10` | **110 215** | 109 624 | **84** | 82 | 86 |
| **`demolir`** | Liste des permis de démolir | `1a9a2f0c-56fe-4e69-84a7-fbbda2121f02` | `2026-11`, `2026-10` | **207 868** | 206 223 | **81** | 79 | 83 |
| **Total** | — | 4 fichiers | — | **3 071 049** | 3 063 819 | **180 colonnes uniques** | — | — |

### Liens officiels vérifiés par fichier
- **`logements`** : [Catalogue](https://www.statistiques.developpement-durable.gouv.fr/catalogue?page=datafile&datafileRid=8b35affb-55fc-4c1f-915b-7750f974446a) · [Swagger 2026-11](https://data.statistiques.developpement-durable.gouv.fr/dido/api/v1/datafiles/8b35affb-55fc-4c1f-915b-7750f974446a/swagger.json?millesime=2026-11)
- **`locaux`** : [Catalogue](https://www.statistiques.developpement-durable.gouv.fr/catalogue?page=datafile&datafileRid=f8f0700f-806c-40a7-83b1-f21cf507e7c4) · [Swagger 2026-11](https://data.statistiques.developpement-durable.gouv.fr/dido/api/v1/datafiles/f8f0700f-806c-40a7-83b1-f21cf507e7c4/swagger.json?millesime=2026-11)
- **`amenager`** : [Catalogue](https://www.statistiques.developpement-durable.gouv.fr/catalogue?page=datafile&datafileRid=96883f50-538b-41f9-a059-c6eb97e6a23a) · [Swagger 2026-11](https://data.statistiques.developpement-durable.gouv.fr/dido/api/v1/datafiles/96883f50-538b-41f9-a059-c6eb97e6a23a/swagger.json?millesime=2026-11)
- **`demolir`** : [Catalogue](https://www.statistiques.developpement-durable.gouv.fr/catalogue?page=datafile&datafileRid=1a9a2f0c-56fe-4e69-84a7-fbbda2121f02) · [Swagger 2026-11](https://data.statistiques.developpement-durable.gouv.fr/dido/api/v1/datafiles/1a9a2f0c-56fe-4e69-84a7-fbbda2121f02/swagger.json?millesime=2026-11)

> [!NOTE]
> Les `+2` colonnes API par rapport aux variables uniques des `.xls` correspondent systématiquement à `REG_LIBELLE` et `DEP_LIBELLE`, injectées automatiquement par DiDo via le référentiel COG (`MILLESIME=2022`). Les `+2` paramètres supplémentaires dans Swagger sont les filtres étendus `REG` et `DEP`.

---

## 2. Documents officiels téléchargés & Synthèse méthodologique

Tous les documents officiels ont été téléchargés localement dans `sitadel-explorer/docs_sdes/` (inventaire exact dans `manifest.json`) :

### 2.1 Pièces jointes officielles (`docs_sdes/attachments/`)
1. `dictionnaire-variables-logements-permis-construire-20261027-modification.xls` (72 192 octets, 1 onglet `Variables_Logements`, 140 variables)
2. `dictionnaire-variables-locaux-permis-construire-20261027-modification.xls` (75 264 octets, 1 onglet `Variables_Locaux`, 141 lignes / 139 variables uniques)
3. `dictionnaire-variables-permis-amenager-20261027-modification.xls` (54 272 octets, 1 onglet `Variables_Permis_Aménager`, 82 variables)
4. `dictionnaire-variables-permis-demolir-20261027-modification.xls` (53 248 octets, 1 onglet `Variables_Permis_Démolir`, 79 variables)
5. `note-presentation-open-data-sitadel-1erjuin2021.pdf` (179 545 octets, 7 pages, lue intégralement)

### 2.2 Spécifications API & Référentiels (`docs_sdes/api_specs/` et `docs_sdes/referentiels/`)
- `dido_global_swagger.json` (460 333 octets, OpenAPI 3.0.3 globale de DiDo)
- `dataset_sitadel.json` (456 676 octets)
- `metadata_{logements,locaux,amenager,demolir}.json` et `swagger_{logements,locaux,amenager,demolir}_2026-11.json`
- `cog_regions_2022.csv` (27 zones), `cog_departements_2022.csv` (109 zones), `naf_rev2.csv` (732 sous-classes NAF Rév. 2)

### 2.3 Règles méthodologiques clés (issues de la *Note de présentation* + vérifications `2026-11`)
1. **Périmètre réglementaire et exclusions** :
   - Seules les autorisations ayant fait l'objet d'une **décision favorable ou non-opposition** sont diffusées (les demandes en cours d'instruction, refusées ou abandonnées avant décision sont exclues).
   - Sont également exclues (Note p. 4) les autorisations pour extension d'habitation **sans création de nouveau logement** et les demandes **ne créant pas de surface de plancher**.
   - **Évolution majeure constatée entre la Note (juin 2021) et le millésime `2026-11`** : la Note de 2021 mentionnait l'exclusion provisoire des autorisations antérieures à 2017 ; en réalité, la base `2026-11` couvre bien **2013 à octobre 2026**, comme vérifié via `/count?DATE_REELLE_AUTORISATION=lt:2017-01-01` : **577 772** lignes pré-2017 dans `logements`, **224 562** dans `locaux`, **24 946** dans `amenager` et **43 677** dans `demolir`.
2. **Protection des données personnelles (RGPD / Arrêté du 16 mars 2021)** :
   - Pour les **personnes physiques**, les **entreprises individuelles** selon Sirène et les demandeurs **non retrouvés dans Sirène**, les champs `DENOM_DEM`, `SIREN_DEM`, `SIRET_DEM`, `APE_DEM`, `CJ_DEM` sont retirés (`null`).
   - Le descriptif libre des projets, l'adresse postale exacte du demandeur (hors `CODPOST_DEM` et `LOCALITE_DEM`), le téléphone, l'email et l'identité des architectes sont également retirés.
   - L'adresse et les références cadastrales du **lieu des travaux** ainsi que le numéro d'enregistrement restent diffusés (art. L.311-1 / D.312-1-3 du CRPA).
3. **Cycle de vie d'une ligne & Permis mixtes** :
   - Chaque ligne représente un permis initial enrichi au fil de l'eau par ses événements ultérieurs (modificatifs, DOC, DAACT, retraits/annulations/abandons, corrections d'erreurs).
   - **Unicité & Projets mixtes** : Un même projet créant à la fois des logements et des locaux non résidentiels figure **dans les deux fichiers** (`logements` et `locaux`) avec le **même `NUM_DAU`** (vérifié sur le permis parisien `07510112V0009`, présent dans les deux fichiers avec `SURF_HAB_CREEE = 1137` et `SURF_LOC_CREEE = 150`). En multi-fichiers, la clé d'identification doit donc être le couple `(dataset, permit_id)`.
4. **Dates réelles (`DATE_REELLE_*`) vs Dates de prise en compte (`DPC_*`)** :
   - `DATE_REELLE_*` correspond à la date effective de l'événement (autorisation initiale, ouverture de chantier, achèvement), tandis que `DPC_*` correspond au mois d'enregistrement dans Sitadel (ex. un permis autorisé en décembre transmis en mars reçoit la DPC de février et est diffusé fin mars).
5. **Qualité relative des variables (Note p. 6–7 & Dictionnaires)** :
   - Fiabilité élevée : destinations/surfaces créées, nombre de logements créés, lieu des travaux, nature du projet complétée.
   - Lacunes documentées : `SUPERFICIE_TERRAIN` manquante sur ~15 % des PC ; suivi post-autorisation incomplet (~15 % des mises en chantier, ~1/3 des DAACT et ~50 % des annulations ne remontent jamais) ; `ZONE_OP`, `REC_ARCHI`, `NB_NIV_MAX`, `UTILISATION`, `NB_LGT_DEMOLIS` et aides financières (`NB_LGT_PRET_LOC_SOCIAL`, `NB_LGT_ACC_SOC_HORS_PTZ`, `NB_LGT_PTZ`) explicitement signalés comme insuffisamment ou moyennement renseignés dans les dictionnaires.

---

## 3. Cartographie complète des colonnes (180 colonnes uniques)

L'union des schémas `2026-11` des 4 fichiers totalise **180 colonnes uniques** :
- **79 colonnes communes aux 4 fichiers**
- **3 colonnes partagées par 3 fichiers** (`logements`, `locaux`, `amenager` — absentes de `demolir`)
- **25 colonnes partagées par 2 fichiers** (`logements` et `locaux`)
- **73 colonnes spécifiques à un seul fichier** (`logements` : 35 ; `locaux` : 34 ; `amenager` : 2 ; `demolir` : 2)

### 3.1 Colonnes communes aux 4 fichiers (79 colonnes)

| Bloc | Colonnes exactes | Nb | Types API / Observations |
| :--- | :--- | :---: | :--- |
| **Territoire & Adresse terrain** | `REG_CODE`, `REG_LIBELLE`, `DEP_CODE`, `DEP_LIBELLE`, `COMM`, `ADR_NUM_TER`, `ADR_LIBVOIE_TER`, `ADR_LIEUDIT_TER`, `ADR_LOCALITE_TER`, `ADR_CODPOST_TER` | 10 | Toutes `string`. `COMM` = code commune au dépôt (non recodifié COG courant). |
| **Parcelles cadastrales** | `SEC_CADASTRE1`..`SEC_CADASTRE25`, `NUM_CADASTRE1`..`NUM_CADASTRE25` | 50 | `SEC_CADASTRE*` en `string`. `NUM_CADASTRE*` bascule de `string` à `integer` selon le fichier (voir §3.5). |
| **Dates & Collecte** | `AN_DEPOT`, `DR_DEPOT`, `DATE_REELLE_AUTORISATION`, `DPC_AUT`, `DPC_DERN` | 5 | `AN_DEPOT` (`integer`, 4 chiffres), `DATE_REELLE_AUTORISATION` (`date`), `DPC_AUT` (`string` `YYYY-MM`). `DR_DEPOT` et `DPC_DERN` varient selon fichier (voir §3.5). |
| **Demandeur** | `APE_DEM`, `CJ_DEM`, `DENOM_DEM`, `SIREN_DEM`, `SIRET_DEM`, `CODPOST_DEM`, `LOCALITE_DEM` | 7 | `CJ_DEM` (`integer`), les autres (`string`). Renseignés hors anonymisation personnes physiques. |
| **Procédure & Terrain** | `REC_ARCHI`, `ZONE_OP`, `AGRIVOLTAIQUE`, `EMPRISE_SOL_AVANT`, `EMPRISE_SOL_CREEE`, `EMPRISE_SOL_SUPPRIMEE`, `SUPERFICIE_TERRAIN` | 7 | `REC_ARCHI` (`boolean`), `ZONE_OP` (`integer`), `AGRIVOLTAIQUE` (`integer` 0/1/null), `EMPRISE_SOL_*` (`number` en m²). `SUPERFICIE_TERRAIN` varie entre `number` et `string` (voir §3.5). |

### 3.2 Colonnes partagées par 3 fichiers (`logements` + `locaux` + `amenager`) — 3 colonnes
- `DATE_REELLE_DOC` (`date` dans Logements/Locaux, `string` dans Aménager) — Date réelle d'ouverture de chantier
- `DATE_REELLE_DAACT` (`date` dans Logements/Locaux, `string` dans Aménager) — Date réelle d'achèvement des travaux
- `DPC_DOC` (`string` `YYYY-MM`) — Mois de prise en compte de l'ouverture de chantier

### 3.3 Colonnes partagées par 2 fichiers (`logements` + `locaux`) — 25 colonnes
- **Identification & suivi DAU (3)** : `TYPE_DAU` (`string`), `NUM_DAU` (`string`, 13 car.), `ETAT_DAU` (`integer`)
- **Qualification projet & bâti (9)** : `NATURE_PROJET_DECLAREE` (`integer`), `NATURE_PROJET_COMPLETEE` (`integer`), `DESTINATION_PRINCIPALE` (`integer` — **attention : codification distincte entre les deux fichiers !**), `TYPE_TRANSFO_PRINCIPAL` (`integer`), `TYPE_PRINCIP_LOCAUX_TRANSFORMES` (`integer`), `I_EXTENSION` (`boolean`), `I_SURELEVATION` (`boolean`), `I_NIVSUPP` (`boolean`), `NB_NIV_MAX` (`integer`)
- **Surfaces de plancher Habitation & Total Locaux (10)** : `SURF_HAB_AVANT`, `SURF_HAB_CREEE`, `SURF_HAB_ISSUE_TRANSFO`, `SURF_HAB_DEMOLIE`, `SURF_HAB_TRANSFORMEE`, `SURF_LOC_AVANT`, `SURF_LOC_CREEE`, `SURF_LOC_ISSUE_TRANSFO`, `SURF_LOC_DEMOLIE`, `SURF_LOC_TRANSFORMEE` (toutes `number`, en m² d'après libellés `.xls`, unité API marquée `s/u`)
- **Surfaces transformées d'autres destinations (3)** : `SURF_COM_TRANSFORMEE`, `SURF_AGR_TRANSFORMEE`, `SURF_PUB_TRANSFORMEE` (`number`)

### 3.4 Colonnes spécifiques à 1 seul fichier (73 colonnes)
- **`logements` uniquement (35 colonnes)** :
  - *Typologie & occupation (3)* : `TYPE_PRINCIP_LOGTS_CREES` (`integer`), `UTILISATION` (`integer`), `RES_PRINCIP_OU_SECOND` (`integer`)
  - *Annexes (6)* : `TYP_ANNEXE` (`integer`), `I_PISCINE`, `I_GARAGE`, `I_VERANDA`, `I_ABRI_JARDIN`, `I_AUTRE_ANNEXE` (`boolean`)
  - *Résidences spécifiques (8)* : `RESIDENCE` (`integer`), `RES_PERS_AGEES`, `RES_ETUDIANTS`, `RES_TOURISME`, `RES_HOTEL_SOCIALE`, `RES_SOCIALE`, `RES_HANDICAPES`, `RES_AUTRE` (`boolean`)
  - *Comptages de logements (17)* : `NB_LGT_TOT_CREES`, `NB_LGT_IND_CREES`, `NB_LGT_COL_CREES`, `NB_LGT_INDIV_PURS`, `NB_LGT_INDIV_GROUPES`, `NB_LGT_RES`, `NB_LGT_COL_HORS_RES`, `NB_LGT_DEMOLIS`, `NB_LGT_1P`, `NB_LGT_2P`, `NB_LGT_3P`, `NB_LGT_4P`, `NB_LGT_5P`, `NB_LGT_6P_PLUS`, `NB_LGT_PRET_LOC_SOCIAL`, `NB_LGT_ACC_SOC_HORS_PTZ`, `NB_LGT_PTZ` (`integer`)
  - *Surface transformée résiduelle (1)* : `SURF_AUTR_TRANSFORMEE` (`number`)
- **`locaux` uniquement (34 colonnes)** :
  - *Attributs spécialisés (2)* : `NB_CHAMBRES` (`integer`), `TYPE_SERVICE_PUBLIC` (`integer`)
  - *Destinations principales hors transformation (12)* : `SURF_AGR_{AVANT,CREEE,ISSUE_TRANSFO,DEMOLIE}`, `SURF_COM_{AVANT,CREEE,ISSUE_TRANSFO,DEMOLIE}`, `SURF_PUB_{AVANT,CREEE,ISSUE_TRANSFO,DEMOLIE}` (`number`)
  - *Sous-destinations détaillées (20)* : `SURF_HEB_*` (Hôtels), `SURF_BUR_*` (Bureaux), `SURF_IND_*` (Industrie), `SURF_ENT_*` (Entrepôt) déclinées chacune en `_AVANT`, `_CREEE`, `_ISSUE_TRANSFO`, `_DEMOLIE`, `_TRANSFORMEE` (`number`)
- **`amenager` uniquement (2 colonnes)** : `NUM_PA` (`string`, équivalent de `NUM_DAU`), `ETAT_PA` (`integer`, équivalent de `ETAT_DAU`)
- **`demolir` uniquement (2 colonnes)** : `NUM_PD` (`string`, équivalent de `NUM_DAU`), `ETAT_PD` (`integer`, équivalent de `ETAT_DAU`)

### 3.5 Écarts constatés entre Dictionnaires `.xls` et API `2026-11` (critiques pour le code)
1. **Colonnes absentes des `.xls`** : `REG_LIBELLE` et `DEP_LIBELLE` existent uniquement dans l'API (enrichissement COG DiDo).
2. **Doublon dans le `.xls` Locaux** : `SEC_CADASTRE23` et `NUM_CADASTRE23` apparaissent deux fois dans `dictionnaire-variables-locaux-permis-construire-20261027-modification.xls` (141 lignes de variables pour 139 variables uniques).
3. **`AN_DEPOT`** : Les `.xls` indiquent `Alphanumérique, 2 caractères` ; l'API renvoie en réalité un **entier à 4 chiffres** (`2014`, `2026`). (Vérifié : `AN_DEPOT=eq:26` renvoie 0 résultat, `AN_DEPOT=eq:2026` en renvoie 223 sur Paris Locaux).
4. **Format de `DPC_AUT`, `DPC_DOC`, `DPC_DERN`** : Les observations `.xls` citent `"202102"`, mais l'API renvoie `"2015-07"` (`string`, format `YYYY-MM`), **SAUF `DPC_DERN` dans `demolir`** qui est typé `integer` sans tiret (`201412`, `202609`).
5. **Booléens (`REC_ARCHI`, `I_*`, `RES_*`)** : Les `.xls` décrivent `1 si oui, 0 si non` ; l'API renvoie `true` / `false` (`boolean`) et n'accepte que les opérateurs `in` / `nin`.
6. **`TYPE_DAU` (`logements`, `locaux`)** : Les `.xls` listent uniquement `PC` et `DP` dans les modalités, mais l'API contient aussi réellement `PA` (`755` lignes dans Logements, `2 350` dans Locaux) et `PD` (`23` lignes dans Logements, `7` dans Locaux).
7. **Collision sémantique sur `DESTINATION_PRINCIPALE`** :
   - Dans **`logements`** : `1 = logements`, `2 = non résidentiel`
   - Dans **`locaux`** : `1 = habitation`, `2 = hôtels`, `3 = bureaux`, `4 = commerce`, `6 = industrie`, `7 = agriculture`, `8 = entrepôt`, `9 = service public ou d'intérêt collectif`
   -> Le dictionnaire de traduction backend doit impérativement être **paramétré par dataset** !
8. **Code `5` non documenté dans `TYPE_PRINCIP_LOCAUX_TRANSFORMES` (`logements`)** : L'API expose la valeur `5` dans `availableValues` de `logements` (`[null, 7, 8, 1, 9, 3, 5, 6, 4]`), mais ni `dict_logements.xls` ni `dict_locaux.xls` ne définissent le code `5` (ils passent de `4 = commerce` à `6 = industrie`). Conformément à la règle zéro invention, le backend affichera `Code 5 (non documenté dans le dictionnaire SDES)`.
9. **Divergences de typage Table Schema entre fichiers** :
   - Dans `amenager`, `DATE_REELLE_DOC`, `DATE_REELLE_DAACT`, `DR_DEPOT` et `SUPERFICIE_TERRAIN` sont typés **`string`** (et non `date`/`number`), ce qui retire les opérateurs `gt/gte/lt/lte` sur ces colonnes pour ce fichier.
   - Dans `demolir`, `SUPERFICIE_TERRAIN` est également typé **`string`** (`"0"`, `"1887"`).
   - `NUM_CADASTREk` passe de `string` à `integer` à partir de `NUM_CADASTRE7` (`logements`), `NUM_CADASTRE9` (`locaux`), `NUM_CADASTRE5` (`amenager`) et `NUM_CADASTRE4` (`demolir`).
10. **Unités API vs libellés** : Dans les métadonnées API, les surfaces (`SURF_*`, `EMPRISE_SOL_*`, `SUPERFICIE_TERRAIN`) ont `"unit": "s/u"`, alors que les descriptions des `.xls` mentionnent explicitement `m²` pour `EMPRISE_SOL_*` et `SUPERFICIE_TERRAIN` et « Surface de plancher » (historiquement m²) pour `SURF_*`.

### 3.6 Inventaire des nomenclatures et référentiels
- **Tables embarquées dans les 4 `.xls` (100 % couvertes)** : `TYPE_DAU`, `ETAT_DAU`/`ETAT_PA`/`ETAT_PD`, `AGRIVOLTAIQUE`, `ZONE_OP`, `NATURE_PROJET_DECLAREE`, `NATURE_PROJET_COMPLETEE`, `DESTINATION_PRINCIPALE` (séparée Logements vs Locaux), `TYPE_PRINCIP_LOGTS_CREES`, `TYPE_TRANSFO_PRINCIPAL`, `TYPE_PRINCIP_LOCAUX_TRANSFORMES`, `UTILISATION`, `RES_PRINCIP_OU_SECOND`, `TYP_ANNEXE`, `RESIDENCE`, `TYPE_SERVICE_PUBLIC`, plus les 16 indicateurs booléens (`REC_ARCHI`, `I_*`, `RES_*`).
- **Référentiels officiels DiDo accessibles via API** :
  - **COG** (`/v1/referentiels/cog`) : régions (`27`), départements (`109`), communes (`35 113` en 2022 ; millésimes disponibles jusqu'à **`2024`**).
  - **NAF Rév. 2** (`/v1/referentiels/naf`, téléchargé dans `naf_rev2.csv`) : `732` codes sous-classes au format exact avec point (`84.11Z`, `41.20A`) correspondant 1:1 à `APE_DEM`.
- **Nomenclature externe NON fournie par SDES ni DiDo** :
  - **`CJ_DEM`** (Catégorie juridique du répertoire Sirène Insee, ex. `6540`, `7346`, `5599`). Aucun fichier de nomenclature CJ n'est présent dans les pièces jointes Sitadel ni dans `/v1/referentiels` de DiDo. Conformément à la règle **zéro invention**, le code brut `CJ_DEM` sera affiché tel quel avec la mention explicite *"Code Catégorie Juridique INSEE/Sirène (référentiel externe non fourni par l'API SDES)"* (à moins que tu souhaites que j'intègre en Phase 1 le référentiel officiel INSEE des catégories juridiques si tu l'autorises explicitement).

---

## 4. Proposition de regroupement logique par catégories métier (100 % des 180 variables)

Les **180 colonnes** ont été réparties de manière bijective (vérifiée algorithmiquement : 0 doublon, 0 oubli) en **10 catégories métier** utilisables à la fois pour les **filtres avancés**, les **blocs/onglets de la fiche exhaustive** et la **normalisation multi-fichiers** :

| # | Catégorie | Nb cols | Fichiers concernés | Contenu exact |
| :-: | :--- | :---: | :--- | :--- |
| 1 | **Identification & Procédure** | 10 | Tous (normalisation ID/État) | `NUM_DAU`/`NUM_PA`/`NUM_PD`, `TYPE_DAU`, `ETAT_DAU`/`ETAT_PA`/`ETAT_PD`, `AN_DEPOT`, `REC_ARCHI`, `ZONE_OP` |
| 2 | **Localisation & Adresse du terrain** | 10 | Tous | `REG_CODE`, `REG_LIBELLE`, `DEP_CODE`, `DEP_LIBELLE`, `COMM`, `ADR_NUM_TER`, `ADR_LIBVOIE_TER`, `ADR_LIEUDIT_TER`, `ADR_LOCALITE_TER`, `ADR_CODPOST_TER` |
| 3 | **Références cadastrales** | 50 | Tous | `SEC_CADASTRE1..25`, `NUM_CADASTRE1..25` *(dans la fiche : regrouper en tableau propre des parcelles non vides, tout en exposant les 50 champs si "Afficher champs vides" est actif)* |
| 4 | **Calendrier & Suivi Sitadel** | 7 | Tous (DOC/DAACT absents de Démolir) | `DR_DEPOT`, `DATE_REELLE_AUTORISATION`, `DATE_REELLE_DOC`, `DATE_REELLE_DAACT`, `DPC_AUT`, `DPC_DOC`, `DPC_DERN` |
| 5 | **Demandeur / Maître d'ouvrage** | 7 | Tous | `DENOM_DEM`, `SIREN_DEM`, `SIRET_DEM`, `CJ_DEM`, `APE_DEM`, `CODPOST_DEM`, `LOCALITE_DEM` |
| 6 | **Terrain, Emprise au sol & Énergie** | 5 | Tous | `SUPERFICIE_TERRAIN`, `EMPRISE_SOL_AVANT`, `EMPRISE_SOL_CREEE`, `EMPRISE_SOL_SUPPRIMEE`, `AGRIVOLTAIQUE` |
| 7 | **Nature du projet, Transformations & Bâti** | 9 | Logements, Locaux | `NATURE_PROJET_DECLAREE`, `NATURE_PROJET_COMPLETEE`, `DESTINATION_PRINCIPALE`, `TYPE_TRANSFO_PRINCIPAL`, `TYPE_PRINCIP_LOCAUX_TRANSFORMES`, `I_EXTENSION`, `I_SURELEVATION`, `I_NIVSUPP`, `NB_NIV_MAX` |
| 8 | **Logements — Typologie, Annexes, Résidences & Financements** | 34 | Logements | `TYPE_PRINCIP_LOGTS_CREES`, `UTILISATION`, `RES_PRINCIP_OU_SECOND`, `TYP_ANNEXE`, `I_*` (5), `RESIDENCE`, `RES_*` (7), `NB_LGT_*` (17) |
| 9 | **Surfaces de plancher — Habitation & Total Locaux** | 11 | Logements, Locaux (`SURF_AUTR_TRANSFORMEE` Logements seul) | `SURF_HAB_{AVANT,CREEE,ISSUE_TRANSFO,DEMOLIE,TRANSFORMEE}`, `SURF_LOC_{AVANT,CREEE,ISSUE_TRANSFO,DEMOLIE,TRANSFORMEE}`, `SURF_AUTR_TRANSFORMEE` |
| 10 | **Locaux non résidentiels — Détail par destination** | 37 | Locaux | `NB_CHAMBRES`, `TYPE_SERVICE_PUBLIC`, `SURF_AGR_*` (4), `SURF_COM_*` (4), `SURF_PUB_*` (4), `SURF_HEB_*` (5), `SURF_BUR_*` (5), `SURF_IND_*` (5), `SURF_ENT_*` (5) |

### Déclinaison UX proposée (Frontend Phase 2)
- **Barre de recherche rapide (haut de page)** :
  - Sélecteur de fichier(s) : *Logements*, *Locaux*, *Aménagement*, *Démolition* (ou *Tous* avec normalisation).
  - Localisation (autocomplétion sur régions/départements/communes via COG + recherche directe par code postal `ADR_CODPOST_TER`).
  - Période (`DATE_REELLE_AUTORISATION` : raccourcis *Dernier mois connu, Année en cours, 12 derniers mois, 2024, 2023...* + plage personnalisée).
  - Critère clé dynamique selon le fichier : `ETAT_*` (tous), `NB_LGT_TOT_CREES` (Logements), `SURF_LOC_CREEE` / `DESTINATION_PRINCIPALE` (Locaux), `SUPERFICIE_TERRAIN` / `EMPRISE_SOL_SUPPRIMEE` (Aménagement / Démolition).
- **Tiroir de filtres avancés** : n'affiche que les catégories/variables pertinentes au(x) fichier(s) actif(s), respectant dynamiquement les opérateurs réellement autorisés par Swagger sur chaque colonne.
- **Vues Vignettes / Lignes & "Grouper par"** : champs normalisés (`dataset`, `permit_id`, `permit_type`, `status`, `auth_date`, `location_label`, `commune_name`, `dep_label`, `applicant_name`, `key_metric_primary`, `key_metric_secondary`), avec regroupement visuel possible par **Type de fichier**, **État d'avancement**, **Département / Commune**, **Année d'autorisation / dépôt**, ou **Nature / Destination du projet**.
- **Fiche projet exhaustive** : affichage structuré sur les 10 catégories (81 à 142 champs selon fichier), toggle *"Masquer / Afficher les champs vides"*, badge code brut + libellé officiel + unité, et accordéon JSON brut.

---

## 5. Résultats des tests API en conditions réelles & Limites techniques

Tests exécutés sur `https://data.statistiques.developpement-durable.gouv.fr/dido/api/v1` (millésime `2026-11`).

### 5.1 Endpoints et latences mesurées
- `GET /datafiles/{rid}/count?millesime=2026-11` : **76–248 ms** (sans filtre), **704–3 266 ms** (avec filtres `eq`, `in`, `contains`, `gte`).
- `GET /datafiles/{rid}/page?...` : **142–510 ms** (page 1), **164–222 ms** même en pagination profonde (`page=5000&pageSize=20`), **1 163–3 282 ms** avec `orderBy=-DATE_REELLE_AUTORISATION`. Retourne uniquement `{"page": [...]}` (pas de `total`).
- `GET /datafiles/{rid}/rows?...` : retourne `{total, page, pageSize, data, firstPage, previousPage, nextPage, lastPage}` mais prend **2 250–2 621 ms** sur les tests comparables (`pageSize=10..100` sur `DEP_CODE=eq:75`). **Recommandation** : exécuter `/page` (avec `columns=` optionnel en liste, ou complet en fiche) + `/count` en parallèle avec cache TTL sur `/count`.
- `GET /referentiels/cog` : **285 ms** (total 35 113 communes 2022), **426–759 ms** en recherche `LOWER_NAME=contains:...`. Millésime max = `2024`. `LOWER_NAME=contains:evry` est **insensible aux accents et à la casse** (trouve *Évry* et *Chevry*), alors que `contains:évry` restreint aux formes accentuées.
- `GET /referentiels/naf` : **133 ms** (`732` lignes au total — peut être préchargé entièrement au démarrage du backend).
- **En-têtes HTTP** : `Server: DiDo Web Server`, `Cache-Control: private`, `ETag` présent. Aucun en-tête `X-RateLimit-*` retourné lors des requêtes normales ; néanmoins, rester modéré sur les rafales (max ~4–5 requêtes parallèles).

### 5.2 Limites techniques critiques identifiées (prouvées par tests live)

| Limite constatée | Preuve / Réponse API observée | Impact & Stratégie d'architecture |
| :--- | :--- | :--- |
| **`pageSize` strictement énuméré** | `pageSize=3` et `pageSize=200` renvoient **HTTP 400** : *"doit avoir une des valeurs autorisées (10, 20, 50, 100)"* | Le backend interrogera DiDo uniquement avec `pageSize ∈ {10, 20, 50, 100}` (et re-découpera si l'UI demande une taille intermédiaire ou fusionne plusieurs fichiers). |
| **Impossible de passer 2 bornes sur une même colonne** | • `DATE_REELLE_AUTORISATION=gte:2026-01-01&DATE_REELLE_AUTORISATION=lte:2026-03-31` -> **HTTP 400** `stringValue.split is not a function or its return value is not iterable`<br>• `gte:2026-01-01,lte:2026-03-31` -> ignore silencieusement `lte` (renvoie `413` = même total que `gte` seul)<br>• `between:...` / `;` -> **HTTP 400** | **Contournement propre côté backend** : lorsqu'une plage `[min, max]` est demandée sur une colonne (ex. dates ou surfaces), envoyer la borne la plus sélective (ou exploiter un tri `orderBy` + arrêt dès dépassement de l'autre borne), puis appliquer la seconde borne côté serveur en plafonnant proprement le balayage et en prévenant l'UI si un volume très large impose un filtrage partiel. *(Note : pour un mois exact, `contains:YYYY-MM` fonctionne en HTTP 200 sur les colonnes `date` !)* |
| **`withinCogZones` en erreur serveur** | `DEP=withinCogZones:dpt:75@2022` et `DEP=withinCogZones:75` -> **HTTP 500** (`Cannot read properties of null`) | Ne pas utiliser `REG`/`DEP` `withinCogZones` ; filtrer systématiquement via `REG_CODE`, `DEP_CODE`, `COMM`, `ADR_CODPOST_TER`. |
| **Opérateurs booléens restreints** | `REC_ARCHI=eq:true` -> **HTTP 400** (*types autorisés `in, nin`*) | Toujours traduire les filtres booléens en `in:true` / `in:false`. |
| **Typage `string` sur dates/surfaces d'Aménager et Démolir** | `amenager` (`DATE_REELLE_DOC`, `DATE_REELLE_DAACT`, `DR_DEPOT`, `SUPERFICIE_TERRAIN`) et `demolir` (`SUPERFICIE_TERRAIN`, `DPC_DERN` entier) n'acceptent pas les mêmes opérateurs que `logements`/`locaux` | Le module backend `filters.py` / `search_service.py` validera les opérateurs par fichier d'après les schémas Swagger exacts de `2026-11`. |
| **Anomalies de données source** | Présence ponctuelle de mojibake historique (`"VILLEFRANCHE-SUR-SAAÃ‚Â”NE"`) et d'une date `2026-12-22` au-delà de `temporal_coverage.end` (`2026-10-31`) | Prévoir un nettoyage UTF-8 / affichage tolérant sans altérer les données brutes JSON, et gérer les dates extrêmes sans plantage. |
| **Pas de recherche plein texte globale multi-colonnes** | Chaque filtre porte sur une colonne précise (`contains` est insensible à la casse mais par colonne) | Pour la barre de recherche textuelle libre (numéro de permis, demandeur, voie, commune), router intelligemment selon le format saisi (ex. 13 car. -> `NUM_DAU`/`NUM_PA`/`NUM_PD`, 5 chiffres -> `ADR_CODPOST_TER`/`COMM`, 9/14 chiffres -> `SIREN_DEM`/`SIRET_DEM`, sinon recherche `DENOM_DEM` ou `ADR_LOCALITE_TER`). |

---

## 6. Architecture cible proposée pour Phases 1–3 (à valider)

1. **Emplacement dédié (sans modifier `index.html` existant à la racine du workspace)** :
   - `c:\Users\npenn\Documents\Marcy\Admin\calc-tradeify\sitadel-explorer\` contenant :
     - `docs_sdes/` (déjà en place)
     - `backend/` (Python **FastAPI** + `httpx` async + Pydantic v2, géré via `uv` sur Python 3.14 déjà installés)
     - `frontend/` (HTML5 / CSS3 / JavaScript ES Modules natifs sans bundler lourd : `index.html`, `css/`, `js/api.js`, `js/state.js`, `js/filters.js`, `js/results.js`, `js/detailDrawer.js`)
   - Service unifié en local sur **`http://localhost:8000`** (FastAPI sert à la fois `/api/*` et les fichiers statiques du frontend -> zéro souci CORS et un seul démarrage simple).

2. **Points à valider avant que je commence la Phase 1** :
   - **Validation du regroupement en 10 catégories** et de la **sélection des filtres barre rapide / colonnes Vignettes & Lignes**.
   - **Stratégie sur les plages `[min, max]`** (liée à la limitation DiDo `1 opérateur par colonne`) : valides-tu l'approche combinant borne API + filtrage backend borné (avec indication transparente du mode utilisé) ?
   - **`CJ_DEM` (Catégories Juridiques Sirène)** : préfères-tu afficher strictement le code brut avec la mention *"Nomenclature INSEE Sirène (non fournie dans les fichiers SDES)"* (zéro source externe), ou m'autorises-tu à embarquer aussi la table officielle INSEE des catégories juridiques en Phase 1 ?
   - **Mode multi-fichiers** : en recherche simultanée sur plusieurs fichiers (ex. Logements + Locaux), souhaites-tu une fusion triée avec pagination par page récupérée sur les fichiers sélectionnés (sachant que les permis mixtes apparaîtront avec leur badge fichier respectif) ?

**J'attends ta validation de ce rapport d'audit pour démarrer la Phase 1 (Backend) et la Phase 2 (Frontend).**
