# Journal des modifications

## 0.4.5 — Reliability fixes and 1.0 groundwork

- Passage du schéma SQLite à la version 2 ; migration additive depuis v1,
  avec conservation des règles d'automatisation historiques.
- Sauvegardes locales chiffrées conservées, format portable disponible avec
  `DROPMASTER_BACKUP_PASSPHRASE`; copie externe refusée sans clé indépendante.
- Noms de sauvegarde uniques et création exclusive pour ne jamais écraser une archive.
- Surveillance CSV suspendue quand l'instantané fourni par l'opérateur manque ;
  aucune donnée du catalogue local n'est transformée en source externe.
- Suppression de la clôture automatique des tâches échouées et de la reprise
  qui modifiait leur historique.
- Corrections de compatibilité HTTPX, métadonnées des connecteurs, marge
  financière, attribution des bénéfices produits, import Ads et signalement
  d'échec Ollama.
- Version applicative maintenue à 0.4.5 : l'interface 1.0 et les intégrations
  tierces ne sont pas déclarées livrées.
- Migration v1→v2 appliquée à la base réelle après sauvegarde fraîche ;
  `integrity_check=ok` et comptes produits, commandes, fournisseurs et tâches
  inchangés. Surveillance du fournisseur CSV #1 désactivée faute de source ;
  la reprise en attente est tracée comme annulée, les tâches échouées restent
  inchangées.
- Validation finale : **282 tests réussis**. Aucune copie de sauvegarde
  externe n'est configurée.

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
## 1.0 — Interface & Experience Upgrade (avancement vérifié)

- Interface professionnelle unifiée avec navigation étendue.
- Pages locales ajoutées : Finance, Ads Intelligence, Assistant IA, AI Studio,
  Support, Automatisations et Comptes.
- Module WooCommerce étendu à la lecture des produits, prix, stock et commandes.
- Les intégrations externes restent distinguées jusqu'à validation sur un compte
  ou sandbox autorisé.
- Suite complète étendue : 289 tests réussis.

## Release locale 1.0.0 — validation Shopify

- Ajout d'un test réel optionnel Shopify sur compte test.
- Les credentials sont lus uniquement depuis
  `SHOPIFY_TEST_DOMAIN` et `SHOPIFY_TEST_TOKEN`.
- Sans credentials, le test est explicitement ignoré et ne compte pas comme
  validation réelle.
- Suite complète : 292 tests réussis, 1 test réel ignoré sans credentials.
