"""Pages HTML du Product Finder (Sprint 4.1). Design identique à DropMaster."""
from __future__ import annotations

from .views import badge, e, layout, money

UNVERIFIED = '<span class="badge neutral">Non vérifié</span>'

DISPLAY_FIELDS = (
    ("title", "Titre"),
    ("url", "URL source"),
    ("external_id", "Identifiant source"),
    ("cost", "Coût d'achat"),
    ("suggested_price", "Prix suggéré"),
    ("currency", "Devise"),
    ("category", "Catégorie"),
    ("niche", "Niche"),
    ("image_url", "Image"),
    ("stock", "Stock"),
    ("sold", "Ventes déclarées"),
    ("rating", "Note"),
    ("reviews", "Nombre d'avis"),
    ("description", "Description"),
)


def _value(row: dict | None) -> str:
    if not row:
        return UNVERIFIED
    if row.get("value_num") is not None:
        value = row["value_num"]
        try:
            number = float(value)
            text = (f"{number:.2f}".rstrip("0").rstrip(".")
                    if abs(number) < 1000 else f"{number:,.0f}".replace(",", " "))
        except (TypeError, ValueError):
            text = str(value)
        currency = row.get("currency")
        return f'<span class="mono">{e(text)}{" " + e(currency) if currency else ""}</span>'
    if row.get("value_text"):
        return e(str(row["value_text"])[:300])
    return UNVERIFIED


def _confidence(value) -> str:
    if value is None:
        return '<span class="badge neutral">confiance inconnue</span>'
    pct = max(0.0, min(1.0, float(value))) * 100
    cls = "ok" if pct >= 75 else ("warn" if pct >= 50 else "neutral")
    return f'<span class="badge {cls}">{pct:.0f} %</span>'


def _source_cell(row: dict) -> str:
    name = row.get("source_name") or row.get("source_key") or "—"
    simulated = int(row.get("is_simulated") or 0)
    suffix = ' <span class="badge warn">simulé</span>' if simulated else ""
    return f"{e(name)}{suffix}"


def _stats_cards(stats: dict) -> str:
    return f"""<div class="kpis">
      <div class="kpi"><div class="v">{stats['total']}</div><div class="l">Produits de recherche</div></div>
      <div class="kpi"><div class="v">{stats['imported']}</div><div class="l">Transformés en brouillon</div></div>
      <div class="kpi"><div class="v">{stats['missing_cost']}</div><div class="l">Sans coût vérifié</div></div>
      <div class="kpi"><div class="v">{stats['observations']}</div><div class="l">Observations tracées</div></div>
    </div>"""


def _product_rows(products: list) -> str:
    rows = ""
    for p in products:
        cost = money(p["cost"]) if p.get("cost") is not None else UNVERIFIED
        price = (money(p["suggested_price"])
                 if p.get("suggested_price") is not None else UNVERIFIED)
        source = e(p.get("source_name") or p.get("source_key") or "—")
        if int(p.get("source_simulated") or 0):
            source += ' <span class="badge warn">simulé</span>'
        draft = (f'<a href="/products">produit #{p["draft_product_id"]}</a>'
                 if p.get("draft_product_id") else "—")
        rows += f"""<tr>
          <td><a href="/research/{p['id']}"><strong>{e(p['title'][:90])}</strong></a>
              <div class="sub mono">#{p['id']} · {e(p.get('category') or 'sans catégorie')}
              · {p.get('observations_count', 0)} observation(s)</div></td>
          <td>{source}</td>
          <td class="mono">{cost}</td>
          <td class="mono">{price}</td>
          <td>{badge(p['status'])}</td>
          <td>{draft}</td></tr>"""
    if not rows:
        rows = ('<tr><td colspan="6" class="empty">Aucun produit de recherche. '
                'Ajoute une saisie manuelle, un CSV ou une URL.</td></tr>')
    return rows


def _products_table(products: list) -> str:
    return f"""<div class="card"><table>
      <thead><tr><th>Produit</th><th>Source</th><th>Coût</th><th>Prix</th>
      <th>Statut</th><th>Brouillon</th></tr></thead>
      <tbody>{_product_rows(products)}</tbody></table></div>"""


def _source_options(sources: list, selected: str = "") -> str:
    options = ['<option value="">Toutes les sources</option>']
    for s in sources:
        mark = " (simulé)" if int(s.get("is_simulated") or 0) else ""
        sel = " selected" if s.get("key") == selected else ""
        options.append(
            f'<option value="{e(s["key"])}"{sel}>{e(s["name"])}{mark}</option>')
    return "".join(options)


def research_overview(products: list, stats: dict, sources: list,
                      imports: list, msg="", err="") -> str:
    source_rows = "".join(
        f"""<tr><td class="mono">{e(s['key'])}</td><td>{e(s['name'])}</td>
        <td>{e(s['kind'])}</td><td>{_confidence(s.get('reliability'))}</td>
        <td>{badge('simulated' if int(s.get('is_simulated') or 0) else 'available')}</td>
        <td>{badge(s.get('status') or 'available')}</td>
        <td class="sub">{e(s.get('notes') or '')}</td></tr>"""
        for s in sources
    ) or '<tr><td colspan="7" class="empty">Aucune source.</td></tr>'

    import_rows = "".join(
        f"""<tr><td class="mono">#{i['id']}</td><td>{e(i['kind'])}</td>
        <td>{e(i.get('source_name') or '—')}</td>
        <td class="mono">{i['created']} / {i['updated']} / {i['skipped']} / {i['errors']}</td>
        <td>{badge(i['state'])}</td><td class="sub">{e(i.get('created_at') or '')}</td>
        <td><a href="/research/import/{i['id']}">détail</a></td></tr>"""
        for i in imports
    ) or '<tr><td colspan="7" class="empty">Aucun import.</td></tr>'

    body = f"""
    <div class="sub">Chaque valeur affichée possède une source, une date et une
    confiance. Une valeur absente reste « Non vérifié » : elle n'est jamais inventée.</div>
    {_stats_cards(stats)}
    <div class="row">
      <a href="/research/finder"><button>Product Finder</button></a>
      <a href="/research/import"><button class="ghost">Importer un produit</button></a>
      <a href="/research/scoring"><button class="ghost">Scoring produit</button></a>
      <a href="/research/template.csv"><button class="ghost">Modèle CSV</button></a>
    </div>
    <h2>Derniers produits</h2>
    {_products_table(products[:25])}
    <h2>Registre des sources</h2>
    <div class="card"><table><thead><tr><th>Clé</th><th>Nom</th><th>Type</th>
      <th>Fiabilité</th><th>Nature</th><th>État</th><th>Note</th></tr></thead>
      <tbody>{source_rows}</tbody></table></div>
    <h2>Historique des imports</h2>
    <div class="card"><table><thead><tr><th>#</th><th>Type</th><th>Source</th>
      <th>Créés / MAJ / doublons / erreurs</th><th>État</th><th>Date</th><th></th>
      </tr></thead><tbody>{import_rows}</tbody></table></div>
    <div class="card"><div class="sub">Les sources « tendance » et « publicitaire »
      sont marquées non connectées. Aucun signal externe n'est simulé ici.</div></div>
    """
    return layout("/research", "Recherche produits", body, msg, err)


def research_finder_page(products: list, sources: list, filters: dict,
                         stats: dict, msg="", err="") -> str:
    status_options = "".join(
        f'<option value="{value}"{" selected" if filters.get("status") == value else ""}>'
        f'{label}</option>'
        for value, label in (
            ("", "Tous les statuts"), ("new", "Nouveau"),
            ("shortlisted", "Présélectionné"), ("imported", "Brouillon créé"),
            ("rejected", "Rejeté"),
        )
    )
    missing_checked = " checked" if filters.get("missing") else ""
    body = f"""
    {_stats_cards(stats)}
    <div class="card"><form method="get" action="/research/finder">
      <div class="grid g4">
        <div><label>Recherche</label>
          <input name="q" value="{e(filters.get('q', ''))}"
                 placeholder="titre, URL, catégorie"></div>
        <div><label>Statut</label><select name="status">{status_options}</select></div>
        <div><label>Source</label>
          <select name="source">{_source_options(sources, filters.get('source', ''))}</select></div>
        <div><label>Données manquantes</label>
          <label style="text-transform:none;color:var(--txt)">
          <input type="checkbox" name="missing" value="1"{missing_checked}
                 style="width:auto"> coût ou prix non vérifié</label></div>
      </div>
      <div class="row" style="margin-top:12px">
        <button>Filtrer</button>
        <a href="/research/finder"><button type="button" class="ghost">Réinitialiser</button></a>
        <a href="/research/import"><button type="button" class="ghost">Importer</button></a>
      </div>
    </form></div>
    {_products_table(products)}
    """
    return layout("/research", "Product Finder", body, msg, err)


def research_import_page(sources: list, imports: list, msg="", err="") -> str:
    source_options = "".join(
        f'<option value="{e(s["key"])}">{e(s["name"])}'
        f'{" (simulé)" if int(s.get("is_simulated") or 0) else ""}</option>'
        for s in sources if s.get("kind") in ("manual", "csv")
    )
    import_rows = "".join(
        f"""<tr><td class="mono">#{i['id']}</td><td>{e(i['kind'])}</td>
        <td>{e(i.get('source_name') or '—')}</td>
        <td class="mono">{i['total']}</td>
        <td class="mono">{i['created']} / {i['updated']} / {i['skipped']} / {i['errors']}</td>
        <td>{badge(i['state'])}</td><td class="sub">{e(i.get('created_at') or '')}</td>
        <td><a href="/research/import/{i['id']}">détail</a></td></tr>"""
        for i in imports
    ) or '<tr><td colspan="8" class="empty">Aucun import pour le moment.</td></tr>'

    body = f"""
    <div class="sub">Trois entrées, une seule provenance : chaque champ importé
      devient une observation datée, avec source, confiance et indicateur simulé.</div>

    <div class="card"><h2 style="margin-top:0">Saisie manuelle</h2>
      <form method="post" action="/research/manual">
        <div class="grid g3">
          <div><label>Titre *</label><input name="title" required></div>
          <div><label>URL source</label><input name="url" placeholder="https://…"></div>
          <div><label>Identifiant source</label><input name="external_id"></div>
          <div><label>Coût d'achat</label><input name="cost" inputmode="decimal"></div>
          <div><label>Prix suggéré</label><input name="price" inputmode="decimal"></div>
          <div><label>Devise</label><input name="currency" placeholder="EUR"></div>
          <div><label>Catégorie</label><input name="category"></div>
          <div><label>Niche</label><input name="niche"></div>
          <div><label>Image (URL)</label><input name="image_url"></div>
          <div><label>Stock</label><input name="stock" inputmode="numeric"></div>
          <div><label>Ventes déclarées</label><input name="sold" inputmode="numeric"></div>
          <div><label>Note</label><input name="rating" inputmode="decimal"></div>
        </div>
        <div style="margin-top:10px"><label>Description</label>
          <textarea name="description" rows="2"></textarea></div>
        <div class="row" style="margin-top:12px"><button>Ajouter à la recherche</button></div>
      </form></div>

    <div class="card"><h2 style="margin-top:0">Import CSV</h2>
      <form method="post" action="/research/import/csv" enctype="multipart/form-data">
        <div class="grid g2">
          <div><label>Source</label><select name="source_key">{source_options}</select></div>
          <div><label>Fichier CSV</label><input type="file" name="file" accept=".csv,text/csv" required></div>
        </div>
        <div style="margin-top:10px"><label>Mapping manuel (JSON, optionnel)</label>
          <input name="mapping" class="mono" placeholder='{{"title":"nom","cost":"prix"}}'></div>
        <div class="row" style="margin-top:12px">
          <button>Importer le CSV</button>
          <a href="/research/template.csv"><button type="button" class="ghost">Modèle CSV</button></a>
        </div>
      </form></div>

    <div class="card"><h2 style="margin-top:0">Import par URL</h2>
      <form method="post" action="/research/import/url">
        <label>URL publique (http/https uniquement)</label>
        <input name="url" placeholder="https://boutique.example/produit" required>
        <div class="sub" style="margin-top:6px">Adresses privées, localhost,
          metadata cloud et protocoles non HTTP sont refusés. Chaque redirection
          est revalidée. Aucun contournement de protection de site.</div>
        <div class="row" style="margin-top:12px"><button>Lire et importer</button></div>
      </form></div>

    <h2>Historique des imports</h2>
    <div class="card"><table><thead><tr><th>#</th><th>Type</th><th>Source</th>
      <th>Lignes</th><th>Créés / MAJ / doublons / erreurs</th><th>État</th>
      <th>Date</th><th></th></tr></thead><tbody>{import_rows}</tbody></table></div>
    """
    return layout("/research", "Importer un produit", body, msg, err)


def research_detail_page(research: dict, latest: dict, obs: list,
                         draft: dict | None, msg="", err="",
                         scoring_html: str = "") -> str:
    provenance_rows = ""
    for logical, label in DISPLAY_FIELDS:
        row = latest.get(logical)
        provenance_rows += f"""<tr><td>{e(label)}</td>
          <td>{_value(row)}</td>
          <td>{_source_cell(row) if row else '—'}</td>
          <td class="sub mono">{e((row or {}).get('observed_at') or '—')}</td>
          <td>{_confidence((row or {}).get('confidence'))}</td></tr>"""

    history_rows = "".join(
        f"""<tr><td class="mono">{e(o['observed_at'])}</td>
        <td>{e(o['field'])}</td>
        <td>{e(o.get('value_text') if o.get('value_text') is not None else o.get('value_num'))}</td>
        <td>{_source_cell(o)}</td><td>{_confidence(o.get('confidence'))}</td>
        <td>{'oui' if int(o.get('is_simulated') or 0) else 'non'}</td></tr>"""
        for o in obs
    ) or '<tr><td colspan="6" class="empty">Aucune observation.</td></tr>'

    cost = research.get("cost")
    price = research.get("suggested_price")
    margin_html = UNVERIFIED
    if cost is not None and price is not None:
        try:
            p = float(price)
            c = float(cost)
            profit = p - c
            margin = (profit / p * 100) if p else 0
            cls = "ok" if margin >= 25 else ("warn" if margin > 0 else "bad")
            margin_html = (f'<span class="badge {cls}">{profit:.2f} € · '
                           f'{margin:.1f} %</span>')
        except (TypeError, ValueError):
            margin_html = UNVERIFIED

    draft_html = ""
    if draft and draft.get("already"):
        draft_html = ('<div class="msg ok">Un brouillon existe déjà pour ce produit '
                      f'(produit #{draft["product_id"]}).</div>')
    elif draft:
        cls = "bad" if draft.get("blocked") else "ok"
        draft_html = (f'<div class="msg {cls}">Brouillon #{draft["draft_id"]} créé '
                      f'pour le produit #{draft["product_id"]}'
                      f'{" — prix bloqué : " + e(draft.get("block_reason", "")) if draft.get("blocked") else ""}. '
                      'Aucune publication automatique.</div>')
    if research.get("draft_product_id"):
        draft_form = ('<a href="/products"><button class="ghost">Voir le brouillon '
                      f'#{research["draft_product_id"]}</button></a>')
    else:
        draft_form = ('<form class="inline" method="post" '
                      f'action="/research/{research["id"]}/draft">'
                      '<button>Transformer en brouillon</button></form>')

    body = f"""
    <div class="row" style="margin-bottom:12px">
      <a href="/research/finder"><button class="ghost">← Retour au Finder</button></a>
      <a href="/research/{research['id']}/suppliers"><button class="ghost">Fournisseurs &amp; coût livré</button></a>
      {badge(research.get('status') or 'new')}
      <span class="sub">Source : {e(research.get('source_name') or '—')}</span>
      <span class="sub">Dernière observation : {e(research.get('last_observed_at') or '—')}</span>
    </div>
    {scoring_html}
    {draft_html}
    <div class="card"><h2 style="margin-top:0">{e(research['title'])}</h2>
      <div class="grid g4">
        <div><div class="l sub">Coût vérifié</div><div>{money(cost) if cost is not None else UNVERIFIED}</div></div>
        <div><div class="l sub">Prix suggéré</div><div>{money(price) if price is not None else UNVERIFIED}</div></div>
        <div><div class="l sub">Marge indicative</div><div>{margin_html}</div></div>
        <div><div class="l sub">Confiance</div><div>{_confidence(research.get('confidence'))}</div></div>
      </div>
      <div class="sub" style="margin-top:10px">La marge indicative n'est qu'un
        calcul local à partir des valeurs vérifiées ; elle ne vaut pas prix final.
        Le prix commercial est calculé par le moteur tarifaire à la création du brouillon.</div>
    </div>
    <div class="card"><h3 style="margin-top:0">Valeurs et provenance</h3>
      <table><thead><tr><th>Champ</th><th>Valeur</th><th>Source</th>
      <th>Observé le</th><th>Confiance</th></tr></thead>
      <tbody>{provenance_rows}</tbody></table></div>
    <div class="card"><h3 style="margin-top:0">Historique des observations</h3>
      <table><thead><tr><th>Date</th><th>Champ</th><th>Valeur</th><th>Source</th>
      <th>Confiance</th><th>Simulé</th></tr></thead>
      <tbody>{history_rows}</tbody></table></div>
    <div class="card"><div class="row">{draft_form}
      <span class="sub">Aucune donnée manquante n'est inventée. Un coût absent
      empêche la création du brouillon.</span></div></div>
    """
    return layout("/research", "Produit de recherche", body, msg, err)


def research_import_detail_page(meta: dict, rows: list) -> str:
    row_html = "".join(
        f"""<tr><td class="mono">{e(r.get('row_number') or '—')}</td>
        <td>{e(r.get('title') or '—')}</td><td>{badge(r['action'])}</td>
        <td>{e(r.get('error') or '')}</td>
        <td>{f'<a href="/research/{r["research_product_id"]}">#{r["research_product_id"]}</a>' if r.get('research_product_id') else '—'}</td></tr>"""
        for r in rows
    ) or '<tr><td colspan="5" class="empty">Aucune ligne.</td></tr>'
    body = f"""
    <div class="row" style="margin-bottom:12px">
      <a href="/research/import"><button class="ghost">← Retour aux imports</button></a>
      {badge(meta.get('state') or 'running')}
      <span class="sub">Import #{meta['id']} · {e(meta['kind'])} · {e(meta.get('filename') or meta.get('url') or '')}</span>
    </div>
    <div class="kpis">
      <div class="kpi"><div class="v">{meta['total']}</div><div class="l">Lignes</div></div>
      <div class="kpi"><div class="v">{meta['created']}</div><div class="l">Créés</div></div>
      <div class="kpi"><div class="v">{meta['skipped']}</div><div class="l">Doublons</div></div>
      <div class="kpi"><div class="v">{meta['errors']}</div><div class="l">Erreurs</div></div>
    </div>
    <div class="card"><table><thead><tr><th>Ligne</th><th>Titre</th><th>Action</th>
      <th>Erreur</th><th>Produit</th></tr></thead><tbody>{row_html}</tbody></table></div>
    """
    return layout("/research", "Détail de l'import", body)
