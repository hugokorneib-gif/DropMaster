# DROPMASTER — État du développement

Dernière mise à jour : Interface & Experience Upgrade (version 1.0.0).
Ce fichier distingue explicitement trois états : **réel**, **simulé**, **non connecté**.
Aucune fonctionnalité n'est déclarée réelle sans preuve d'exécution.

## Légende

| État | Signification |
|---|---|
| **Réel** | Exécuté et vérifié par des tests ou une exécution locale reproductible. |
| **Simulé** | Le chemin de code existe et est testé, mais avec un transport simulé ; aucun appel distant réel n'a été validé. |
| **Non connecté** | Contrat ou interface présente, sans intégration active. L'interface doit l'afficher comme tel. |

---

## Interface & Experience Upgrade — travail vérifié

- Navigation et shell visuel unifiés sur toutes les pages.
- Pages locales ajoutées pour Finance, Ads Intelligence, Assistant IA,
  AI Studio, Support, Automatisations et Comptes.
- Les routes HTTP et les modules locaux sont couverts par des tests.
- WooCommerce peut lire les produits/variantes, mettre à jour prix/stock et lire
  les commandes via REST lorsqu'une boutique test fournit consumer key/secret.
- Amazon peut effectuer l'échange OAuth LWA lorsque refresh token, client ID et
  client secret sont configurés.
- TikTok Shop peut vérifier une réponse API signée lorsqu'app key, app secret
  et access token sont configurés.
- AliExpress peut signer et tester l'API Open Platform lorsqu'app key et app
  secret sont configurés.
- Shopify reste validé par transports simulés; aucun test réel n'a été exécuté
  contre une boutique de production ou développement.
- Un test réel optionnel est disponible dans `tests/test_external_real.py`.
  Il utilise uniquement `SHOPIFY_TEST_DOMAIN` et `SHOPIFY_TEST_TOKEN`; sans ces
  secrets, il reste explicitement ignoré.
- Le test Shopify réel est séparé de la CI unitaire et déclenchable manuellement.
  Les appels peuvent répondre HTTP 403 si la boutique impose une IP allowlist
  et que le runner GitHub n'est pas autorisé. Le script local
  `scripts/test-shopify.ps1` permet de tester depuis une machine autorisée avec
  saisie masquée du jeton.
- Amazon, eBay, TikTok Shop et les fournisseurs distants restent explicitement
  non validés tant qu'aucun compte sandbox/test autorisé n'est configuré.
- Suite locale (hors test Shopify réel): **293 tests réussis**.

## Reliability fixes — version 0.4.5

- Migration SQLite v1→v2 testée sur une copie de la base réelle puis appliquée
  à la production après une sauvegarde fraîche : `integrity_check=ok`, produits
  2→2, commandes 0→0, fournisseurs 1→1, tâches 544→544.
- La migration préserve les règles historiques `automation_rules` et leurs
  états désactivés ; les nouvelles colonnes sont additives.
- Nouvelle sauvegarde locale `.enc` vérifiée ; archives locales DMENC1
  déchiffrables avec la clé existante. Aucune destination externe ni phrase
  secrète indépendante n'est configurée sur cette machine.
- Surveillance CSV du fournisseur #1 désactivée en l'absence de
  `data/supplier_snapshots/1.csv`. Une reprise en file a été annulée avec une
  entrée `task_runs`; les 129 tâches déjà échouées sont restées inchangées.
- `suppliers_due()` ignore les CSV sans source réelle ; le catalogue local
  n'est plus transformé en instantané prétendument externe.
- Les modules Finance, Ads, Assistant, Support, Studio, Comptes et Publication
  restent des modules internes sans routes/UI complètes ; ils ne sont pas
  présentés comme une version 1.0 livrée.
- Suite complète : **282 tests réussis**.

## Socle

| Module | État | Preuve |
|---|---|---|
| Base SQLite, migrations additives | Réel | Migration 1→2 vérifiée sur copie réelle et appliquée après sauvegarde ; intégrité `ok`, lignes métier préservées |
| Chiffrement AES-256-GCM, `redact()` | Réel | tests Sprint 1 |
| Sauvegarde / restauration | Réel | API SQLite backup, restauration sur copie, intégrité et clé vérifiées |
| Tarification `resolve_price`, marges | Réel | tests Sprint 1 |
| Notifications, déduplication | Réel | tests Sprint 1–4.1 |
| Moteur de tâches, bail, reprise | Réel | résultats typés, planification persistante, exécution ciblée et reprise testées |
| Registre d'idempotence locale | Réel | `external_operations`, tests Sprint 3.1.1 |

## Boutiques

| Fonction | État | Détail |
|---|---|---|
| Shopify — lecture produits/variantes | Simulé | GraphQL `products`, tests avec transport simulé |
| Shopify — mise à jour prix | Simulé | `productVariantsBulkUpdate`, idempotence **locale** |
| Shopify — mise à jour stock | Simulé | `inventorySetQuantities`, CAS `changeFromQuantity` |
| Shopify — import commandes | Simulé | GraphQL `orders`, pagination curseur |
| Shopify — fulfillment | Simulé | `fulfillmentCreate`, verrou local + relecture |
| Shopify — mise à jour de suivi | Simulé | `fulfillmentTrackingInfoUpdate` |
| Shopify — version API | Réel | `SHOPIFY_API_VERSION`, défaut `2026-10` |
| Shopify — scopes | Réel (lecture) | `currentAppInstallation.accessScopes`, manquants signalés |
| Shopify — historique commandes | Réel (qualification) | 60 jours / étendu / inconnu selon `read_all_orders` |
| eBay / Amazon / WooCommerce | Non connecté | squelettes honnêtes, aucun faux succès |

### Portées Shopify vérifiées

- Produits : `read_products`, `write_products`.
- Inventaire : `read_inventory`, `write_inventory`.
- Commandes : `read_orders` (+ `read_all_orders` pour l'historique étendu).
- Expédition : `read_orders` **et au moins une** de
  `write_assigned_fulfillment_orders`,
  `write_merchant_managed_fulfillment_orders`,
  `write_third_party_fulfillment_orders`.
- `fulfill_and_ship_orders` : permission applicative signalée séparément.

## Idempotence des mutations

| Mutation | Directive Shopify `@idempotent` | Protection DropMaster |
|---|---|---|
| `inventorySetQuantities` | Oui (documentée) | Directive + CAS `changeFromQuantity` |
| `productVariantsBulkUpdate` | Non utilisée | Registre local, empreinte, vérification distante |
| `fulfillmentCreate` | Non utilisée | Verrou/bail, relecture des expéditions, `review_required` si incertain |
| `fulfillmentTrackingInfoUpdate` | Non utilisée | Vérification de l'expédition existante |

En cas de timeout : état `uncertain`, aucun retry aveugle. La vérification
distante confirme ou laisse la commande en revue manuelle.

## Commandes et fulfillment

| Fonction | État | Détail |
|---|---|---|
| Import, anti-doublon, PII chiffrées | Réel (local) / Simulé (Shopify) | SQLite réel ; Shopify simulé |
| Préparation commande fournisseur | Réel | aucune commande passée automatiquement |
| Validation humaine obligatoire | Réel | `awaiting_validation → approved` |
| Enregistrement référence fournisseur | Réel (saisie manuelle) | mode simulation par défaut |
| Synchronisation tracking → Shopify | Simulé | appel GraphQL simulé en test |
| Statuts client / fournisseur séparés | Réel | tables et contraintes distinctes |
| Historique complet | **Non garanti** sans `read_all_orders` | l'UI affiche « import partiel » |

## Recherche produits — Sprint 4.1

| Module | État | Détail |
|---|---|---|
| Product Finder, catalogue, filtres | Réel (local) | `/research`, `/research/finder`, tests HTTP |
| Saisie manuelle | Réel (local) | observation par champ, provenance complète |
| Import CSV (mapping auto/manuel, erreurs par ligne) | Réel (local) | fichier fourni par l'opérateur |
| Registre des sources `data_sources` | Réel (local) | 7 sources amorcées, états explicites |
| Observations `research_observations` | Réel (local) | source, date, confiance, `raw_json`, `is_simulated` |
| Historique des imports | Réel (local) | `research_imports` + `research_import_rows` |
| Déduplication | Réel (local) | URL normalisée, identifiant source, titre normalisé |
| Création de brouillon | Réel (local) | moteur tarifaire réutilisé, statut `paused`, **aucune publication** |
| Protection SSRF (validation, DNS, redirections, IP épinglée, taille, timeout) | Réel (tests unitaires) | cibles privées/réservées/metadata refusées |
| Téléchargement réseau réel d'une page produit | **Simulé** | extraction OG/JSON-LD testée avec transport simulé ; aucune page publique réelle validée |
| Extraction de page (Open Graph, JSON-LD) | Simulé | tests sur HTML simulé |
| Trending / Ads Spy | Non connecté | sources `trending` et `ads` marquées `not_connected` |
| Score produit (4.2) | Réel (local, déterministe) | moteur versionné 1.0.0, historique, explication, filtres |
| IA / Assistant | Non connecté | aucune donnée envoyée à l'extérieur |

### Règles de provenance appliquées

- Chaque valeur affichée provient d'une observation avec `source_id`,
  `observed_at`, `confidence`, `raw_json` et `is_simulated`.
- Une valeur absente reste **« Non vérifié »** : ni prix, ni stock, ni ventes
  ne sont inventés.
- Deux URL différentes avec le même titre normalisé ne créent pas deux fiches
  automatiquement : la seconde observation est rattachée et signalée comme
  doublon.
- La création de brouillon exige un coût vérifié. Sans coût, elle est refusée.

### Sécurité URL

- Schémas autorisés : `http`, `https` uniquement.
- Ports autorisés : 80 et 443.
- Refus des identifiants dans l'URL, de `localhost`, des suffixes internes,
  des IP privées, réservées, link-local, loopback et des metadata cloud.
- Résolution DNS avant chaque connexion, refus si **une** adresse résolue est
  interdite.
- Connexion épinglée sur l'IP validée, nom d'hôte conservé pour TLS et `Host`
  (protection contre le DNS rebinding).
- Chaque redirection est revalidée avec les mêmes règles.
- Taille maximale et timeout bornés.
- Aucun contournement d'authentification, de captcha ou de protection de site.

---

## Scoring produit — Sprint 4.2

| Module | État | Détail |
|---|---|---|
| Moteur déterministe et versionné | Réel (local) | `ENGINE_VERSION = 1.0.0`, pondérations stockées en base |
| Six sous-scores | Réel (local) | formules pures testées avec valeurs connues |
| Couverture pondérée, seuil 50 % | Réel (local) | `null` si couverture insuffisante, renormalisation sinon |
| Confiance et fraîcheur | Réel (local) | fiabilité source × paliers de fraîcheur |
| Historique des scores | Réel (local) | `research_scores`, déduplication des recalculs identiques |
| Explication des changements | Réel (local) | écarts par critère et au global |
| Détection des scores obsolètes | Réel (local) | statut `stale` au-delà de 90 jours |
| Alertes de variation | Réel (local) | notification au-delà de 5 points, anti-doublon |
| Filtres et comparaison | Réel (local) | score, confiance, obsolète, couverture insuffisante |
| Priorisation automatique | Réel (local) | « mérite une analyse approfondie » au-delà de 70/100 avec confiance ≥ 50 % |
| Interface `/research/scoring` | Réel (local) | score, sous-scores, poids, confiance, fraîcheur, manquants |
| Protection anti-fusion abusive | Réel (local) | identifiant/catégorie/niche différents = pas de fusion |

### Règles de scoring appliquées

- Aucun sous-score n'est inventé : une donnée absente donne `null`.
- `coverage = somme des poids disponibles / 1.0`.
- Couverture < 50 % : aucun score numérique, statut `insufficient`.
- Couverture ≥ 50 % : score pondéré sur les seuls critères disponibles,
  pondérations renormalisées, score signalé comme partiel.
- Fraîcheur : ≤ 7 j = 1.0 ; ≤ 30 j = 0.8 ; ≤ 90 j = 0.5 ; ≤ 180 j = 0.2 ;
  au-delà = 0.0.
- Confiance : moyenne pondérée de la fiabilité des sources disponibles,
  multipliée par la fraîcheur.
- Un score est un indicateur de recherche, jamais une garantie de ventes.
- Les pondérations officielles restent : Demande 25 %, Rentabilité 25 %,
  Concurrence 15 %, Fournisseur 15 %, Livraison 10 %, Publicité 10 %.

### Limites du scoring

- Les champs `advertisers`, `delivery_days` et `creative_sources` ne sont pas
  encore alimentés par une source connectée : ils restent `null` tant qu'une
  observation vérifiée n'existe pas.
- Les signaux `ads_signal` / `trend_signal` historiques sont lus comme
  provenance locale, sans appel externe.
- Aucun modèle d'IA n'intervient dans le calcul.

---


---

## Supplier Intelligence Engine - Sprint 4.3

| Module | Etat | Detail |
|---|---|---|
| Catalogue fournisseur local (`supplier_products`) | Reel (local) | SKU, GTIN/EAN/UPC, marque, image, dimensions, caracteristiques, variantes |
| Saisie manuelle d'offre | Reel (local) | observation horodatee, port vide = non verifie |
| Import CSV fournisseur | Reel (local) | mapping auto/manuel, erreurs par ligne, historique `supplier_offer_imports` |
| Decouverte via adaptateurs distants | Non connecte | AliExpress assiste, CJ/Amazon/Alibaba/API generique explicitement non connectes |
| Correspondance identifiants | Reel (local) | titre, marque, categorie, dimensions, image, caracteristiques, SKU, GTIN, variantes |
| Validation humaine des correspondances incertaines | Reel (local) | `suggested` => selection refusee jusqu'a confirmation |
| Variantes incompatibles | Reel (local) | aucune fusion automatique, confiance plafonnee, conflit affiche |
| Cout livre | Reel (local) | prix + port + frais obligatoires connus uniquement |
| Frais ou port inconnus | Reel (local) | exclus du classement, signales, jamais "moins cher" |
| Conversion de devise | Reel (local, manuelle) | taux exige source + date ; sans taux, conversion non verifiee |
| Comparaison multi-offres | Reel (local) | prix, port, cout livre, devise, delai, stock, MOQ, note, variantes, fraicheur |
| Historique des prix / disponibilite | Reel (local) | `supplier_price_observations`, empreinte anti-doublon |
| Intelligence des delais | Reel (local) | delais observes, delai promis, ecart ; non verifie si absent |
| Risques fournisseur | Reel (local) | hausse de prix, ruptures repetees, delais, note, inactivite, donnees obsoletes, variantes supprimees |
| Alertes dedupliquees | Reel (local) | `supplier_risk_events` + notifications, pas de doublon |
| Recherche d'alternatives | Reel (local) | offres completes, en stock, hors offre courante |
| Selection manuelle | Reel (local) | devis enregistre, variantes associees, autres offres conservees |
| Supplier Reliability Score | Reel (local) | moteur versionne, distinct du score produit, seuil de couverture 50 % |
| Watchlist | Reel (local) | ajout/retrait, raisons, alertes associees |
| Commandes ou paiements automatiques | **Inexistants par conception** | aucune fonction de commande/paiement fournisseur |

### Routes Sprint 4.3

- `/research/suppliers` - decouverte et offres.
- `/research/suppliers/{id}` - fiche fournisseur, fiabilite, risques, imports.
- `/research/{id}/suppliers` - correspondances, comparaison, selection.
- `/research/suppliers/compare` - comparaison detaillee normalisee.
- `/research/suppliers/watchlist` - watchlist, alertes, taux de change manuels.

### Regles appliquees

- Aucun taux de change, port, frais ou delai n'est invente : l'absence reste
  "Non verifie".
- Une correspondance fondee sur le seul titre n'est jamais automatique.
- Un GTIN identique est une preuve forte ; un GTIN different bloque la fusion.
- Le cout livre n'inclut que des frais connus ; les taxes/droits inconnus ne
  sont jamais presentes comme inclus.
- Une offre incomplete ne peut pas etre declaree la moins chere.
- La selection n'efface aucune autre offre : l'historique conserve les devis
  remplaces.
- Aucun remplacement silencieux de fournisseur sur un produit deja vendu.
- Aucune commande, aucun paiement : la selection alimente la recherche et le
  brouillon, jamais le fournisseur.

### Limites Sprint 4.3

- Aucune API fournisseur distante n'est connectee ni validee : AliExpress reste
  assiste (extension non connectee), CJ/Amazon/Alibaba/API generique restent
  non connectes.
- Les taux de change sont saisis manuellement avec source et date ; aucun flux
  automatique n'est utilise.
- Les delais "reels" ne sont renseignes que si une observation de livraison
  existe ; sinon le critere livraison reste non verifie.

## Comment vérifier

```powershell
cd dropmaster
& "C:\Users\law\AppData\Local\Programs\Python\Python314\python.exe" -m pytest -q
```

Résultat à la livraison du Sprint 4.4 : **248 tests passent**.

## Limites explicites

- Aucun test n'a été exécuté contre une boutique Shopify réelle : les appels
  GraphQL sont validés par des transports simulés. La structure des requêtes,
  les portées et les comportements CAS doivent être confirmés sur une boutique
  de développement avec des produits et commandes de test.
- Aucun téléchargement réel de page produit n'a été validé dans la suite de
  tests : le chemin réseau existe, mais l'extraction est prouvée sur HTML
  simulé. Il faut une validation manuelle sur quelques URL publiques autorisées.
- Le dédoublonnage par titre normalisé est volontairement conservateur : il
  évite les doublons mais peut rattacher deux variantes distinctes portant le
  même titre. Une décision humaine reste possible depuis la fiche.
- L'extracteur URL lit Open Graph et JSON-LD. Il ne devine aucun prix absent
  et ne contourne aucune protection anti-bot.
- Aucune API de commande fournisseur officielle n'est intégrée : le logiciel
  prépare et enregistre, il ne paie ni ne commande.
- Trending et Ads ne disposent d'aucune source connectée : ils afficheront
  « non connecté » tant qu'un import autorisé n'est pas configuré.

## Trending Intelligence Engine - Sprint 4.4

| Module | Etat | Detail |
|---|---|---|
| Observations horaires / historiques | Reel (local) | import manuel ou CSV, provenance, unite, devise, periode, source, confiance |
| Analytics 24 h / 7 j / 30 j / 90 j | Reel (local) | croissance calculée uniquement pour des périodes comparables |
| Accélération / volatilité | Reel (local) | calcul déterministe depuis les observations comparables |
| Lifecycle | Reel (local) | emerging, growing, peak, declining, dormant, insufficient |
| Hystérésis | Reel (local) | changement confirmé sur plusieurs snapshots configurables |
| Confiance | Reel (local) | fiabilité source, fraîcheur, observations, comparabilité |
| Watchlists / alertes | Reel (local) | listes multiples, commentaires, seuils, déduplication |
| Trend-to-Product | Reel (local) | conversion vers Product Finder, scoring et brouillon |
| Pages Trending | Reel (local) | dashboard, détail, catégories, watchlist, import |
| API externes de tendances | Non connecté | aucune intégration distante autorisée |
| Données simulées | Explicitement marqué | jamais présentées comme ventes ou tendances réelles |

Routes réelles :
`/research/trending`, `/research/trending/{id}`,
`/research/trending/categories`, `/research/trending/watchlist`,
`/research/trending/import`.

Vérification à la livraison du Sprint 4.4 : **248 tests passent**.

## Sprint 0 — Reliability & Engineering Foundation

| Sujet | État | Preuve |
|---|---|---|
| Version applicative | Réel | `app.__version__ = 0.4.5`, FastAPI et `/api/health` utilisent la même source |
| Version SQLite | Réel | `user_version=2`; copie réelle v1→v2 migrée, données préservées |
| Sauvegarde / restauration | Réel | archive locale créée, déchiffrée et vérifiée ; restauration sur copie testée |
| Hystérésis Trending | Réel | compteur persistant, candidats interrompus/remplacés et transitions testés |
| Planification Trending | Réel | 240 min (recalcul), 60 min (watchlists), prochaine échéance persistée |
| Tâches | Réel | statuts `success/partial/failed/skipped_no_source/uncertain`; exécution exacte par ID |
| Protection locale | Réel | hôte loopback + Origin/Referer/Sec-Fetch-Site sur mutations |
| Pagination | Réel | pages serveur de 50 produits et annonces; recherches Sync limitées |
| Sources de tendance externes | Non connecté | aucune source distante autorisée/validée |

Mesures SQL faites exclusivement sur une base temporaire, avec récupération
complète avant et page de 50 après :

| Taille | Produits : avant → après | Sync : 200 → 50 |
|---:|---:|---:|
| 1 000 | 5,84 ms → 4,64 ms | 4,60 ms → 4,66 ms |
| 5 000 | 11,19 ms → 4,99 ms | 5,00 ms → 4,87 ms |
| 10 000 | 18,08 ms → 6,35 ms | 5,63 ms → 5,36 ms |

Suite complète : **282 tests réussis**. La migration de la base réelle a été
vérifiée sur une copie fraîche (`user_version` 1→2, intégrité `ok`, clé
présente, comptes de lignes métier inchangés), puis appliquée à la production
après une nouvelle sauvegarde. Après redémarrage, `/api/health` retourne HTTP
200 et la version 0.4.5 ; les 17 pages principales et Trending vérifiées
retournent HTTP 200.
