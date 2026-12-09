# DROPMASTER — plateforme locale (version 1.0.0)

Logiciel local de gestion dropshipping. **Python + FastAPI + SQLite**. Les
tests de connexion d'une boutique configurée contactent son API réelle.

La version applicative unique est déclarée dans `app/__init__.py`.

## Lancer

Double-clique sur **`lancer.bat`** → http://127.0.0.1:8010

Ou en ligne de commande :

```powershell
python -m pip install -r requirements.txt
python run.py
```

Sous Windows, si `python` est un alias cassé, utilise le chemin réel :
`%LOCALAPPDATA%\Programs\Python\Python314\python.exe run.py`

## Interface 1.0 locale

La navigation contient les modules Dashboard, Commandes, Boutiques, Fournisseurs,
Produits, Recherche, Trending, Finance, Ads, Assistant, AI Studio, Support,
Automatisations, Comptes, Surveillance, Synchronisation, Tâches, Notifications,
Erreurs et Sauvegardes.

Ces modules sont locaux et vérifiés. Les sources externes restent distinguées :
Shopify reste simulé hors environnement réel, WooCommerce utilise REST avec des
identifiants autorisés, et Amazon/eBay/TikTok/AliExpress nécessitent des comptes
sandbox ou test avant toute validation réelle.

## Comptes locaux

Sans compte configuré, l'application reste ouverte uniquement sur
`127.0.0.1`. Dès qu'un utilisateur est créé, l'ouverture de session peut être
forcée avec `DROPMASTER_REQUIRE_LOGIN=1`. Les mutations utilisent un cookie de
session HttpOnly, SameSite Strict, protégé par signature locale.

## Validation Shopify réelle

Pour exécuter le test réel Shopify dans GitHub Actions:

1. Utiliser une boutique test autorisée (boutique Shopify Partner ou boutique de
   développement/test).
2. Dans Shopify Admin, ouvrir **Settings > Apps and sales channels >
   Develop apps**.
3. Créer une app de test puis configurer les Admin API scopes nécessaires:
   `read_products`, `write_products`, `read_inventory`, `write_inventory`,
   `read_orders`, et une portée d'expédition si fulfillment doit être testé.
4. Installer l'app sur la boutique test.
5. Copier le jeton Admin API obtenu lors de l'installation. Il commence
   généralement par `shpat_` pour les anciens jetons hors flux expiring.
6. Copier le domaine complet de la boutique test:
   `ma-boutique-test.myshopify.com`.
7. Dans GitHub: **Settings > Secrets and variables > Actions**, ajouter:
   - `SHOPIFY_TEST_DOMAIN`
   - `SHOPIFY_TEST_TOKEN`
8. Pour un test réel depuis GitHub, lancer **DropMaster CI** manuellement et
   activer l'option `run_shopify_real`. Les tests unitaires automatiques ne
   nécessitent pas les credentials.

Ne jamais coller le jeton dans le dépôt, dans le README, dans un commit ou dans
ce chat. Les runners GitHub hébergés ont des IP de sortie dynamiques; si l'app
Shopify utilise une IP allowlist, lance plutôt `.\scripts\test-shopify.ps1`
depuis une machine autorisée. Le script demande le jeton sans l'afficher et
l'efface de l'environnement du processus après le test.

Référence officielle Shopify:
https://shopify.dev/docs/apps/build/authentication-authorization/access-tokens
https://shopify.dev/docs/apps/build/dev-dashboard/ip-allowlist

## Ce que fait le Sprint 1

| Module | État | Détail |
|---|---|---|
| Dashboard | ✅ | KPI, alertes, derniers imports, dernières erreurs |
| Boutiques | ✅ | CRUD et tests de connexion ; les intégrations hors Shopify ne sont pas validées en production |
| Fournisseurs | ✅ | CRUD, connecteurs déclarés, clé API chiffrée |
| Import CSV | ✅ | mapping auto ou manuel, doublons, brouillons, traçabilité ligne par ligne |
| Tarification | ✅ | formule AutoDS `S = (C + C×M + P) / (1 − F) + K`, règles, simulateur |
| Produits & brouillons | ✅ | liste, recalcul de prix, export Shopify |
| Sauvegarde | ✅ | Archive chiffrée, restauration avec filet de sécurité |
| Erreurs & logs | ✅ | table `error_logs` + `data/logs/app.log` (rotation 5 × 2 Mo) |

## Les trois exigences du Sprint 1

### 1. Identifiants chiffrés

- AES-256-GCM, clé 32 octets dans `data/secret.key` (droits restreints).
- Le jeton n'est **jamais** affiché dans l'interface, ni dans un log, ni dans un export.
- Les logs passent par `redact()` qui neutralise `shpat_…`, `Bearer …` et les JWT.
- Variable d'environnement `DROPMASTER_KEY` possible (base64url, 32 octets) pour ne pas stocker la clé sur disque.

### 2. Importations traçables et sans doublons

- Chaque import crée un `import_jobs` : fichier, mapping, compteurs, état, date de fin.
- Chaque ligne crée un `import_rows` : `created` / `updated` / `skipped_duplicate` / `error` + message.
- Déduplication sur `(supplier_id, external_id)` **et** à l'intérieur du fichier.
- Un réimport met à jour le coût et écrit un `price_history` seulement si le coût change.
- Un import ne publie jamais : il crée un `draft`.

### 3. Erreurs exploitables

- Table `error_logs` : portée (`import`, `connector`, `pricing`, `backup`…), gravité, code, message, contexte JSON.
- Fichier `data/logs/app.log` avec rotation.
- Écran **Erreurs & logs** + bloc sur le dashboard.

## Architecture extensible

```
app/
  main.py          routes FastAPI
  db.py            SQLite + schéma
  security.py      chiffrement / masquage / redaction
  pricing.py       moteur de prix + règles
  importer.py      pipeline CSV
  export.py        export Shopify
  backup.py        sauvegarde / restauration
  errors.py        logs fichier + base
  views.py         rendu HTML
  connectors/
    store_base.py      contrat commun des boutiques
    shopify.py         Shopify Admin API (test réel)
    others.py          eBay / Amazon / Facebook (squelettes honnêtes)
    supplier_base.py   contrat commun des fournisseurs + CSV / AliExpress / CJ
    __init__.py        registre : ajouter un canal = 1 classe + 1 ligne
```

Ajouter Shopify/eBay/Amazon/AliExpress/CJ ne demande aucune réécriture du moteur : chaque connecteur implémente le même contrat et déclare ses capacités réelles.

## Tests

```powershell
python -m pytest -q
```

La suite couvre la tarification, les imports, les connecteurs, les routes,
les tâches, les migrations et la sauvegarde/restauration. Le résultat actuel
figure dans « Reliability fixes — version 0.4.5 ».

## Fichiers de données

| Chemin | Rôle |
|---|---|
| `data/dropmaster.db` | base SQLite (WAL) |
| `data/secret.key` | clé de chiffrement |
| `data/backups/*.enc` | sauvegardes chiffrées (base + clé incluse dans l'archive chiffrée) |
| `data/backups/*.zip` | anciennes sauvegardes non chiffrées |
| `data/logs/app.log` | journal applicatif |
| `data/images/` | images locales (phase 2) |

Les nouvelles sauvegardes sont chiffrées en AES-256-GCM. La clé `secret.key`
est incluse dans l'archive chiffrée pour permettre la restauration des identifiants.
Les anciennes archives ZIP restent restaurables.

### Copie portable hors de la machine

Sans configuration, une sauvegarde locale utilise la clé d'application et n'est
pas portable vers une autre machine. Pour une copie externe restaurable,
configurer `DROPMASTER_BACKUP_PASSPHRASE` dans l'environnement du serveur et
`DROPMASTER_BACKUP_COPY` vers un disque externe ou un stockage sécurisé monté.
La phrase secrète n'est pas enregistrée dans l'archive : la conserver dans un
gestionnaire de mots de passe distinct. DropMaster refuse la copie externe si
la phrase manque ou si l'archive est demandée sans chiffrement.

Format portable : AES-256-GCM avec clé dérivée par PBKDF2-HMAC-SHA256. Le format
historique DMENC1 reste lisible sur la machine contenant la clé d'application.

## Limites assumées du Sprint 1

- Le test Shopify est réel ; eBay/Amazon renvoient honnêtement « OAuth non implémenté ».
- Pas encore de surveillance prix/stock, commandes, tracking, IA, recherche produits (phases 2 à 6).
- Le logiciel doit tourner pour synchroniser : PC éteint = pas de tâche.
- `fulfilled_by_us` (payer le fournisseur à ta place) reste hors périmètre : c'est une activité réglementée, pas un module.

# DROPMASTER — Sprint 2 (surveillance, synchronisation, tâches)

Le Sprint 2 ajoute trois boucles indépendantes et un centre d'alertes.

## Nouvelles pages

| Page | Rôle |
|---|---|
| `/monitoring` | Surveillance fournisseurs : intervalle, seuils, prix/stock, « Vérifier maintenant » |
| `/sync` | Synchronisation boutiques : lire, pousser, simuler, réparer, lier une annonce |
| `/tasks` | File de tâches, priorités, tentatives, historique, exécution manuelle |
| `/notifications` | Alertes filtrables, lecture, groupement anti-spam |

## Les trois boucles (jamais mélangées)

1. **Surveillance fournisseur** (3–6 h, configurable par fournisseur)
   `supplier_products.last_checked_at` · détecte hausse/baisse, rupture, retour en stock.
   Une erreur de lecture n'est **jamais** interprétée comme une rupture : prix et stock
   valides sont conservés et l'incident est signalé.
2. **Synchronisation boutique** (15–60 min, configurable par boutique)
   `listings.remote_price/remote_stock/drift` · compare local et distant, journalise
   l'avant/après, refuse d'écraser une modification manuelle, bloque sous la marge
   minimale, simulation par défaut.
3. **Réparation de connexion**
   Se déclenche sur erreur d'authentification (`stores.status='expired'`), teste le
   connecteur et alerte sans toucher aux prix.

## Garde-fous

- Un seul worker exécute les tâches à la fois (verrou global).
- Tâche interrompue : bail (`lease_until`) expiré ou démarrage → remise en file,
  avec compteur de tentatives et abandon après 3 essais.
- Déduplication des notifications par `dedup_key` (fenêtre 24 h).
- Aucune publication si prix < coût × 1,15 ou marge < minimum.
- Le mode simulation est actif par défaut sur une nouvelle boutique.

## Vérifications

```powershell
python -m pytest -q
```

À la rédaction initiale de cette section, 239 tests passaient. Le résultat
actuel figure dans « Sprint 0 — Reliability Foundation » plus bas.
(`tests/test_sprint2.py`) couvrant prix, stocks, erreurs de lecture,
déduplication, pull/push, simulation, marge, priorités et reprise.

## Limites honnêtes

- La surveillance d'un fournisseur CSV lit un instantané local
  `data/supplier_snapshots/<id>.csv` (colonnes `external_id;cost;shipping;stock`).
  Il n'y a pas de scraping en arrière-plan.
- La synchronisation réelle exige un jeton Shopify valide ; sans jeton, seule la
  simulation et les tests avec transport simulé fonctionnent.
- Le PC doit rester allumé : l'ordonnanceur est un thread local.

# DROPMASTER — Sprint 3 (commandes et fulfillment semi-automatique)

## Nouvelles pages

| Page | Rôle |
|---|---|
| `/orders` | Centre de commandes : KPI, filtres, import Shopify, historique |
| `/orders/{id}` | Fiche détaillée : articles, variantes, coûts, bénéfice, adresse, fournisseurs, suivi, historique |

## Import Shopify

- Commandes récentes (curseur `since_id`) et import complet de l'historique.
- Synchronisation périodique (15 min par défaut, tâche `order_sync`).
- Plusieurs produits par commande, variantes, SKU, taxes, réductions.
- Détection des annulations et remboursements distants.
- **Anti-doublon** : contrainte `UNIQUE(store_id, external_order_id)`.
- Les coordonnées de livraison sont chiffrées en AES-256-GCM
  (`orders.shipping_address_enc`) et ne sont jamais écrites dans les logs.

## Fulfillment semi-automatique

1. L'utilisateur clique « Préparer la commande fournisseur ».
2. Le moteur associe les variantes (mapping ou SKU), retrouve les fournisseurs,
   vérifie stock et prix, calcule le coût réel estimé.
3. Un brouillon `supplier_orders` + `fulfillments` est créé **sans contacter
   le fournisseur**.
4. Validation humaine explicite (`awaiting_validation` → `approved`).
5. L'utilisateur passe lui-même la commande chez le fournisseur, puis enregistre
   la référence. Le mode simulation est proposé et **aucun paiement n'est effectué**.
6. Le suivi est saisi puis envoyé à Shopify via l'API officielle
   (`POST /fulfillments.json`), avec anti-doublon sur `shopify_fulfillment_id`.

## Statuts séparés

- Commande client : `pending`, `ordered`, `shipped`, `delivered`, `cancelled`,
  `refunded`, `error`.
- Commande fournisseur : `draft`, `awaiting_validation`, `approved`, `submitted`,
  `confirmed`, `shipped`, `delivered`, `cancelled`, `failed`.
- Aucun statut fournisseur n'est réutilisé comme statut client.

## Nouvelles tables

`order_sync_cursors`, `variant_mappings`, `fulfillment_items`, `supplier_orders`,
`supplier_order_events`, `order_status_history` (+ colonnes ajoutées à `orders`,
`order_items`, `fulfillments`).

## Gestion des erreurs

Produit fournisseur introuvable, variante non associée, fournisseur indisponible,
prix modifié, stock insuffisant, adresse incomplète, commande déjà traitée,
tracking invalide, annulation après préparation : la commande passe en
`review_required` et reste en attente. Rien n'est traité silencieusement.

## Garanties anti-doublon

- `orders(store_id, external_order_id)` unique.
- `supplier_orders.idempotency_key` unique (`so:<order>:<supplier>`).
- `fulfillments.idempotency_key` unique (`ful:<order>:<supplier>`).
- `order_items(order_id, external_item_id)` unique.
- Tracking : si `shopify_fulfillment_id` existe, aucun second appel réseau.
- Enregistrement fournisseur : une commande déjà `submitted` est renvoyée telle
  quelle, sans seconde écriture.

## Limites honnêtes

- L'import réel exige un jeton Shopify valide ; les tests utilisent un transport HTTP simulé.
- Aucune API de commande fournisseur officielle n'est intégrée : la commande est
  passée manuellement, le logiciel n'enregistre que la référence.
- eBay et WooCommerce sont prévus par l'architecture des connecteurs, pas encore
  implémentés pour les commandes.

# DROPMASTER — Sprint 3.1 (Shopify GraphQL)

Le connecteur Shopify n'utilise plus l'API REST (legacy) : un seul endpoint,
`POST /admin/api/{version}/graphql.json`.

| Opération | Requête / mutation |
|---|---|
| Connexion | `shop { name currencyCode myshopifyDomain }` |
| Portées | `currentAppInstallation { accessScopes { handle } }` |
| Produits | `products(first, after)` + pagination curseur |
| Prix | `productVariantsBulkUpdate` avec `@idempotent` |
| Stock | `inventorySetQuantities` avec `changeFromQuantity` (CAS) |
| Commandes | `orders(first, after, query, sortKey: ID)` |
| Fulfillment | `fulfillmentCreate` |
| Suivi | `fulfillmentTrackingInfoUpdate` |

- Version par défaut `2026-10`, configurable via `SHOPIFY_API_VERSION`.
- Les erreurs GraphQL (HTTP 200 + `errors[]`) sont levées explicitement.
- `THROTTLED`, `ACCESS_DENIED` et `userErrors` ne produisent jamais de faux succès.
- Les portées manquantes sont affichées après un test de connexion.
- Le jeton n'est jamais présent dans le corps de requête ni dans les logs.
- Les montants Shopify sont convertis en `Decimal` avant stockage.

## Vérification

`DEVELOPMENT_STATUS.md` distingue **réel**, **simulé** et **non connecté**.
Les appels Shopify restent **simulés** tant qu'aucun jeton réel n'a été validé.

# DROPMASTER — Sprint 3.1.1 (corrections Shopify GraphQL)

- `inventorySetQuantities` : `ignoreCompareQuantity` supprimé, CAS uniquement
  via `changeFromQuantity`. `CHANGE_FROM_QUANTITY_STALE` est remonté comme
  conflit explicite.
- `@idempotent` conservé **uniquement** sur `inventorySetQuantities`, où il est
  documenté. Prix et fulfillments utilisent un registre local durable
  (`external_operations`) : empreinte, bail, état et vérification distante.
- Timeout après envoi : état `uncertain`, aucun retry aveugle. Le prix est
  relu, le fulfillment est recherché ; sinon la commande passe en
  `review_required`.
- Portées d'expédition corrigées : une seule des trois portées
  `write_*_fulfillment_orders` suffit, en plus de `read_orders`.
  `fulfill_and_ship_orders` est signalée séparément.
- Historique commandes : `read_all_orders` distingue import étendu et import
  limité aux 60 jours. Un import partiel est explicitement annoncé.
- `DEVELOPMENT_STATUS.md` mis à jour ; 219 tests passent.

# DROPMASTER — Sprint 4.4 (Trending Intelligence Engine)

- Dashboard `/research/trending`, fiches, catégories, watchlists et import.
- Observations tracées par métrique, unité, devise, source, période et confiance.
- Croissances 24 h, 7 j, 30 j, 90 j, accélération, ralentissement et volatilité.
- Lifecycle déterministe avec hystérésis, snapshots, transitions et explications.
- Conversion vers Product Finder, Product Scoring et Supplier Intelligence.
- Alertes locales dédupliquées via le moteur de notifications existant.
- Aucune API de tendance externe n'est déclarée connectée.

# DROPMASTER — Sprint 4.2 (Product Scoring Engine)

- Moteur de scoring déterministe et versionné (`ENGINE_VERSION = 1.0.0`),
  pondérations officielles stockées en base.
- Six sous-scores : demande, rentabilité, concurrence, fournisseur,
  livraison, potentiel publicitaire. Chaque sous-score peut être `null`.
- Couverture pondérée : à moins de 50 %, aucun score numérique ; au-delà,
  score renormalisé sur les critères disponibles, signalé comme partiel.
- Confiance = fiabilité des sources × fraîcheur (paliers 7/30/90/180 jours).
- Historique des scores, explication des changements, alertes au-delà de
  5 points, détection des scores obsolètes.
- Interface `/research/scoring` : score, sous-scores, poids, confiance,
  fraîcheur, couverture, données manquantes, historique.
- Filtres score minimum/maximum, confiance minimum, données périmées,
  couverture insuffisante ; comparaison de produits.
- Protection anti-fusion : un titre proche avec identifiant, catégorie ou
  niche différent ne fusionne pas automatiquement.
- Aucune donnée inventée : sans observation vérifiée, le critère reste
  « Non vérifié ».
- **239 tests passent** ; migration additive testee sur une base anterieure.
- Un score reste un indicateur de recherche, jamais une garantie de ventes.


# DROPMASTER - Sprint 4.3 (Supplier Intelligence Engine)

- Decouverte fournisseur dans le catalogue local, les imports CSV et les
  saisies manuelles. AliExpress reste assiste ; CJ, Amazon, Alibaba et l'API
  generique restent explicitement **non connectes**.
- Correspondance par GTIN/EAN/UPC, SKU, identifiant source, titre, marque,
  categorie, image, dimensions, caracteristiques et variantes. Un titre seul
  ne suffit jamais ; une correspondance incertaine exige une validation
  humaine ; des variantes incompatibles bloquent la fusion automatique.
- Cout livre = prix produit + port + frais obligatoires **connus**. Un port,
  des frais ou un taux de change inconnus restent exclus et signales : une
  offre incomplete ne peut pas etre declaree la moins chere.
- Conversion uniquement avec un taux saisi manuellement, source et date.
- Comparaison multi-offres : prix, port, cout livre, devise, provenance,
  delai, stock, MOQ, note, avis, variantes, date d'observation, confiance,
  fraicheur.
- Historique des prix et disponibilites (`supplier_price_observations`) avec
  empreinte anti-doublon ; delais reels seulement s'ils sont observes.
- Risques dedupliques : hausse de prix, ruptures repetees, delais en hausse,
  note en baisse, fournisseur inactif, donnees obsoletes, variantes retirees.
- Recherche d'alternatives parmi les offres completes et en stock.
- Selection manuelle : devis enregistre, variantes associees, autres offres
  conservees, historique des selections remplacees.
- Supplier Reliability Score versionne, distinct du score produit, avec seuil
  de couverture de 50 % et explication des criteres manquants.
- Routes : `/research/suppliers`, `/research/suppliers/{id}`,
  `/research/{id}/suppliers`, `/research/suppliers/compare`,
  `/research/suppliers/watchlist`.
- **Aucune commande et aucun paiement automatiques** : la selection alimente
  la recherche et le brouillon, jamais le fournisseur.
- À la livraison du Sprint 4.3, les tests et migrations additives étaient
  validés sur une copie antérieure. Shopware et Shopify restent simulés.

# DROPMASTER — Sprint 0 (Reliability & Engineering Foundation)

- Sauvegarde SQLite cohérente restaurée et vérifiée sur une copie temporaire ;
  clé de chiffrement identique (32 octets), `integrity_check=ok`.
- Version SQLite enregistrée (`PRAGMA user_version=2`) ; migration v1→v2
  vérifiée sur une copie de la base réelle, puis appliquée après une sauvegarde
  fraîche. Intégrité `ok`, lignes métier préservées.
- Dernière sauvegarde réelle créée localement et déchiffrée avec la clé locale.
  Aucune copie externe n'est configurée. Le format portable par phrase secrète
  est disponible, mais n'a pas été utilisé pour ces archives.
- Surveillance CSV du fournisseur #1 désactivée car aucun instantané fourni
  par l'opérateur n'existe. Une reprise en attente a été annulée avec une trace ;
  les 129 tâches déjà échouées n'ont pas été réécrites.
- Hystérésis Trending persistante : candidat et confirmations survivent aux
  exécutions, transitions historisées une seule fois.
- Planification Trending configurable : valeurs par défaut 240 min et 60 min,
  au lieu d'une mise en file à chaque tick de 20 secondes.
- Résultats de tâches explicites : `success`, `partial`, `failed`,
  `skipped_no_source`, `uncertain`. Une tâche manuelle réserve exactement l'ID
  demandé.
- Écritures HTTP locales protégées par validation de l'hôte et de l'origine ;
  `run.py` reste lié à `127.0.0.1`. Il n'y a pas d'authentification multi-utilisateur.
- Pagination serveur de 50 produits et 50 annonces Sync ; le sélecteur Sync
  recherche les produits et ne charge plus tout le catalogue.
- **Vérification actuelle : 282 tests passent** (`pytest -q`).
- Mesures sur base temporaire :

| Enregistrements | Produits complets → page 50 | Sync (200 → 50 annonces) |
|---:|---:|---:|
| 1 000 | 5,84 ms → 4,64 ms | 4,60 ms → 4,66 ms |
| 5 000 | 11,19 ms → 4,99 ms | 5,00 ms → 4,87 ms |
| 10 000 | 18,08 ms → 6,35 ms | 5,63 ms → 5,36 ms |

Les sources externes de tendances et les transports Shopify restent
**non connectés ou simulés** selon les indicateurs existants ; aucune donnée
de marché réelle n'est inventée.

La branche locale de travail est `reliability-foundation`. Aucun code n'a été
envoyé à GitHub ; les secrets et `data/` sont exclus par `.gitignore`.
