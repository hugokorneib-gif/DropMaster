# DROPMASTER - contexte permanent du projet

Version applicative : `1.0.0` (source unique : `app/__init__.py`).

## Architecture

- Python 3.14 / FastAPI / SQLite / HTML serveur / JavaScript minimal.
- Point d'entrée : `python run.py`, port local `127.0.0.1:8010`.
- Données locales : `data/dropmaster.db`, clé `data/secret.key`, logs et sauvegardes.
- Couche métier modulaire sous `app/` ; repositories/services/rules/views sous `app/research/`.

## Socle confirmé

- Core : produits, fournisseurs, boutiques, tarification, brouillons, sauvegarde.
- Monitoring : surveillance fournisseur, synchronisation boutique, réparations, tâches.
- Orders : Shopify GraphQL simulé, fulfillment semi-automatique, PII chiffrée.
- Product Finder : imports manuel/CSV/URL, provenance, doublons, SSRF.
- Scoring : moteur versionné 1.0.0, couverture, fraîcheur, confiance, historique.
- Supplier Intelligence : offres, coûts livrés, FX, risques, reliabilité, watchlists.
- Trending 4.4 : observations, analytics temporelles, lifecycle, watchlists, alertes,
  conversion vers la recherche et intégration des fournisseurs.

## Règles non négociables

- Aucun chiffre inventé ni source externe non autorisée.
- Une donnée simulée reste étiquetée comme simulée.
- Chaque observation conserve source, date, unité, période, confiance et JSON brut.
- Les métriques de nature différente ne sont jamais mélangées.
- Une croissance n'est calculée que pour des observations comparables.
- Toute publication ou commande fournisseur reste une action humaine.
- Les migrations SQLite sont additives et préservent les anciennes données.

## Sprint 4.4

- Schéma : `trend_versions`, `trend_products`, `trend_observations`,
  `trend_imports`, `trend_snapshots`, `trend_transitions`,
  `trend_watchlists`, `trend_watchlist_items`, `trend_alerts`.
- Algorithmes : `app/research/trend_rules.py`.
- Accès SQLite : `app/research/trend_repository.py`.
- Orchestration : `app/research/trend_service.py`.
- Interface : `app/research/trend_views.py` et routes `/research/trending*`.
- Tests : `tests/test_sprint44.py`.

## Sprint 0 — Reliability Foundation

- Git local initialisé sur `reliability-foundation`; aucune remote GitHub
  configurée. `data/`, clés, `.env`, logs et sauvegardes sont ignorés.
- Sauvegarde locale fraîche vérifiée ; `integrity_check=ok`. Aucune copie
  externe ni phrase secrète indépendante n'est configurée.
- `PRAGMA user_version` est géré par des migrations additives. La migration
  réelle v1→v2 a été vérifiée sur une copie fraîche, puis appliquée après une
  nouvelle sauvegarde ; intégrité `ok` et comptes métier préservés.
- Le candidat d'hystérésis Trending est stocké avec son compteur de
  confirmations dans `trend_products`.
- Les tâches Trending ont des prochaines exécutions persistées : recalcul
  toutes les 240 minutes et scan des watchlists toutes les 60 minutes par défaut.
- Les tâches produisent un résultat explicite et l'action manuelle utilise
  une réservation par ID.
- Les opérations HTTP mutantes contrôlent hôte local et origine ; le serveur
  `run.py` écoute sur `127.0.0.1`.
- Les listes Produits et Sync utilisent une pagination serveur de 50 éléments.
- Le fournisseur CSV #1 est désactivé faute d'instantané fourni. Une reprise
  en attente a été annulée avec trace ; l'historique des tâches échouées est
  préservé.
- Le serveur a été redémarré sur `127.0.0.1:8010`; `/api/health` annonce 1.0.0
  et les pages principales/Trending vérifiées répondent HTTP 200.
- Finance/Ads/Assistant/Support/Studio/Comptes/Publication existent comme
  modules locaux reliés à des routes/UI.
- WooCommerce supporte produits, prix, stock et lectures de commandes via REST;
  les opérations restent soumises aux identifiants test autorisés.
- Amazon LWA et TikTok Shop disposent de tests de connexion authentifiés; les
  appels réels restent bloqués sans comptes/sandbox autorisés.
- AliExpress Open Platform signe les appels lorsqu'app key/app secret sont
  présents; aucun prix ou stock réel n'est déclaré sans réponse vérifiée.
- Dernière suite complète validée : 289 tests.

## États

- Réel local : SQLite, règles déterministes, interfaces, watchlists, alertes locales.
- Simulé : chemins Shopify et certaines sources explicitement simulées.
- Non connecté : APIs recherche, ads, marketplace et fournisseur distants non validées.
