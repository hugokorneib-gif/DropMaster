-- DROPMASTER — schéma SQLite initial v1; évolutions versionnées dans app/db.py
-- Exécution : sqlite3 dropmaster.db < schema.sql
-- Compatible SQLite 3.35+ (clés étrangères, STRICT non requis pour compat).

PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

-- ============================================================
-- 1. SOCLE / UTILISATEURS
-- ============================================================

CREATE TABLE IF NOT EXISTS users (
  id            INTEGER PRIMARY KEY,
  email         TEXT NOT NULL UNIQUE,
  display_name  TEXT NOT NULL,
  password_hash TEXT,                 -- NULL si auth locale désactivée
  role          TEXT NOT NULL DEFAULT 'owner' CHECK (role IN ('owner','member','viewer')),
  locale        TEXT NOT NULL DEFAULT 'fr',
  created_at    TEXT NOT NULL DEFAULT (datetime('now')),
  last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS app_settings (
  key        TEXT PRIMARY KEY,
  value      TEXT NOT NULL,           -- JSON encodé
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ============================================================
-- 2. BOUTIQUES / CANAUX
-- ============================================================

CREATE TABLE IF NOT EXISTS stores (
  id              INTEGER PRIMARY KEY,
  name            TEXT NOT NULL,
  channel         TEXT NOT NULL CHECK (channel IN
                    ('shopify','ebay_api','ebay_mip','amazon','etsy','tiktok_shop',
                     'woocommerce','wix','facebook_marketplace')),
  domain          TEXT,
  external_id     TEXT,               -- shop id côté plateforme
  currency        TEXT NOT NULL DEFAULT 'EUR',
  country         TEXT NOT NULL DEFAULT 'FR',
  status          TEXT NOT NULL DEFAULT 'disconnected'
                    CHECK (status IN ('disconnected','connected','error','expired')),
  sync_cursor     TEXT,               -- curseur de synchro incrémentale
  last_sync_at    TEXT,
  last_error      TEXT,
  is_default      INTEGER NOT NULL DEFAULT 0,
  created_at      TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_stores_channel ON stores(channel);

-- Jetons chiffrés : jamais en clair. `secret_enc` = AES-GCM(base64),
-- `key_ref` = référence vers le coffre OS (Windows Credential Manager / DPAPI).
CREATE TABLE IF NOT EXISTS store_credentials (
  id           INTEGER PRIMARY KEY,
  store_id     INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
  kind         TEXT NOT NULL,          -- 'oauth_token','api_key','app_secret'
  secret_enc   TEXT NOT NULL,
  key_ref      TEXT,
  scopes       TEXT,                   -- JSON array
  expires_at   TEXT,
  rotated_at   TEXT,
  UNIQUE (store_id, kind)
);

-- ============================================================
-- 3. FOURNISSEURS / CONNECTEURS
-- ============================================================

CREATE TABLE IF NOT EXISTS suppliers (
  id             INTEGER PRIMARY KEY,
  slug           TEXT NOT NULL UNIQUE,  -- 'aliexpress','cj','banggood','csv_custom'
  name           TEXT NOT NULL,
  connector_type TEXT NOT NULL CHECK (connector_type IN
                   ('api','scrape_gated','csv','xml','json','manual')),
  country        TEXT,
  capabilities   TEXT NOT NULL DEFAULT '{}',  -- JSON: import, price, stock, order, tracking
  status         TEXT NOT NULL DEFAULT 'available',
  notes          TEXT,
  created_at     TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS supplier_credentials (
  id          INTEGER PRIMARY KEY,
  supplier_id INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,
  secret_enc  TEXT NOT NULL,
  key_ref     TEXT,
  expires_at  TEXT,
  UNIQUE (supplier_id)
);

CREATE TABLE IF NOT EXISTS supplier_products (
  id                INTEGER PRIMARY KEY,
  supplier_id       INTEGER NOT NULL REFERENCES suppliers(id),
  external_id       TEXT NOT NULL,
  url               TEXT,
  title             TEXT NOT NULL,
  raw               TEXT,               -- JSON brut de la source
  cost              REAL NOT NULL DEFAULT 0,
  shipping_cost     REAL NOT NULL DEFAULT 0,
  currency          TEXT NOT NULL DEFAULT 'EUR',
  rating            REAL,
  reviews_count     INTEGER,
  sold_count        INTEGER,
  ship_from         TEXT,
  delivery_days_min INTEGER,
  delivery_days_max INTEGER,
  stock             INTEGER,
  moq               INTEGER NOT NULL DEFAULT 1,
  last_checked_at   TEXT,
  -- Sprint 4.3 - identité produit et coût livré vérifiable
  sku               TEXT,
  gtin              TEXT,
  brand             TEXT,
  category          TEXT,
  image_url         TEXT,
  dimensions        TEXT,
  features          TEXT,
  variants          TEXT,               -- JSON liste/dict de variantes
  mandatory_fees    REAL,
  shipping_known    INTEGER NOT NULL DEFAULT 0,
  fees_known        INTEGER NOT NULL DEFAULT 0,
  data_source       TEXT,               -- manual, csv, api, catalog
  updated_at        TEXT,
  created_at        TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (supplier_id, external_id)
);
CREATE INDEX IF NOT EXISTS idx_sp_price ON supplier_products(cost, shipping_cost);
CREATE INDEX IF NOT EXISTS idx_sp_checked ON supplier_products(last_checked_at);

-- ============================================================
-- 4. CATALOGUE LOCAL
-- ============================================================

CREATE TABLE IF NOT EXISTS products (
  id                INTEGER PRIMARY KEY,
  primary_supplier_id INTEGER REFERENCES suppliers(id),
  source_product_id INTEGER REFERENCES supplier_products(id),
  title             TEXT NOT NULL,
  description_html  TEXT,
  vendor            TEXT,
  product_type      TEXT,
  tags              TEXT,
  status            TEXT NOT NULL DEFAULT 'active'
                      CHECK (status IN ('active','paused','archived','error')),
  target_price      REAL,
  min_margin_pct    REAL NOT NULL DEFAULT 35,
  cost_snapshot     REAL,             -- coût au dernier contrôle
  score             REAL,             -- Product Intelligence 0-100
  score_breakdown   TEXT,             -- JSON par critère
  created_at        TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at        TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_products_status ON products(status);
CREATE INDEX IF NOT EXISTS idx_products_score ON products(score DESC);

CREATE TABLE IF NOT EXISTS product_variants (
  id                 INTEGER PRIMARY KEY,
  product_id         INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  supplier_variant_id TEXT,
  sku                TEXT,
  option1_name       TEXT,
  option1_value      TEXT,
  option2_name       TEXT,
  option2_value      TEXT,
  cost               REAL NOT NULL DEFAULT 0,
  price              REAL,
  stock              INTEGER NOT NULL DEFAULT 0,
  weight_g           INTEGER,
  barcode            TEXT,
  is_active          INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_variants_product ON product_variants(product_id);

CREATE TABLE IF NOT EXISTS product_images (
  id         INTEGER PRIMARY KEY,
  product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  url        TEXT NOT NULL,
  local_path TEXT,                    -- stockage local après téléchargement
  position   INTEGER NOT NULL DEFAULT 0,
  is_primary INTEGER NOT NULL DEFAULT 0,
  width      INTEGER,
  height     INTEGER,
  checksum   TEXT
);

CREATE TABLE IF NOT EXISTS drafts (
  id            INTEGER PRIMARY KEY,
  product_id    INTEGER REFERENCES products(id) ON DELETE SET NULL,
  store_id      INTEGER REFERENCES stores(id),
  payload       TEXT NOT NULL,        -- JSON fiche prête à publier
  state         TEXT NOT NULL DEFAULT 'draft'
                  CHECK (state IN ('draft','ready','scheduled','published','failed')),
  publish_at    TEXT,
  last_error    TEXT,
  created_at    TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Une annonce publiée = lien produit local <-> produit boutique
CREATE TABLE IF NOT EXISTS listings (
  id                   INTEGER PRIMARY KEY,
  product_id           INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  store_id             INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
  external_listing_id  TEXT,
  external_variant_map TEXT,          -- JSON {variant_id: external_variant_id}
  published_price      REAL,
  published_at         TEXT,
  state                TEXT NOT NULL DEFAULT 'published',
  drift                TEXT,           -- JSON différences local vs boutique
  last_sync_at         TEXT,
  UNIQUE (product_id, store_id)
);
CREATE INDEX IF NOT EXISTS idx_listings_store ON listings(store_id);

-- ============================================================
-- 5. TARIFICATION
-- ============================================================

-- Formule : S = (C + C*M + P) / (1 - F) + K
CREATE TABLE IF NOT EXISTS pricing_rules (
  id             INTEGER PRIMARY KEY,
  name           TEXT NOT NULL,
  scope          TEXT NOT NULL DEFAULT 'global'
                   CHECK (scope IN ('global','supplier','store','product','price_band')),
  supplier_id    INTEGER REFERENCES suppliers(id),
  store_id       INTEGER REFERENCES stores(id),
  product_id     INTEGER REFERENCES products(id),
  min_cost       REAL,
  max_cost       REAL,
  margin_pct     REAL NOT NULL DEFAULT 0.10,   -- M
  profit_fixed   REAL NOT NULL DEFAULT 0,      -- P
  fee_pct        REAL NOT NULL DEFAULT 0.15,   -- F
  fee_fixed      REAL NOT NULL DEFAULT 0,      -- K
  min_margin_pct REAL NOT NULL DEFAULT 0,
  round_mode     TEXT NOT NULL DEFAULT 'none'
                   CHECK (round_mode IN ('none','up_99','up_90','up_int','nearest_50c')),
  priority       INTEGER NOT NULL DEFAULT 100,
  is_active      INTEGER NOT NULL DEFAULT 1,
  created_at     TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_rules_priority ON pricing_rules(priority);

CREATE TABLE IF NOT EXISTS price_history (
  id              INTEGER PRIMARY KEY,
  product_id      INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  variant_id      INTEGER REFERENCES product_variants(id) ON DELETE CASCADE,
  source          TEXT NOT NULL CHECK (source IN ('supplier','store','manual')),
  old_cost        REAL,
  new_cost        REAL,
  old_price       REAL,
  new_price       REAL,
  delta_pct       REAL,
  reason          TEXT,
  created_at      TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_price_hist ON price_history(product_id, created_at);

CREATE TABLE IF NOT EXISTS stock_history (
  id            INTEGER PRIMARY KEY,
  product_id    INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  variant_id    INTEGER REFERENCES product_variants(id) ON DELETE CASCADE,
  old_stock     INTEGER,
  new_stock     INTEGER,
  state         TEXT CHECK (state IN ('in_stock','out_of_stock','back_in_stock','low_stock')),
  created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ============================================================
-- 6. COMMANDES / FULFILLMENT / TRACKING
-- ============================================================

CREATE TABLE IF NOT EXISTS orders (
  id                 INTEGER PRIMARY KEY,
  store_id           INTEGER NOT NULL REFERENCES stores(id),
  external_order_id  TEXT NOT NULL,
  order_number       TEXT,
  customer_name      TEXT,
  customer_email     TEXT,
  customer_country   TEXT,
  currency           TEXT NOT NULL DEFAULT 'EUR',
  total_sale         REAL NOT NULL DEFAULT 0,
  total_cost         REAL NOT NULL DEFAULT 0,
  fees_total         REAL NOT NULL DEFAULT 0,
  ad_cost            REAL NOT NULL DEFAULT 0,
  profit_estimated   REAL,
  profit_actual      REAL,
  status             TEXT NOT NULL DEFAULT 'pending'
                       CHECK (status IN ('pending','ordered','shipped','delivered',
                                         'cancelled','refunded','error')),
  placed_at          TEXT,
  payload            TEXT,            -- JSON commande source
  created_at         TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at         TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (store_id, external_order_id)
);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status, created_at DESC);

CREATE TABLE IF NOT EXISTS order_items (
  id                  INTEGER PRIMARY KEY,
  order_id            INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  product_id          INTEGER REFERENCES products(id),
  variant_id          INTEGER REFERENCES product_variants(id),
  supplier_id         INTEGER REFERENCES suppliers(id),
  supplier_item_id    TEXT,
  title               TEXT NOT NULL,
  quantity            INTEGER NOT NULL DEFAULT 1,
  sale_price          REAL NOT NULL DEFAULT 0,
  cost_price          REAL NOT NULL DEFAULT 0,
  supplier_order_ref  TEXT
);
CREATE INDEX IF NOT EXISTS idx_items_order ON order_items(order_id);

CREATE TABLE IF NOT EXISTS fulfillments (
  id             INTEGER PRIMARY KEY,
  order_id       INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  supplier_id    INTEGER REFERENCES suppliers(id),
  mode           TEXT NOT NULL DEFAULT 'manual'
                   CHECK (mode IN ('manual','semi_auto','full_auto','fulfilled_by_us')),
  supplier_order_id TEXT,
  state          TEXT NOT NULL DEFAULT 'pending'
                   CHECK (state IN ('pending','submitted','paid','confirmed','failed','cancelled')),
  amount_paid    REAL,
  last_error     TEXT,
  submitted_at   TEXT,
  confirmed_at   TEXT
);

CREATE TABLE IF NOT EXISTS tracking_events (
  id            INTEGER PRIMARY KEY,
  order_id      INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  carrier       TEXT,
  tracking_no   TEXT,
  status        TEXT,                 -- 'info_received','in_transit','out_for_delivery','delivered','exception'
  location      TEXT,
  happened_at   TEXT,
  raw           TEXT,
  created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_tracking_order ON tracking_events(order_id, happened_at);

-- ============================================================
-- 7. SUPPORT / RETOURS
-- ============================================================

CREATE TABLE IF NOT EXISTS customer_messages (
  id          INTEGER PRIMARY KEY,
  store_id    INTEGER NOT NULL REFERENCES stores(id),
  order_id    INTEGER REFERENCES orders(id),
  external_id TEXT,
  direction   TEXT NOT NULL CHECK (direction IN ('in','out')),
  channel     TEXT,
  subject     TEXT,
  body        TEXT,
  language    TEXT,
  sentiment   TEXT,
  is_read     INTEGER NOT NULL DEFAULT 0,
  created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS support_tickets (
  id          INTEGER PRIMARY KEY,
  store_id    INTEGER REFERENCES stores(id),
  order_id    INTEGER REFERENCES orders(id),
  subject     TEXT NOT NULL,
  kind        TEXT CHECK (kind IN ('question','return','cancellation','dispute','refund')),
  priority    TEXT NOT NULL DEFAULT 'normal' CHECK (priority IN ('low','normal','high','urgent')),
  status      TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open','pending','waiting_customer','resolved','closed')),
  assignee_id INTEGER REFERENCES users(id),
  internal_note TEXT,
  created_at  TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS returns (
  id                INTEGER PRIMARY KEY,
  order_id          INTEGER NOT NULL REFERENCES orders(id),
  reason            TEXT,
  state             TEXT NOT NULL DEFAULT 'requested'
                      CHECK (state IN ('requested','approved','label_sent','in_transit','received','refunded','refused')),
  refund_amount     REAL,
  return_tracking_no TEXT,
  label_url         TEXT,
  created_at        TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ============================================================
-- 8. AUTOMATISATIONS / ORCHESTRATION
-- ============================================================

CREATE TABLE IF NOT EXISTS automation_rules (
  id           INTEGER PRIMARY KEY,
  name         TEXT NOT NULL,
  is_active    INTEGER NOT NULL DEFAULT 1,
  trigger_type TEXT NOT NULL,        -- 'price_change','stock_change','order_created','sync_error','schedule'
  trigger_json TEXT NOT NULL DEFAULT '{}',   -- {"op":"gt","value":15,"field":"delta_pct"}
  conditions_json TEXT NOT NULL DEFAULT '[]',
  actions_json TEXT NOT NULL DEFAULT '[]',   -- [{"type":"recalc_price"},{"type":"alert"}]
  requires_approval INTEGER NOT NULL DEFAULT 1,
  dry_run      INTEGER NOT NULL DEFAULT 1,
  last_run_at  TEXT,
  created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS tasks (
  id           INTEGER PRIMARY KEY,
  kind         TEXT NOT NULL,        -- 'price_check','stock_check','sync_store','fetch_tracking','publish'
  target_type  TEXT,                 -- 'product','order','store'
  target_id    INTEGER,
  priority     INTEGER NOT NULL DEFAULT 100,
  state        TEXT NOT NULL DEFAULT 'queued'
                 CHECK (state IN ('queued','running','done','failed','cancelled','waiting_approval')),
  result_status TEXT,
  attempts     INTEGER NOT NULL DEFAULT 0,
  run_after    TEXT,
  started_at   TEXT,
  finished_at  TEXT,
  last_error   TEXT,
  payload      TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_queue ON tasks(state, priority, run_after);

CREATE TABLE IF NOT EXISTS sync_logs (
  id          INTEGER PRIMARY KEY,
  store_id    INTEGER REFERENCES stores(id),
  supplier_id INTEGER REFERENCES suppliers(id),
  operation   TEXT NOT NULL,         -- 'pull_products','push_price','pull_orders','tracking'
  state       TEXT NOT NULL,         -- 'ok','partial','error'
  items_count INTEGER DEFAULT 0,
  message     TEXT,
  payload     TEXT,
  duration_ms INTEGER,
  created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ============================================================
-- 9. RECHERCHE PRODUITS / SOURCING
-- ============================================================

-- Registre des sources de données (provenance obligatoire).
CREATE TABLE IF NOT EXISTS data_sources (
  id           INTEGER PRIMARY KEY,
  key          TEXT NOT NULL UNIQUE,
  name         TEXT NOT NULL,
  kind         TEXT NOT NULL CHECK (kind IN
                 ('manual','csv','url','supplier','api','simulated')),
  base_url     TEXT,
  reliability  REAL,                  -- confiance indicative 0-1
  is_simulated INTEGER NOT NULL DEFAULT 0,
  status       TEXT NOT NULL DEFAULT 'available'
                 CHECK (status IN ('available','not_connected','error')),
  notes        TEXT,
  created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS research_products (
  id             INTEGER PRIMARY KEY,
  supplier_id    INTEGER REFERENCES suppliers(id),
  supplier_product_id INTEGER REFERENCES supplier_products(id),
  title          TEXT NOT NULL,
  category       TEXT,
  niche          TEXT,
  cost           REAL,
  suggested_price REAL,
  margin_ratio   REAL,
  score          REAL,                -- 0-100
  score_breakdown TEXT,               -- JSON pondérations
  ads_signal     TEXT,                -- JSON {fb: n, tiktok: n, x: n, oldest_days: n}
  trend_signal   TEXT,                -- JSON {12m: [...], seasonality: 'low|med|high'}
  competition    TEXT,                -- 'none','sweet_spot','saturated'
  status         TEXT NOT NULL DEFAULT 'new'
                   CHECK (status IN ('new','shortlisted','imported','rejected')),
  -- Sprint 4.1 — provenance et dedup
  url            TEXT,
  url_key        TEXT,
  title_key      TEXT,
  external_id    TEXT,
  description    TEXT,
  image_url      TEXT,
  currency       TEXT,
  stock          INTEGER,
  sold           INTEGER,
  rating         REAL,
  reviews        INTEGER,
  -- Sprint 4.3 - identité produit pour la correspondance fournisseur
  sku            TEXT,
  gtin           TEXT,
  brand          TEXT,
  dimensions     TEXT,
  features       TEXT,
  variants       TEXT,
  source_id      INTEGER REFERENCES data_sources(id),
  confidence     REAL,
  last_observed_at TEXT,
  draft_product_id INTEGER REFERENCES products(id),
  notes          TEXT,
  updated_at     TEXT,
  created_at     TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_research_score ON research_products(score DESC);

-- Historique des observations : aucune valeur sans source, date, confiance.
CREATE TABLE IF NOT EXISTS research_observations (
  id                  INTEGER PRIMARY KEY,
  research_product_id INTEGER NOT NULL
                        REFERENCES research_products(id) ON DELETE CASCADE,
  source_id           INTEGER REFERENCES data_sources(id),
  field               TEXT NOT NULL,
  value_text          TEXT,
  value_num           REAL,
  currency            TEXT,
  observed_at         TEXT NOT NULL,
  confidence          REAL,
  raw_json            TEXT,
  is_simulated        INTEGER NOT NULL DEFAULT 0,
  fingerprint         TEXT,
  created_at          TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_obs_research
  ON research_observations(research_product_id, observed_at);
CREATE INDEX IF NOT EXISTS idx_obs_source ON research_observations(source_id);

-- Historique des imports de recherche.
CREATE TABLE IF NOT EXISTS research_imports (
  id          INTEGER PRIMARY KEY,
  source_id   INTEGER REFERENCES data_sources(id),
  kind        TEXT NOT NULL CHECK (kind IN ('manual','csv','url')),
  filename    TEXT,
  url         TEXT,
  total       INTEGER NOT NULL DEFAULT 0,
  created     INTEGER NOT NULL DEFAULT 0,
  updated     INTEGER NOT NULL DEFAULT 0,
  skipped     INTEGER NOT NULL DEFAULT 0,
  errors      INTEGER NOT NULL DEFAULT 0,
  state       TEXT NOT NULL DEFAULT 'running'
                CHECK (state IN ('running','done','partial','failed')),
  message     TEXT,
  payload     TEXT,
  created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_research_imports_date
  ON research_imports(created_at);

CREATE TABLE IF NOT EXISTS research_import_rows (
  id                  INTEGER PRIMARY KEY,
  import_id           INTEGER NOT NULL
                        REFERENCES research_imports(id) ON DELETE CASCADE,
  row_number          INTEGER,
  title               TEXT,
  action              TEXT NOT NULL CHECK (action IN
                        ('created','updated','duplicate','error')),
  research_product_id INTEGER REFERENCES research_products(id),
  error               TEXT
);
CREATE INDEX IF NOT EXISTS idx_research_import_rows
  ON research_import_rows(import_id);

-- ============================================================
-- 9b. SCORING PRODUIT (Sprint 4.2)
-- ============================================================

CREATE TABLE IF NOT EXISTS scoring_versions (
  id          INTEGER PRIMARY KEY,
  version     TEXT NOT NULL UNIQUE,
  weights     TEXT NOT NULL,           -- JSON critère -> poids (somme 1.0)
  description TEXT,
  is_active   INTEGER NOT NULL DEFAULT 1,
  created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS research_scores (
  id                  INTEGER PRIMARY KEY,
  research_product_id INTEGER NOT NULL
                        REFERENCES research_products(id) ON DELETE CASCADE,
  engine_version      TEXT NOT NULL,
  weights             TEXT NOT NULL,
  score               REAL,             -- NULL si couverture < 50 %
  coverage            REAL NOT NULL DEFAULT 0,
  confidence          REAL,
  freshness           REAL,
  freshness_days      INTEGER,
  sub_scores          TEXT NOT NULL,    -- JSON critère -> score|null
  contributions       TEXT,             -- JSON détail pondéré renormalisé
  missing             TEXT,             -- JSON champs/données manquants
  explanation         TEXT,             -- JSON raisons et alertes
  status              TEXT NOT NULL DEFAULT 'scored'
                        CHECK (status IN ('scored','insufficient','stale')),
  observed_at         TEXT,
  created_at          TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_research_scores_product
  ON research_scores(research_product_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_research_scores_score
  ON research_scores(score DESC);
CREATE INDEX IF NOT EXISTS idx_research_scores_status
  ON research_scores(status);

-- ============================================================
-- 9c. SUPPLIER INTELLIGENCE (Sprint 4.3)
-- ============================================================

CREATE TABLE IF NOT EXISTS supplier_price_observations (
  id                     INTEGER PRIMARY KEY,
  supplier_id            INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,
  supplier_product_id    INTEGER NOT NULL
                           REFERENCES supplier_products(id) ON DELETE CASCADE,
  cost                   REAL,
  shipping_cost          REAL,
  mandatory_fees         REAL,
  currency               TEXT,
  stock                  INTEGER,
  available              INTEGER,
  delivery_days_min      INTEGER,
  delivery_days_max      INTEGER,
  delivery_observed_days REAL,
  rating                 REAL,
  reviews_count          INTEGER,
  observed_at            TEXT NOT NULL,
  confidence             REAL,
  is_simulated           INTEGER NOT NULL DEFAULT 0,
  raw_json               TEXT,
  fingerprint            TEXT,
  created_at             TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_supplier_obs_offer
  ON supplier_price_observations(supplier_product_id, observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_supplier_obs_supplier
  ON supplier_price_observations(supplier_id, observed_at DESC);

CREATE TABLE IF NOT EXISTS supplier_offer_imports (
  id          INTEGER PRIMARY KEY,
  supplier_id INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,
  filename    TEXT,
  total       INTEGER NOT NULL DEFAULT 0,
  created     INTEGER NOT NULL DEFAULT 0,
  updated     INTEGER NOT NULL DEFAULT 0,
  errors      INTEGER NOT NULL DEFAULT 0,
  state       TEXT NOT NULL DEFAULT 'running'
                CHECK (state IN ('running','done','partial','failed')),
  message     TEXT,
  mapping     TEXT,
  created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_supplier_imports_date
  ON supplier_offer_imports(created_at DESC);

CREATE TABLE IF NOT EXISTS supplier_matches (
  id                  INTEGER PRIMARY KEY,
  research_product_id INTEGER NOT NULL
                        REFERENCES research_products(id) ON DELETE CASCADE,
  supplier_id         INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,
  supplier_product_id INTEGER NOT NULL
                        REFERENCES supplier_products(id) ON DELETE CASCADE,
  match_confidence    REAL NOT NULL DEFAULT 0,
  decision            TEXT NOT NULL DEFAULT 'suggested'
                        CHECK (decision IN ('auto','suggested','confirmed','rejected')),
  reasons             TEXT,
  matched_fields      TEXT,
  conflicts           TEXT,
  created_at          TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (research_product_id, supplier_product_id)
);
CREATE INDEX IF NOT EXISTS idx_supplier_matches_research
  ON supplier_matches(research_product_id, match_confidence DESC);
CREATE INDEX IF NOT EXISTS idx_supplier_matches_offer
  ON supplier_matches(supplier_product_id);

CREATE TABLE IF NOT EXISTS supplier_fx_rates (
  id            INTEGER PRIMARY KEY,
  currency      TEXT NOT NULL,
  base_currency TEXT NOT NULL DEFAULT 'EUR',
  rate          REAL NOT NULL,
  source        TEXT NOT NULL,
  observed_at   TEXT NOT NULL,
  is_simulated  INTEGER NOT NULL DEFAULT 0,
  notes         TEXT,
  created_at    TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (currency, base_currency, observed_at)
);
CREATE INDEX IF NOT EXISTS idx_supplier_fx_lookup
  ON supplier_fx_rates(currency, base_currency, observed_at DESC);

CREATE TABLE IF NOT EXISTS research_supplier_selections (
  id                  INTEGER PRIMARY KEY,
  research_product_id INTEGER NOT NULL
                        REFERENCES research_products(id) ON DELETE CASCADE,
  supplier_id         INTEGER NOT NULL REFERENCES suppliers(id),
  supplier_product_id INTEGER NOT NULL
                        REFERENCES supplier_products(id),
  currency            TEXT,
  product_cost        REAL,
  shipping_cost       REAL,
  mandatory_fees      REAL,
  landed_cost          REAL,
  normalized_currency TEXT DEFAULT 'EUR',
  landed_cost_eur     REAL,
  fx_rate             REAL,
  fx_source           TEXT,
  fx_observed_at      TEXT,
  match_confidence    REAL,
  variant_map         TEXT,
  notes               TEXT,
  state               TEXT NOT NULL DEFAULT 'selected'
                        CHECK (state IN ('selected','superseded','cancelled')),
  selected_at         TEXT NOT NULL DEFAULT (datetime('now')),
  superseded_at       TEXT
);
CREATE INDEX IF NOT EXISTS idx_supplier_selection_research
  ON research_supplier_selections(research_product_id, id DESC);

CREATE TABLE IF NOT EXISTS supplier_watchlist (
  id                  INTEGER PRIMARY KEY,
  supplier_id         INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,
  supplier_product_id INTEGER NOT NULL
                        REFERENCES supplier_products(id) ON DELETE CASCADE,
  research_product_id INTEGER REFERENCES research_products(id) ON DELETE SET NULL,
  reason              TEXT,
  state               TEXT NOT NULL DEFAULT 'watching'
                        CHECK (state IN ('watching','resolved')),
  created_at          TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (supplier_product_id, research_product_id)
);
CREATE INDEX IF NOT EXISTS idx_supplier_watchlist_state
  ON supplier_watchlist(state, created_at DESC);

CREATE TABLE IF NOT EXISTS supplier_risk_events (
  id                  INTEGER PRIMARY KEY,
  supplier_id         INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,
  supplier_product_id INTEGER REFERENCES supplier_products(id) ON DELETE CASCADE,
  research_product_id INTEGER REFERENCES research_products(id) ON DELETE SET NULL,
  kind                TEXT NOT NULL,
  severity            TEXT NOT NULL DEFAULT 'warning'
                        CHECK (severity IN ('info','warning','critical')),
  message             TEXT NOT NULL,
  dedup_key           TEXT NOT NULL UNIQUE,
  state               TEXT NOT NULL DEFAULT 'open'
                        CHECK (state IN ('open','acknowledged','resolved')),
  detected_at         TEXT NOT NULL DEFAULT (datetime('now')),
  acknowledged_at     TEXT,
  payload             TEXT
);
CREATE INDEX IF NOT EXISTS idx_supplier_risk_open
  ON supplier_risk_events(state, detected_at DESC);
CREATE INDEX IF NOT EXISTS idx_supplier_risk_offer
  ON supplier_risk_events(supplier_product_id, detected_at DESC);

CREATE TABLE IF NOT EXISTS supplier_reliability_scores (
  id                  INTEGER PRIMARY KEY,
  supplier_id         INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,
  supplier_product_id INTEGER REFERENCES supplier_products(id) ON DELETE CASCADE,
  engine_version      TEXT NOT NULL,
  score               REAL,
  coverage            REAL NOT NULL DEFAULT 0,
  confidence          REAL,
  freshness           REAL,
  sub_scores          TEXT NOT NULL,
  missing             TEXT,
  explanation         TEXT,
  observed_at         TEXT,
  created_at          TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_supplier_reliability_lookup
  ON supplier_reliability_scores(supplier_id, supplier_product_id, id DESC);

CREATE TABLE IF NOT EXISTS supplier_quotes (
  id                  INTEGER PRIMARY KEY,
  product_id          INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  supplier_id         INTEGER NOT NULL REFERENCES suppliers(id),
  supplier_product_id INTEGER REFERENCES supplier_products(id),
  cost                REAL NOT NULL,
  shipping_cost       REAL NOT NULL DEFAULT 0,
  delivery_days_min   INTEGER,
  delivery_days_max   INTEGER,
  rating              REAL,
  sold_count          INTEGER,
  variant_map         TEXT,           -- JSON
  match_score         REAL,           -- similarité 0-100
  is_recommended      INTEGER NOT NULL DEFAULT 0,
  checked_at          TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ============================================================
-- 10. IA / MÉDIAS / NOTIFICATIONS / AUDIT
-- ============================================================

CREATE TABLE IF NOT EXISTS ai_assets (
  id          INTEGER PRIMARY KEY,
  product_id  INTEGER REFERENCES products(id) ON DELETE CASCADE,
  kind        TEXT NOT NULL CHECK (kind IN
                ('title','description','ad_text','image','ugc_video','page','logo')),
  provider    TEXT,                   -- 'local','openai','other'
  prompt      TEXT,
  content     TEXT,
  local_path  TEXT,
  tokens_used INTEGER,
  created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS notifications (
  id          INTEGER PRIMARY KEY,
  kind        TEXT NOT NULL,          -- 'price_up','out_of_stock','negative_margin','sync_error'
  severity    TEXT NOT NULL DEFAULT 'info' CHECK (severity IN ('info','warning','critical')),
  title       TEXT NOT NULL,
  body        TEXT,
  entity_type TEXT,
  entity_id   INTEGER,
  is_read     INTEGER NOT NULL DEFAULT 0,
  created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_notif_unread ON notifications(is_read, created_at DESC);

CREATE TABLE IF NOT EXISTS audit_logs (
  id          INTEGER PRIMARY KEY,
  user_id     INTEGER REFERENCES users(id),
  action      TEXT NOT NULL,
  entity_type TEXT,
  entity_id   INTEGER,
  before      TEXT,
  after       TEXT,
  ip          TEXT,
  created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_logs(entity_type, entity_id);

-- ============================================================
-- 10 bis. TRAÇABILITÉ DES IMPORTS ET ERREURS (Sprint 1)
-- ============================================================

CREATE TABLE IF NOT EXISTS import_jobs (
  id            INTEGER PRIMARY KEY,
  supplier_id   INTEGER REFERENCES suppliers(id),
  source_type   TEXT NOT NULL CHECK (source_type IN ('csv','url','bulk','api')),
  filename      TEXT,
  mapping_json  TEXT NOT NULL DEFAULT '{}',
  total_rows    INTEGER NOT NULL DEFAULT 0,
  created_rows  INTEGER NOT NULL DEFAULT 0,
  updated_rows  INTEGER NOT NULL DEFAULT 0,
  skipped_rows  INTEGER NOT NULL DEFAULT 0,
  error_rows    INTEGER NOT NULL DEFAULT 0,
  state         TEXT NOT NULL DEFAULT 'running'
                  CHECK (state IN ('running','done','partial','failed')),
  message       TEXT,
  created_at    TEXT NOT NULL DEFAULT (datetime('now')),
  finished_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_import_jobs_date ON import_jobs(created_at DESC);

CREATE TABLE IF NOT EXISTS import_rows (
  id          INTEGER PRIMARY KEY,
  job_id      INTEGER NOT NULL REFERENCES import_jobs(id) ON DELETE CASCADE,
  row_number  INTEGER,
  external_id TEXT,
  title       TEXT,
  action      TEXT NOT NULL CHECK (action IN
                ('created','updated','skipped_duplicate','error')),
  product_id  INTEGER REFERENCES products(id),
  draft_id    INTEGER REFERENCES drafts(id),
  error       TEXT
);
CREATE INDEX IF NOT EXISTS idx_import_rows_job ON import_rows(job_id);

CREATE TABLE IF NOT EXISTS error_logs (
  id           INTEGER PRIMARY KEY,
  scope        TEXT NOT NULL,        -- 'import','connector','sync','pricing','app'
  severity     TEXT NOT NULL DEFAULT 'error'
                 CHECK (severity IN ('info','warning','error','critical')),
  code         TEXT,
  message      TEXT NOT NULL,
  context_json TEXT,
  created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_error_logs_date ON error_logs(created_at DESC);

-- ============================================================
-- 10 ter. SURVEILLANCE, SYNCHRONISATION, TÂCHES (Sprint 2)
-- ============================================================

CREATE TABLE IF NOT EXISTS supplier_monitor_settings (
  supplier_id        INTEGER PRIMARY KEY REFERENCES suppliers(id) ON DELETE CASCADE,
  enabled            INTEGER NOT NULL DEFAULT 1,
  interval_minutes   INTEGER NOT NULL DEFAULT 240,   -- 3 à 6 h
  price_enabled      INTEGER NOT NULL DEFAULT 1,
  stock_enabled      INTEGER NOT NULL DEFAULT 1,
  price_alert_pct    REAL NOT NULL DEFAULT 10,
  low_stock_threshold INTEGER NOT NULL DEFAULT 5,
  last_run_at        TEXT,
  updated_at         TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS store_sync_settings (
  store_id              INTEGER PRIMARY KEY REFERENCES stores(id) ON DELETE CASCADE,
  enabled               INTEGER NOT NULL DEFAULT 1,
  pull_enabled          INTEGER NOT NULL DEFAULT 1,
  push_prices           INTEGER NOT NULL DEFAULT 1,
  push_stock            INTEGER NOT NULL DEFAULT 1,
  auto_apply            INTEGER NOT NULL DEFAULT 1,
  allow_manual_overwrite INTEGER NOT NULL DEFAULT 0,
  interval_minutes      INTEGER NOT NULL DEFAULT 30,  -- 15 à 60 min
  simulation            INTEGER NOT NULL DEFAULT 1,
  last_run_at           TEXT,
  updated_at            TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Historique d'exécution : la table `tasks` garde l'état courant,
-- `task_runs` garde chaque tentative (avant/après, durée, erreur).
CREATE TABLE IF NOT EXISTS task_runs (
  id          INTEGER PRIMARY KEY,
  task_id     INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
  kind        TEXT NOT NULL,
  target_type TEXT,
  target_id   INTEGER,
  state       TEXT NOT NULL CHECK (state IN ('done','failed','cancelled','simulated')),
  result_status TEXT,
  message     TEXT,
  duration_ms INTEGER,
  created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_task_runs_date ON task_runs(created_at DESC);

CREATE TABLE IF NOT EXISTS task_schedules (
  kind            TEXT PRIMARY KEY,
  interval_minutes INTEGER NOT NULL CHECK (interval_minutes > 0),
  next_run_at     TEXT NOT NULL DEFAULT (datetime('now')),
  enabled         INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0,1)),
  updated_at      TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ============================================================
-- 10 quater. COMMANDES / FULFILLMENT (Sprint 3)
-- ============================================================

-- Curseur d'import par boutique : reprend là où la dernière sync s'est arrêtée.
CREATE TABLE IF NOT EXISTS order_sync_cursors (
  id               INTEGER PRIMARY KEY,
  store_id         INTEGER NOT NULL UNIQUE REFERENCES stores(id) ON DELETE CASCADE,
  cursor           TEXT,
  last_order_at    TEXT,
  interval_minutes INTEGER NOT NULL DEFAULT 15,
  enabled          INTEGER NOT NULL DEFAULT 1,
  last_sync_at     TEXT,
  last_error       TEXT,
  created_at       TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at       TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Correspondance variante locale <-> variante distante (par boutique).
CREATE TABLE IF NOT EXISTS variant_mappings (
  id                  INTEGER PRIMARY KEY,
  store_id            INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
  product_id          INTEGER REFERENCES products(id) ON DELETE SET NULL,
  variant_id          INTEGER REFERENCES product_variants(id) ON DELETE SET NULL,
  external_product_id TEXT,
  external_variant_id TEXT NOT NULL,
  external_sku        TEXT,
  created_at          TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (store_id, external_variant_id)
);
CREATE INDEX IF NOT EXISTS idx_variant_map_variant ON variant_mappings(variant_id);

CREATE TABLE IF NOT EXISTS fulfillment_items (
  id             INTEGER PRIMARY KEY,
  fulfillment_id INTEGER NOT NULL REFERENCES fulfillments(id) ON DELETE CASCADE,
  order_item_id  INTEGER NOT NULL REFERENCES order_items(id) ON DELETE CASCADE,
  quantity       INTEGER NOT NULL DEFAULT 1,
  created_at     TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (fulfillment_id, order_item_id)
);

-- Statuts fournisseur STRICTEMENT séparés des statuts de commande client.
CREATE TABLE IF NOT EXISTS supplier_orders (
  id              INTEGER PRIMARY KEY,
  order_id        INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  supplier_id     INTEGER NOT NULL REFERENCES suppliers(id),
  fulfillment_id  INTEGER REFERENCES fulfillments(id) ON DELETE SET NULL,
  reference       TEXT,
  state           TEXT NOT NULL DEFAULT 'draft'
                    CHECK (state IN ('draft','awaiting_validation','approved',
                                     'submitted','confirmed','shipped','delivered',
                                     'cancelled','failed')),
  idempotency_key TEXT NOT NULL UNIQUE,
  total_cost      REAL NOT NULL DEFAULT 0,
  currency        TEXT NOT NULL DEFAULT 'EUR',
  error           TEXT,
  payload         TEXT,
  prepared_at     TEXT,
  submitted_at    TEXT,
  confirmed_at    TEXT,
  created_at      TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at      TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_supplier_orders_order ON supplier_orders(order_id);
CREATE INDEX IF NOT EXISTS idx_supplier_orders_state ON supplier_orders(state);

CREATE TABLE IF NOT EXISTS supplier_order_events (
  id                INTEGER PRIMARY KEY,
  supplier_order_id INTEGER NOT NULL REFERENCES supplier_orders(id) ON DELETE CASCADE,
  event             TEXT NOT NULL,
  message           TEXT,
  payload           TEXT,
  created_at        TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_supplier_events_so ON supplier_order_events(supplier_order_id);

CREATE TABLE IF NOT EXISTS order_status_history (
  id         INTEGER PRIMARY KEY,
  order_id   INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  field      TEXT NOT NULL,
  old_value  TEXT,
  new_value  TEXT,
  reason     TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_order_history ON order_status_history(order_id, created_at);

-- Registre d'idempotence des opérations distantes (Sprint 3.1.1)
CREATE TABLE IF NOT EXISTS external_operations (
  id              INTEGER PRIMARY KEY,
  store_id        INTEGER REFERENCES stores(id) ON DELETE SET NULL,
  provider        TEXT NOT NULL DEFAULT 'shopify',
  operation       TEXT NOT NULL,
  idempotency_key TEXT NOT NULL UNIQUE,
  fingerprint     TEXT NOT NULL,
  state           TEXT NOT NULL DEFAULT 'pending'
                    CHECK (state IN ('pending','sent','confirmed','failed','uncertain')),
  attempts        INTEGER NOT NULL DEFAULT 0,
  external_id     TEXT,
  response        TEXT,
  last_error      TEXT,
  lease_until     TEXT,
  created_at      TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at      TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_external_ops_state ON external_operations(state);

-- ============================================================
-- 11. VUES UTILITAIRES
-- ============================================================

CREATE VIEW IF NOT EXISTS v_product_margin AS
SELECT p.id,
       p.title,
       p.cost_snapshot                                     AS cost,
       (SELECT MIN(v.price) FROM product_variants v
         WHERE v.product_id = p.id AND v.price IS NOT NULL) AS sale_price,
       CASE WHEN p.cost_snapshot > 0
            THEN (SELECT MIN(v.price) FROM product_variants v WHERE v.product_id = p.id) / p.cost_snapshot
            ELSE NULL END                                  AS ratio,
       p.score
FROM products p;

CREATE VIEW IF NOT EXISTS v_daily_revenue AS
SELECT date(created_at) AS day,
       COUNT(*)          AS orders,
       SUM(total_sale)   AS revenue,
       SUM(COALESCE(profit_actual, profit_estimated, 0)) AS profit
FROM orders
WHERE status NOT IN ('cancelled','refunded')
GROUP BY day;

-- ============================================================
-- 10. TRENDING INTELLIGENCE (Sprint 4.4)
-- ============================================================

-- Versions des seuils de classification, explicites et configurables.
CREATE TABLE IF NOT EXISTS trend_versions (
  id          INTEGER PRIMARY KEY,
  version     TEXT NOT NULL UNIQUE,
  thresholds  TEXT NOT NULL,                       -- JSON
  description TEXT,
  is_active   INTEGER NOT NULL DEFAULT 1,
  created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Sujet de tendance, distinct de la fiche de recherche tant qu'il n'est pas converti.
CREATE TABLE IF NOT EXISTS trend_products (
  id                  INTEGER PRIMARY KEY,
  title               TEXT NOT NULL,
  title_key           TEXT NOT NULL,
  external_id         TEXT,
  category            TEXT,
  niche               TEXT,
  country             TEXT,
  supplier_id         INTEGER REFERENCES suppliers(id) ON DELETE SET NULL,
  source_id           INTEGER REFERENCES data_sources(id),
  research_product_id INTEGER REFERENCES research_products(id) ON DELETE SET NULL,
  pending_classification TEXT,
  pending_confirmation_count INTEGER NOT NULL DEFAULT 0,
  status              TEXT NOT NULL DEFAULT 'new'
                        CHECK (status IN ('new','converted','ignored')),
  notes               TEXT,
  created_at          TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (title_key)
);
CREATE INDEX IF NOT EXISTS idx_trend_products_research
  ON trend_products(research_product_id);
CREATE INDEX IF NOT EXISTS idx_trend_products_category
  ON trend_products(category, niche);

-- Observations de tendance : metrique, unite, periode, source, confiance.
CREATE TABLE IF NOT EXISTS trend_observations (
  id               INTEGER PRIMARY KEY,
  trend_product_id INTEGER NOT NULL
                     REFERENCES trend_products(id) ON DELETE CASCADE,
  metric_type      TEXT NOT NULL,
  value            REAL NOT NULL,
  unit             TEXT,
  currency         TEXT,
  source_id        INTEGER REFERENCES data_sources(id),
  observed_at      TEXT NOT NULL,
  period_start     TEXT,
  period_end       TEXT,
  confidence       REAL,
  is_simulated     INTEGER NOT NULL DEFAULT 0,
  raw_json         TEXT,
  fingerprint      TEXT,
  created_at       TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_trend_obs_series
  ON trend_observations(trend_product_id, metric_type, observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_trend_obs_date
  ON trend_observations(observed_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_trend_obs_fingerprint
  ON trend_observations(trend_product_id, fingerprint)
  WHERE fingerprint IS NOT NULL;

-- Historique des imports de tendances.
CREATE TABLE IF NOT EXISTS trend_imports (
  id          INTEGER PRIMARY KEY,
  kind        TEXT NOT NULL DEFAULT 'csv'
                CHECK (kind IN ('csv','manual','supplier','api')),
  filename    TEXT,
  total       INTEGER NOT NULL DEFAULT 0,
  created     INTEGER NOT NULL DEFAULT 0,
  updated     INTEGER NOT NULL DEFAULT 0,
  errors      INTEGER NOT NULL DEFAULT 0,
  state       TEXT NOT NULL DEFAULT 'running'
                CHECK (state IN ('running','done','partial','failed')),
  message     TEXT,
  mapping     TEXT,
  created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_trend_imports_date
  ON trend_imports(created_at DESC);

-- Snapshots calcules : un par produit et par empreinte d'observations.
CREATE TABLE IF NOT EXISTS trend_snapshots (
  id                  INTEGER PRIMARY KEY,
  trend_product_id    INTEGER NOT NULL
                        REFERENCES trend_products(id) ON DELETE CASCADE,
  research_product_id INTEGER REFERENCES research_products(id) ON DELETE SET NULL,
  engine_version      TEXT NOT NULL,
  rules_version       TEXT NOT NULL,
  computed_at         TEXT NOT NULL DEFAULT (datetime('now')),
  classification      TEXT NOT NULL,
  status              TEXT NOT NULL DEFAULT 'ok'
                        CHECK (status IN ('ok','provisional','insufficient','stale')),
  confidence          REAL,
  freshness           REAL,
  coverage            REAL NOT NULL DEFAULT 0,
  observations_count  INTEGER NOT NULL DEFAULT 0,
  primary_metric      TEXT,
  competition         TEXT,
  growth_24h          REAL,
  growth_7d           REAL,
  growth_30d          REAL,
  growth_90d          REAL,
  acceleration        REAL,
  volatility          REAL,
  emerging_score      REAL,
  opportunity_score   REAL,
  metrics_json        TEXT NOT NULL,
  evidence_json       TEXT,
  warnings_json       TEXT,
  fingerprint         TEXT NOT NULL,
  created_at          TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_trend_snapshot_fingerprint
  ON trend_snapshots(trend_product_id, fingerprint);
CREATE INDEX IF NOT EXISTS idx_trend_snapshot_latest
  ON trend_snapshots(trend_product_id, id DESC);

-- Historique des transitions de cycle de vie.
CREATE TABLE IF NOT EXISTS trend_transitions (
  id               INTEGER PRIMARY KEY,
  trend_product_id INTEGER NOT NULL
                     REFERENCES trend_products(id) ON DELETE CASCADE,
  snapshot_id      INTEGER REFERENCES trend_snapshots(id) ON DELETE SET NULL,
  from_state       TEXT,
  to_state         TEXT NOT NULL,
  reason           TEXT,
  detected_at      TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (trend_product_id, snapshot_id)
);

-- Watchlists multiples.
CREATE TABLE IF NOT EXISTS trend_watchlists (
  id          INTEGER PRIMARY KEY,
  name        TEXT NOT NULL UNIQUE,
  notes       TEXT,
  created_at  TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS trend_watchlist_items (
  id               INTEGER PRIMARY KEY,
  watchlist_id     INTEGER NOT NULL
                     REFERENCES trend_watchlists(id) ON DELETE CASCADE,
  trend_product_id INTEGER NOT NULL
                     REFERENCES trend_products(id) ON DELETE CASCADE,
  notes            TEXT,
  thresholds       TEXT,                          -- JSON surcharges
  state            TEXT NOT NULL DEFAULT 'watching'
                     CHECK (state IN ('watching','resolved')),
  created_at       TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at       TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (watchlist_id, trend_product_id)
);
CREATE INDEX IF NOT EXISTS idx_trend_watchlist_items
  ON trend_watchlist_items(state, created_at DESC);

-- Alertes de tendance dedupliquees.
CREATE TABLE IF NOT EXISTS trend_alerts (
  id                INTEGER PRIMARY KEY,
  trend_product_id  INTEGER NOT NULL
                      REFERENCES trend_products(id) ON DELETE CASCADE,
  watchlist_item_id INTEGER REFERENCES trend_watchlist_items(id)
                      ON DELETE SET NULL,
  kind              TEXT NOT NULL,
  severity          TEXT NOT NULL DEFAULT 'warning'
                      CHECK (severity IN ('info','warning','critical')),
  message           TEXT NOT NULL,
  dedup_key         TEXT NOT NULL UNIQUE,
  state             TEXT NOT NULL DEFAULT 'open'
                      CHECK (state IN ('open','acknowledged','resolved')),
  detected_at       TEXT NOT NULL DEFAULT (datetime('now')),
  acknowledged_at   TEXT,
  payload           TEXT
);
CREATE INDEX IF NOT EXISTS idx_trend_alerts_open
  ON trend_alerts(state, detected_at DESC);
CREATE INDEX IF NOT EXISTS idx_trend_alerts_product
  ON trend_alerts(trend_product_id, detected_at DESC);

