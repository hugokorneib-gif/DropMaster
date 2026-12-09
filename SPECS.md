# DROPMASTER — Spécifications techniques v1.0

**Document de référence** : écran par écran, fonction par fonction.
**Périmètre** : clone fonctionnel d'AutoDS, local-first, avec les 3 différenciateurs demandés (multi-fournisseurs, intelligence commerciale, automatisation configurable).
**Date** : 8 décembre 2026.
**Schéma de base** : `schema.sql` (33 tables, 2 vues, 16 index — validé sur SQLite 3.14 ; inclut `import_jobs`, `import_rows`, `error_logs` ajoutées au Sprint 1).

---

## 0. Décisions d'architecture (à lire avant le reste)

### 0.1 Ce qu'on ne fait pas en phase 1

| Tentation | Décision | Raison |
|---|---|---|
| Tauri + React + TypeScript + Tailwind dès le départ | **Non** | Ajoute Node, Rust, un bundler et 3 chaînes de build. Pour un débutant, c'est 2 semaines de plomberie avant la première ligne de métier utile. |
| PostgreSQL | **Non** | SQLite suffit jusqu'à ~500k lignes et plusieurs boutiques. Migration possible sans changer le modèle. |
| Fulfilled-by-us (paiement fournisseur à ta place) | **Non, jamais** | Activité réglementée (paiement pour compte de tiers). Ce n'est pas un problème technique, c'est un problème de licence. |
| Auto-order AliExpress complet | **Non** (semi-auto seulement) | Contourne les protections anti-bot et les CGU ; nécessite tes identifiants et un paiement. |

### 0.2 Stack retenue

```
Phase 1 (S1-S4)   Python 3.14 + FastAPI + SQLite + Jinja/HTMX (UI servie en local)
Phase 2 (S5+)     Ajout d'un front React/TypeScript sur la même API REST
Phase 3 (option)  Packaging Tauri ou PyInstaller -> .exe autonome
```

**Pourquoi c'est cohérent** : FastAPI expose déjà une API REST propre. L'UI de la phase 1 consomme cette API comme le ferait React. Le jour où tu passes à React, tu ne réécris pas le moteur — tu remplaces la couche de rendu. Tauri ne devient utile qu'au moment de distribuer un exécutable.

### 0.3 Trois boucles à ne jamais confondre

C'est l'erreur n°1 des clones d'AutoDS (et la cause de bugs de prix) :

| Boucle | Question | Fréquence | Table témoin |
|---|---|---|---|
| **Contrôle fournisseur** | Le coût/stock a-t-il changé chez le fournisseur ? | toutes les 3–6 h | `supplier_products.last_checked_at` |
| **Synchronisation boutique** | La fiche en boutique correspond-elle au local ? | toutes les 15–60 min | `listings.last_sync_at`, `listings.drift` |
| **Réparation de connexion** | Le jeton est-il encore valide ? | à chaque erreur 401/403 | `stores.status`, `sync_logs` |

Un prix peut être correct en local et faux en boutique : sans cette séparation, l'outil ment.

### 0.4 Limite physique assumée

Le logiciel tourne sur ton PC. **PC éteint = plus de surveillance, plus de synchro, plus de tracking.** Aucune architecture locale ne corrige ça. La seule réponse honnête : un plan B (VPS à 5 €/mois ou mini-PC allumé) à partir de la phase 3, ou un mode « rattrapage » au redémarrage qui rejoue les tâches manquées (déjà prévu : `tasks.run_after`).

---

## 1. Modèle de données

Le DDL complet est dans `schema.sql`. Vue d'ensemble par domaine :

| Domaine | Tables | Notes |
|---|---|---|
| Socle | `users`, `app_settings` | mono-utilisateur en v1, multi-utilisateur ensuite |
| Boutiques | `stores`, `store_credentials` | jetons chiffrés, jamais en clair |
| Fournisseurs | `suppliers`, `supplier_credentials`, `supplier_products` | un connecteur = une ligne `suppliers` + une classe Python |
| Catalogue | `products`, `product_variants`, `product_images` | le local est la source de vérité |
| Publication | `drafts`, `listings` | `listings.drift` stocke l'écart local/boutique |
| Tarification | `pricing_rules`, `price_history`, `stock_history` | historique = preuve, pas décoration |
| Commandes | `orders`, `order_items`, `fulfillments` | `profit_estimated` vs `profit_actual` |
| Tracking | `tracking_events` | événements normalisés, brut conservé |
| Support | `customer_messages`, `support_tickets`, `returns` | |
| Orchestration | `automation_rules`, `tasks`, `sync_logs` | le scheduler ne fait que remplir `tasks` |
| Recherche | `research_products`, `supplier_quotes` | scoring + alternatives |
| Divers | `ai_assets`, `notifications`, `audit_logs` | |

**Règles de modélisation**
1. Tout montant est stocké en `REAL` **dans la devise de la boutique**, avec la devise d'origine dans le payload JSON. Pas de conversion implicite.
2. `listings` est la seule table qui représente « ce qui est réellement en ligne ». Un produit sans `listing` n'est pas vendable.
3. Toute écriture sensible (prix, publication, commande) génère une ligne `audit_logs` **et** `price_history` quand applicable.

---

## 2. Modules — spécification écran par écran

Convention : chaque module liste **Écran → Champs → Actions → Endpoints → Tables**.

### M0 — Dashboard

**Écran unique**
- 4 KPI : produits actifs, commandes 30 j, CA 30 j, bénéfice estimé 30 j.
- Graphique CA/bénéfice (`v_daily_revenue`).
- Bloc « Alertes » : 5 dernières `notifications` non lues, tri par sévérité.
- Bloc « À traiter » : commandes `pending` > 24 h, tâches `failed`, boutiques `error`.
- Bloc « Top produits » : 5 premiers par `score`.

**Actions** : cliquer une alerte → ouvre l'entité ; « tout marquer comme lu ».
**Endpoints** : `GET /api/dashboard`
**Tables** : agrégats sur `orders`, `products`, `notifications`, `tasks`, `stores`.

**Piège à éviter** : ne pas calculer le CA dans le front. Un chiffre affiché sans requête SQL traçable est un chiffre faux.

---

### M1 — Mes boutiques

**Écran liste** : nom, canal, domaine, statut (badge), dernier sync, erreur.
**Écran connexion** (par canal) : champs dépendants du canal.

| Canal | Connexion | Ce qui est réellement automatisable |
|---|---|---|
| Shopify | OAuth (app privée ou publique) | produits, prix, stock, commandes, tracking |
| WooCommerce | clé REST + secret | produits, prix, stock, commandes |
| eBay API | OAuth | produits, commandes, messages, retours |
| Amazon | SP-API (OAuth + rôle IAM) | limité, validation partenaire requise |
| Etsy | OAuth | produits, commandes |
| TikTok Shop | OAuth partenaire | produits, commandes |
| Wix | OAuth | produits, commandes |
| Facebook Marketplace | pas d'API d'écriture publique | **manuel uniquement** — à afficher comme tel |

**Actions** : connecter, tester la connexion, resynchroniser, renouveler le jeton, supprimer, définir par défaut.
**Endpoints** : `GET/POST /api/stores`, `POST /api/stores/{id}/test`, `POST /api/stores/{id}/sync`, `DELETE /api/stores/{id}`
**Tables** : `stores`, `store_credentials`, `sync_logs`.

**Règle de sécurité** : le test de connexion ne renvoie jamais le jeton, seulement `{ok, scopes, expires_in}`.

---

### M2 — Fournisseurs et connecteurs

**Écran liste** : nom, type de connecteur (`api` / `csv` / `xml` / `json` / `manuel`), capacités (badges import / prix / stock / commande / tracking), pays.
**Écran détail** : capacités réelles, dernière vérification, taux d'erreur 7 j, notes.

**Catalogue des connecteurs v1** (une classe Python par connecteur, interface commune) :

```
class Connector:
    capabilities: set[str]          # {"import","price","stock","order","tracking"}
    def search(query) -> list[SupplierProduct]
    def fetch(external_id) -> SupplierProduct
    def check_price_stock(ids) -> list[Change]
    def quote(item) -> Quote        # coût + port + délai
    def place_order(item, buyer_account) -> SupplierOrder   # optionnel
    def fetch_tracking(order) -> list[TrackingEvent]        # optionnel
```

**Connecteurs réalistes en v1** : `csv`, `xml`, `json_flux` (100 % locaux, zéro CGU), puis `aliexpress_affiliate_manual` (import par URL, pas d'API officielle), `cj` si accès partenaire, `shopify` en tant que *fournisseur* (cas revendeur).
**Connecteurs à marquer « non supporté »** plutôt que de les simuler : Amazon, Walmart, Target, etc. Il vaut mieux une interface honnête qu'un bouton qui échoue.

**Endpoints** : `GET/POST /api/suppliers`, `POST /api/suppliers/{id}/test`, `GET /api/suppliers/{id}/logs`
**Tables** : `suppliers`, `supplier_credentials`, `sync_logs`.

---

### M3 — Importation

Trois chemins, un seul pipeline :

```
Source (URL / ID / CSV / extension)
   -> normalisation (SupplierProduct)
   -> enrichissement (images, variantes, port)
   -> simulation de marge (pricing_rules)
   -> Draft (state='draft')
   -> validation humaine
   -> Listing (publication)
```

**Écran Import URL** : champ URL, détection auto du fournisseur, bouton « Analyser », aperçu (titre, prix, port, note, ventes, images, variantes), choix boutique(s), prix calculé, bouton « Créer le brouillon ».
**Écran Import CSV** : upload, mapping de colonnes (interface de correspondance), prévisualisation 20 lignes, gestion des doublons (clé = `supplier_id + external_id`), import.
**Écran Import en masse** : collage de N URLs, file d'attente (`tasks.kind='import'`), progression, rapport d'échecs.

**Règles**
- Un import ne publie **jamais** directement : il crée un `draft`. La publication est une action distincte et journalisée.
- Les doublons sont détectés, pas écrasés silencieusement : on propose « mettre à jour » ou « ignorer ».
- Limite de débit par fournisseur (ex. 1 requête / 2 s) pour ne pas se faire bloquer.

**Endpoints** : `POST /api/import/url`, `POST /api/import/csv` (multipart), `POST /api/import/bulk`, `GET /api/import/jobs/{id}`
**Tables** : `supplier_products`, `products`, `drafts`, `tasks`, `sync_logs`.

**Extension Chrome (phase 7, pas avant)** : Manifest V3, un seul rôle — lire le DOM de la page produit ouverte et `POST /api/import/url`. Aucune écriture, aucun cookie exfiltré.

---

### M4 — Produits

**Écran liste** : colonnes configurables (titre, coût, prix, marge, ratio, stock, score, statut, boutique(s), dernier contrôle). Filtres : statut, fournisseur, boutique, marge < X, score < X. Filtres enregistrés (`app_settings`).
**Sélection multiple** : recalcul de prix, pause, republication, suppression, changement de règle.
**Écran détail / éditeur** :
- Onglet Fiche : titre, description (éditeur HTML simple), vendor, type, tags.
- Onglet Variantes : table éditable (option 1/2, SKU, coût, prix, stock).
- Onglet Images : upload local, réordonner, image principale, rotation/miroir/redimensionnement (Pillow en phase 2).
- Onglet Tarification : règle appliquée, prix calculé, simulation.
- Onglet Historique : `price_history`, `stock_history`, `audit_logs`.
- Onglet Sources : fournisseur principal + alternatives (`supplier_quotes`).

**Endpoints** : `GET /api/products`, `GET/PATCH /api/products/{id}`, `POST /api/products/bulk`, `DELETE /api/products/{id}`, `GET /api/products/{id}/history`
**Tables** : `products`, `product_variants`, `product_images`, `price_history`, `stock_history`, `audit_logs`.

---

### M5 — Brouillons

**Écran liste** : brouillons avec état (`draft`, `ready`, `scheduled`, `published`, `failed`), boutique cible, date de publication prévue, erreur.
**Actions** : éditer, marquer prêt, programmer (`publish_at`), publier maintenant, supprimer, réécrire avec l'IA (phase 5).
**Publication** : crée/met à jour `listings`, appelle le connecteur de la boutique, journalise le résultat, passe le draft à `published` ou `failed` avec `last_error`.

**Endpoints** : `GET /api/drafts`, `PATCH /api/drafts/{id}`, `POST /api/drafts/{id}/publish`, `POST /api/drafts/bulk-publish`
**Tables** : `drafts`, `listings`, `sync_logs`.

---

### M6 — Tarification

**Écran Règles** : liste ordonnée par priorité, portée (global / fournisseur / boutique / produit / tranche de prix), M, P, F, K, marge min, arrondi, actif.
**Écran Simulateur** : coût saisi → prix calculé, marge € et %, ratio, comparaison avec la règle concurrente.

**Formule implémentée à l'identique de la documentation AutoDS :**

```
S = (C + C*M + P) / (1 - F) + K
```
avec `C` coût d'achat + port, `M` marge %, `P` profit fixe, `F` frais proportionnels, `K` frais fixes.

Exemple de contrôle (obligatoire en test unitaire) : `C=20, M=0.10, P=5, F=0.15, K=0` → **31,76 €**.

**Résolution de règle** : la règle active de plus petite `priority` qui matche la portée gagne ; sinon `global`. Une règle par tranche de coût permet `0–5 € → 40 %`, `5–15 € → 25 %`, `>15 € → 15 %`.

**Garde-fous** (différenciateur D) :
- prix calculé < coût × 1,15 → **blocage** de publication + notification `negative_margin` ;
- marge réelle < `min_margin_pct` → alerte, jamais de publication silencieuse ;
- arrondi `up_99` par défaut quand le marché est psychologique (29,99 / 39,99).

**Endpoints** : `GET/POST /api/pricing-rules`, `POST /api/pricing/simulate`, `POST /api/products/{id}/reprice`
**Tables** : `pricing_rules`, `price_history`, `products`.

---

### M7 — Surveillance prix et stocks

**Écran Surveillance** : produits suivis, dernier contrôle, prochain contrôle, intervalle, dernière variation, état (stable / hausse / baisse / rupture / retour en stock).
**Paramètres** : intervalle par fournisseur (défaut 4 h), seuil d'alerte de hausse (défaut 10 %), politique en rupture (`pause` / `laisser` / `hausse de prix`), priorisation des produits qui vendent.

**Algorithme d'une passe** :
1. Sélectionner les `supplier_products` dont `last_checked_at < now - interval`, triés par ventes décroissantes.
2. Grouper par fournisseur, respecter la limite de débit.
3. Pour chaque produit : lire coût + stock ; comparer à `products.cost_snapshot`.
4. Écrire `price_history` / `stock_history` **seulement si changement**.
5. Déclencher les `automation_rules` correspondantes.
6. Créer une `notification` si seuil dépassé.

**Endpoints** : `GET /api/monitoring`, `PATCH /api/monitoring/settings`, `POST /api/monitoring/run`
**Tables** : `supplier_products`, `price_history`, `stock_history`, `notifications`, `tasks`.

---

### M8 — Synchronisation

**Écran Sync** : par boutique — dernier pull, dernier push, nombre d'écarts (`listings.drift`), bouton « comparer », bouton « réparer ».
**Trois opérations distinctes** (à ne pas fusionner) :
1. `pull_store` : récupérer ce qui est en ligne → mettre à jour `listings`, détecter les produits non suivis.
2. `push_store` : pousser prix/stock/titre → journaliser chaque champ modifié.
3. `repair_connection` : tester le jeton, rafraîchir, marquer `stores.status`.

**Résolution de conflit** : par défaut **le local gagne** sur prix/stock, **la boutique gagne** sur les champs éditoriaux modifiés manuellement en ligne (détection par `updated_at` + hash). Toute résolution est journalisée dans `audit_logs`.

**Endpoints** : `POST /api/stores/{id}/pull`, `POST /api/stores/{id}/push`, `GET /api/stores/{id}/diff`
**Tables** : `listings`, `sync_logs`, `stores`.

---

### M9 — Commandes et fulfillment

**Écran liste** : n° commande, boutique, client, pays, total, coût, bénéfice, statut, âge. Filtres : statut, boutique, pays, bénéfice négatif, erreur.
**Écran détail** : client, lignes (produit, qté, prix vente, coût, fournisseur), bénéfice estimé vs réel, historique de statut, boutons d'action.

**Niveaux de fulfillment (réplique honnête d'AutoDS)**

| Mode | Ce que fait l'outil | Ce que tu fais |
|---|---|---|
| `manual` | prépare la commande fournisseur (panier, adresse, variante) | tu paies |
| `semi_auto` | idem + récupère le tracking ensuite | tu paies |
| `full_auto` | soumet la commande via ton compte connecté | tu confirmes le paiement (AliExpress l'exige) |
| `fulfilled_by_us` | **non implémenté** | — |

**Règle financière** : avant toute soumission, calculer `profit_estimated`; si < 0 → afficher un avertissement bloquant (sauf override explicite journalisé). C'est la « protection contre les pertes » du cahier des charges.

**Endpoints** : `GET /api/orders`, `GET /api/orders/{id}`, `POST /api/orders/{id}/fulfill`, `POST /api/orders/{id}/retry`, `GET /api/orders/export.csv`
**Tables** : `orders`, `order_items`, `fulfillments`, `notifications`, `audit_logs`.

---

### M10 — Suivi colis

**Écran** : table commande / transporteur / n° de suivi / dernier statut / dernier événement / âge.
**Pipeline** : `fulfillment.confirmed` → récupération du n° (connecteur ou saisie manuelle) → normalisation transporteur → polling toutes les 3 h → `tracking_events` → push du statut vers la boutique si supporté.

**Statuts normalisés** : `info_received`, `in_transit`, `out_for_delivery`, `delivered`, `exception`, `unknown`. Le brut est conservé dans `tracking_events.raw` pour ne jamais perdre l'information d'origine.

**Endpoints** : `GET /api/tracking`, `POST /api/tracking/{order_id}/refresh`, `POST /api/tracking/{order_id}/manual`
**Tables** : `tracking_events`, `orders`, `fulfillments`.

---

### M11 — Service client et retours

**Écran Messages** : liste (canal, client, sujet, langue, sentiment, non lu), volet de conversation, réponse, modèles, note interne.
**Écran Tickets** : type (question / retour / annulation / litige / remboursement), priorité, statut, assigné.
**Écran Retours** : demande → approbation → étiquette → en transit → reçu → remboursé.

**Périmètre réel v1** : centralisation + réponse + statuts. L'envoi automatique de messages dépend du canal ; eBay API est le seul canal documenté par AutoDS pour ce niveau. Les autres : copier/coller assisté.

**Endpoints** : `GET/POST /api/messages`, `GET/POST /api/tickets`, `GET/POST /api/returns`
**Tables** : `customer_messages`, `support_tickets`, `returns`.

---

### M12 — Recherche de produits (différenciateur A)

**Écran Research Hub** : grille de cartes avec score 0–100, coût, prix suggéré, ratio, signal pub, tendance, concurrence, boutons « shortlist » / « importer ».
**Filtres** : niche, coût max, ratio min, score min, concurrence (`none` / `sweet_spot` / `saturated`), pays d'expédition.

**Moteur de score (pondérations du cahier des charges)**

```
score = 0.25*ventes + 0.25*marge + 0.15*concurrence
      + 0.15*qualite_fournisseur + 0.10*delai + 0.10*potentiel_pub
```

Chaque sous-score est normalisé 0–100 avec une fonction explicite (pas de « magie ») :

| Critère | Calcul proposé | Justification |
|---|---|---|
| Ventes | `min(100, log10(sold+1)/4*100)` | 10 000 ventes ≈ 100 |
| Marge | `min(100, (ratio-1)/2*100)`, ratio = prix/coût | ratio 3 = 100 |
| Concurrence | 0 annonceur = 0 ; 2–10 = 100 ; >20 = 20 ; interpolé entre | sweet spot du cahier des charges |
| Qualité fournisseur | `note/5*70 + min(30, avis/100*30)` | note ≥ 4,7 et 100+ avis |
| Délai | 100 si ≤ 7 j, 70 si ≤ 12 j, 30 si ≤ 20 j, 0 au-delà | contrainte dropshipping |
| Potentiel pub | présence de créatives actives (0–3 sources) | FB / TikTok / X |

**Affichage obligatoire** : le détail du score, pas seulement le total. Un score opaque n'est pas utilisable.

**Endpoints** : `GET /api/research`, `POST /api/research/scan`, `POST /api/research/{id}/shortlist`, `POST /api/research/{id}/import`
**Tables** : `research_products`, `supplier_products`, `notifications`.

**Sur les données de tendance** : Google Trends et les bibliothèques publicitaires sont des services externes. En local, on stocke le **résultat daté** d'une collecte (`research_products.trend_signal`, `ads_signal`), jamais une prétention de temps réel. Un champ `collected_at` est obligatoire.

---

### M13 — IA marketing (phase 5)

**Écran Studio** : par produit — générer titres (5 variantes), description, 5 textes pub, 3 scripts UGC, 1 jeu d'images.
**Providers** : local (Ollama) ou API (clé dans `app_settings`, chiffrée). Chaque génération crée un `ai_assets` avec le prompt exact — indispensable pour reproduire ou corriger.
**Interdit** : prétendre générer une vidéo sans moteur vidéo. Le bouton « UGC » ouvre un brief exportable (script + plans + durées), pas un faux rendu.

**Endpoints** : `POST /api/ai/rewrite`, `POST /api/ai/ads`, `POST /api/ai/ugc-brief`, `GET /api/ai/assets`
**Tables** : `ai_assets`, `products`.

---

### M14 — Automatisations et simulation (différenciateurs C, E, K, L)

**Éditeur de scénario** (sans code, 3 blocs) :

```yaml
trigger:
  type: price_change          # price_change | stock_change | order_created | sync_error | schedule
  field: delta_pct
  op: gt
  value: 15
conditions:
  - field: sold_last_7d
    op: gte
    value: 5
actions:
  - type: reprice
  - type: find_alternative_supplier
  - type: notify
    severity: warning
requires_approval: true
dry_run: true
```

**Catalogue d'actions v1** : `reprice`, `pause_listing`, `resume_listing`, `notify`, `find_alternative_supplier`, `create_task`, `tag_product`.
**Sécurité** : `requires_approval=true` par défaut ; toute règle créée est en `dry_run` jusqu'à validation explicite.
**Mode simulation** : rejoue les 30 derniers jours d'événements sur une copie de la base et affiche « ce que la règle aurait fait » (nombre d'actions, produits touchés, impact marge estimé). C'est le garde-fou qui évite de casser 200 fiches en une nuit.

**Endpoints** : `GET/POST /api/automations`, `POST /api/automations/{id}/simulate`, `POST /api/automations/{id}/enable`
**Tables** : `automation_rules`, `tasks`, `audit_logs`, `notifications`.

---

### M15 — Comptabilité (différenciateur I)

**Écran Rentabilité** : par produit / fournisseur / boutique — CA, coût d'achat, frais marketplace, frais paiement, pub, livraison, remboursements, **bénéfice net**, marge %.
**Règle** : `profit_actual = total_sale - total_cost - fees_total - ad_cost - refunds`. Tant que `ad_cost` n'est pas saisi, le bénéfice affiché est **estimé**, et l'interface doit le dire.

**Endpoints** : `GET /api/accounting?from=&to=&group_by=`
**Tables** : `orders`, `order_items`, `returns`, vues SQL.

---

### M16 — Paramètres, sécurité, sauvegardes

**Écran** : général (devise, pays, langue), tarification par défaut, surveillance, fulfillment, IA, sauvegardes, journal d'audit.
**Sécurité** :
- jetons chiffrés AES-GCM, clé dérivée d'un secret stocké via DPAPI (Windows) ou `keyring` ;
- jamais de jeton dans les logs, jamais dans une réponse API, jamais dans un export ;
- export complet des données = `.zip` (SQLite + images + JSON), réimportable ;
- sauvegarde automatique quotidienne (rotation 7 jours) dans `backups/`.

**Endpoints** : `GET/PATCH /api/settings`, `POST /api/backup`, `POST /api/restore`, `GET /api/audit`
**Tables** : `app_settings`, `audit_logs`, `users`.

---

## 3. Orchestrateur

```
APScheduler (dans le même process FastAPI)
  ├─ toutes les 30 min : pull_store (boutiques connectées)
  ├─ toutes les 4 h     : check_price_stock (produits actifs, triés par ventes)
  ├─ toutes les 3 h     : fetch_tracking (commandes shipped)
  ├─ toutes les 10 min  : worker_tasks (file tasks)
  └─ tous les jours 03h : backup + purge (logs > 90 j, images orphelines)
```

**Règle d'or** : le scheduler ne fait qu'**empiler des `tasks`**. Les workers exécutent, avec `attempts`, backoff exponentiel et `last_error`. Un échec ne bloque jamais la file.

**Reprise après extinction** : au démarrage, toutes les tâches `running` repassent en `queued`, et celles dont `run_after` est dépassé sont rejouées une fois (pas 50 fois).

---

## 4. Sécurité et conformité

| Risque | Mesure |
|---|---|
| Jeton en clair | chiffrement + coffre OS |
| Fuite dans les logs | filtre `redact()` sur toute sérialisation |
| Import massif qui casse le catalogue | brouillons obligatoires + dry-run |
| Changement de fournisseur automatique | validation humaine obligatoire |
| Perte de base | sauvegarde quotidienne + export complet |
| CGU plateformes | connecteurs officiels uniquement ; scraping interdit ; limites de débit respectées |
| Paiement pour compte de tiers | **hors périmètre** (licence) |

**À afficher dans l'UI** : chaque connecteur indique « API officielle », « import manuel » ou « non supporté ». Pas de bouton qui ment sur ses capacités.

---

## 5. Roadmap et charge réaliste

| Phase | Contenu | Charge | Ce que ça donne |
|---|---|---|---|
| **1a** | Socle : DB (`schema.sql`), auth locale, navigation, dashboard, boutiques (CRUD + test), fournisseurs (CRUD) | 6–8 j | app qui démarre et se connecte |
| **1b** | Import URL/CSV, produits, variantes, brouillons, export Shopify | 8–10 j | premier cycle complet utilisable |
| **2** | Pricing (formule + règles + simulateur), surveillance prix/stock, sync, alertes | 8–12 j | automatisations de base |
| **3** | Commandes, fulfillment semi-auto, tracking, retours | 10–14 j | gestion quotidienne |
| **4** | Research Hub + scoring + sourcing alternatif | 8–10 j | différenciateur A |
| **5** | IA marketing (API externe) | 4–6 j | studio publicitaire |
| **6** | Automations builder + simulation + comptabilité | 10–14 j | différenciateurs C/E/K/L/I |
| **7** | Extension Chrome, packaging .exe, tests, doc | 8–10 j | produit fini |

**Total réaliste : 62–84 jours de développement** pour un clone sérieux. Un « clone complet en un week-end » n'existe pas ; ce qui existe en un week-end, c'est la phase 1a.

**Ce que je peux produire directement ici** : chaque phase, module par module, avec code exécutable et tests. On avance sprint par sprint, pas d'un bloc.

---

## 6. Checklist de réception → modules

| # | Critère | Module | Réalisable en local ? |
|---|---|---|---|
| 1 | Application locale installable | M0 + packaging | ✅ |
| 2 | Base persistante et sauvegardable | `schema.sql` + M16 | ✅ |
| 3 | Connexion boutiques via API officielles | M1 | ✅ (selon approbation plateforme) |
| 4 | Connexion de plusieurs fournisseurs | M2 | ⚠️ partiel (API/CGV) |
| 5 | Import individuel, multiple, CSV | M3 | ✅ |
| 6 | Éditeur produits et variantes | M4 | ✅ |
| 7 | Brouillons et publications | M5 | ✅ |
| 8 | Calculateur de prix et bénéfices | M6 + M15 | ✅ |
| 9 | Surveillance prix et stocks | M7 | ✅ (périodique) |
| 10 | Synchronisation bidirectionnelle | M8 | ✅ si API le permet |
| 11 | Commandes centralisées | M9 | ✅ |
| 12 | Automatisation fulfillment | M9 | ⚠️ semi-auto seulement |
| 13 | Gestion du tracking | M10 | ✅ si transporteur accessible |
| 14 | Support, retours, litiges | M11 | ⚠️ selon canal |
| 15 | Recherche de produits gagnants | M12 | ✅ avec données datées |
| 16 | Outils IA et marketing | M13 | ✅ via API |
| 17 | Automatisations personnalisables | M14 | ✅ |
| 18 | Historique et journal d'erreurs | M16 + `audit_logs` | ✅ |
| 19 | Simulation et protections | M14 + M6 | ✅ |
| 20 | Documentation et tests | transverse | ✅ |

**Score honnête du périmètre** : 15/20 entièrement réalisables en local, 5/20 partiels pour des raisons externes (API, CGU, licence), 0/20 impossibles techniquement.

---

## 7. Ce qui restera hors de portée — à écrire noir sur blanc

1. **Fulfilled by AutoDS** : paiement pour compte de tiers = statut d'établissement de paiement. Ce n'est pas une question de code.
2. **Temps réel** : sans serveur allumé 24/7, la surveillance est périodique et s'arrête quand ton PC s'éteint.
3. **Scraping AliExpress fiable** : leurs protections changent en permanence. L'import par URL assisté (ou extension) est la seule voie stable.
4. **Copie exacte d'AutoDS** : algorithmes privés, données propriétaires et pondérations internes ne sont pas publics. On reproduit les **fonctions visibles**, pas les secrets industriels.
5. **Multi-utilisateurs et rôles** : possible, mais SQLite et un process local ne remplacent pas un vrai serveur. À partir de 3+ utilisateurs simultanés, PostgreSQL + hébergement.

---

## 8. Première étape concrète proposée

**Sprint 1 (3–4 jours de code)** — livrable utilisable :
1. `schema.sql` chargé automatiquement au démarrage.
2. FastAPI + UI locale : Dashboard, Boutiques (CRUD + test factice), Fournisseurs (CRUD).
3. Import CSV fonctionnel (mapping simple) → brouillons.
4. Calculateur de prix avec la formule AutoDS + simulateur.
5. Export Shopify.

C'est la fondation sur laquelle tout le reste s'empile sans réécriture. Dis-moi « go sprint 1 » et je code les fichiers, pas seulement les specs.
