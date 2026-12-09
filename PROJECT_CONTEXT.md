# DROPMASTER - contexte permanent du projet

Version applicative : `0.4.4` (source unique : `app/__init__.py`).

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
- L'archive SQLite protégée a été restaurée sur copie temporaire et sa clé
  comparée exactement ; `integrity_check=ok`.
- `PRAGMA user_version` est géré par une migration additive 0→1. La migration
  a été testée sur une copie de sauvegarde, puis appliquée à la base réelle
  après une nouvelle sauvegarde ; intégrité `ok` et lignes métier préservées.
- Le candidat d'hystérésis Trending est stocké avec son compteur de
  confirmations dans `trend_products`.
- Les tâches Trending ont des prochaines exécutions persistées : recalcul
  toutes les 240 minutes et scan des watchlists toutes les 60 minutes par défaut.
- Les tâches produisent un résultat explicite et l'action manuelle utilise
  une réservation par ID.
- Les opérations HTTP mutantes contrôlent hôte local et origine ; le serveur
  `run.py` écoute sur `127.0.0.1`.
- Les listes Produits et Sync utilisent une pagination serveur de 50 éléments.
- Dernière suite complète validée : 266 tests.

## États

- Réel local : SQLite, règles déterministes, interfaces, watchlists, alertes locales.
- Simulé : chemins Shopify et certaines sources explicitement simulées.
- Non connecté : APIs recherche, ads, marketplace et fournisseur distants non validées.
