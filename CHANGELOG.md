# Journal des modifications

## 0.4.4 — Sprint 4.4 / Reliability Foundation

- Centralisation de la version applicative, exposée dans les métadonnées
  FastAPI et `/api/health`.
- Version de schéma SQLite 1 et migration additive depuis la version 0.
- Persistance du candidat et du compteur d'hystérésis Trending ; une transition
  de cycle de vie est historisée une seule fois.
- Planifications Trending configurables (recalcul par défaut toutes les
  240 minutes, watchlists toutes les 60 minutes), avec prochaine échéance
  persistée.
- Exécution manuelle limitée à la tâche demandée et statuts explicites :
  `success`, `partial`, `failed`, `skipped_no_source`, `uncertain`.
- Fermeture explicite des connexions SQLite ; restauration de sauvegarde et
  récupération de la clé vérifiées sur des copies temporaires.
- Requêtes mutantes HTTP limitées aux hôtes loopback et à la même origine.
- Pagination serveur des pages Produits et Sync.
- Tests de pagination sur des bases temporaires de 1 000, 5 000 et 10 000
  enregistrements ; aucune mesure n'a été faite sur la base réelle.
- Affichage de la page des tâches compatible avec les lignes SQLite.
- Suite complète : 266 tests réussis.

Les flux externes de tendances restent non connectés ; les connecteurs simulés
restent explicitement identifiés.
