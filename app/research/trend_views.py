"""Pages HTML du Trending Intelligence Engine (Sprint 4.4)."""
from __future__ import annotations

from ..views import badge, e, layout


def _state_badge(state: str) -> str:
    return badge({
        "emerging": "ok",
        "growing": "ok",
        "peak": "warn",
        "declining": "bad",
        "dormant": "neutral",
        "insufficient": "neutral",
    }.get(state or "", "neutral"))


def _pct(value, suffix="%") -> str:
    if value is None:
        return '<span class="badge neutral">Non vérifié</span>'
    return f'<span class="mono">{float(value):+.1f}{suffix}</span>'


def trending_dashboard(data: dict, msg="", err="") -> str:
    stats = data["stats"]
    kpis = "".join(
        f'<div class="kpi"><div class="v">{e(v)}</div><div class="l">{e(label)}</div></div>'
        for label, v in (
            ("Tendances suivies", stats["total"]),
            ("Émergentes", stats["emerging"]),
            ("En croissance", stats["growing"]),
            ("Au pic", stats["peak"]),
            ("En déclin", stats["declining"]),
        )
    )
    rows = "".join(
        f"""<tr><td><a href="/research/trending/{p['id']}"><strong>{e(p['title'][:90])}</strong></a>
          <div class="sub">{e(p.get('category') or 'sans catégorie')} · {e(p.get('niche') or 'sans niche')}</div></td>
          <td>{_state_badge(p.get('classification'))}<div class="sub">{e(p.get('classification') or 'insufficient')}</div></td>
          <td>{_pct(p.get('growth_7d'))}</td><td>{_pct(p.get('growth_30d'))}</td>
          <td>{_pct((p.get('confidence') or 0) * 100, '%') if p.get('confidence') is not None else '<span class="badge neutral">Non vérifié</span>'}</td>
          <td>{e(p.get('primary_label') or '—')}</td></tr>"""
        for p in data["items"]
    ) or '<tr><td colspan="6" class="empty">Aucune observation réelle enregistrée.</td></tr>'

    source_rows = "".join(
        f"""<tr><td class="mono">{e(s['key'])}</td><td>{e(s['name'])}</td>
        <td>{badge('simulated' if int(s.get('is_simulated') or 0) else s.get('status', 'available'))}</td>
        <td class="mono">{int(s.get('observations') or 0)}</td>
        <td class="sub">{e(s.get('last_observed_at') or 'jamais')}</td></tr>"""
        for s in data["sources"]
    )
    latest_rows = "".join(
        f"""<tr><td><a href="/research/trending/{o['trend_product_id']}">{e(o['title'])}</a></td>
        <td>{e(o['metric_type'])}</td><td class="mono">{e(o['value'])} {e(o.get('unit') or '')}</td>
        <td>{e(o.get('source_name') or '—')}{' <span class="badge warn">simulé</span>' if int(o.get('is_simulated') or 0) else ''}</td>
        <td class="sub">{e(o['observed_at'])}</td></tr>"""
        for o in data["latest"]
    ) or '<tr><td colspan="5" class="empty">Aucune observation.</td></tr>'
    body = f"""
    <div class="sub">Analyses locales issues d'observations réelles ou explicitement simulées.</div>
    <div class="kpis">{kpis}</div>
    <div class="row">
      <a href="/research/trending/import"><button>Importer des tendances</button></a>
      <a href="/research/trending/watchlist"><button class="ghost">Watchlists</button></a>
      <a href="/research/trending/categories"><button class="ghost">Catégories</button></a>
      <form class="inline" method="post" action="/research/trending/analyse"><button class="ghost">Analyser maintenant</button></form>
    </div>
    <h2>Produits suivis</h2>
    <div class="card"><table><thead><tr><th>Produit</th><th>Cycle</th><th>7 j</th><th>30 j</th><th>Confiance</th><th>Métrique</th></tr></thead>
    <tbody>{rows}</tbody></table></div>
    <h2>Dernières observations</h2>
    <div class="card"><table><thead><tr><th>Produit</th><th>Métrique</th><th>Valeur</th><th>Source</th><th>Date</th></tr></thead>
    <tbody>{latest_rows}</tbody></table></div>
    <h2>Sources connectées</h2>
    <div class="card"><table><thead><tr><th>Clé</th><th>Nom</th><th>Nature</th><th>Observations</th><th>Dernière</th></tr></thead>
    <tbody>{source_rows}</tbody></table></div>
    """
    return layout("/research/trending", "Trending Intelligence", body, msg, err)


def trending_detail(data: dict, msg="", err="") -> str:
    product = data["product"]
    snapshot = data["snapshot"] or {}
    confidence = ("{:.0f}%".format(float(snapshot["confidence"]) * 100)
                  if snapshot.get("confidence") is not None else "—")
    coverage = ("{:.0f}%".format(float(snapshot["coverage"]) * 100)
                if snapshot.get("coverage") is not None else "—")
    obs_rows = "".join(
        f"""<tr><td>{e(o['metric_type'])}</td><td class="mono">{e(o['value'])} {e(o.get('unit') or '')}</td>
        <td>{e(o.get('source_name') or '—')}{' <span class="badge warn">simulé</span>' if int(o.get('is_simulated') or 0) else ''}</td>
        <td class="sub">{e(o['observed_at'])}</td><td class="sub">{e(o.get('period_start') or '—')} → {e(o.get('period_end') or '—')}</td></tr>"""
        for o in data["observations"]
    ) or '<tr><td colspan="5" class="empty">Aucune observation.</td></tr>'
    warnings = "".join(f'<li>{e(w)}</li>' for w in (snapshot.get("warnings") or []))
    transitions = "".join(
        f'<tr><td>{e(t.get("from_state") or "initial")}</td><td>{_state_badge(t["to_state"])}</td><td class="sub">{e(t["reason"])}</td><td class="sub">{e(t["detected_at"])}</td></tr>'
        for t in data["transitions"]
    ) or '<tr><td colspan="4" class="empty">Aucune transition.</td></tr>'
    score_link = (f'<a href="/research/{data["research"]["id"]}"><button>Ouvrir la fiche</button></a>'
                  if data["research"] else
                  '<form class="inline" method="post" action="/research/trending/{id}/convert"><button>Ajouter à la recherche</button></form>'.replace("{id}", str(product["id"])))
    body = f"""
    <div class="row">
      {score_link}
      <form class="inline" method="post" action="/research/trending/{product['id']}/analyse"><button class="ghost">Recalculer</button></form>
      {('<form class="inline" method="post" action="/research/trending/'+str(product['id'])+'/score"><button class="ghost">Analyser avec le score</button></form>' if data['research'] else '')}
      <a href="/research/trending"><button type="button" class="ghost">← Retour</button></a>
    </div>
    <div class="kpis">
      <div class="kpi"><div class="v">{e(snapshot.get('classification') or 'insufficient')}</div><div class="l">Cycle de vie</div></div>
      <div class="kpi"><div class="v">{confidence}</div><div class="l">Confiance</div></div>
      <div class="kpi"><div class="v">{coverage}</div><div class="l">Couverture</div></div>
      <div class="kpi"><div class="v">{snapshot.get('emerging_score') or '—'}</div><div class="l">Score émergence</div></div>
    </div>
    <div class="card"><h2 style="margin-top:0">Provenance et avertissements</h2>
      {'<ul>'+warnings+'</ul>' if warnings else '<div class="sub">Aucun avertissement.</div>'}
      <div class="sub">Source : {e(product.get('source_id') or '—')} · statut : {e(product.get('status') or 'new')}</div>
    </div>
    <h2>Observations</h2>
    <div class="card"><table><thead><tr><th>Métrique</th><th>Valeur</th><th>Source</th><th>Observation</th><th>Période</th></tr></thead><tbody>{obs_rows}</tbody></table></div>
    <h2>Historique des cycles</h2>
    <div class="card"><table><thead><tr><th>Avant</th><th>Après</th><th>Raison</th><th>Date</th></tr></thead><tbody>{transitions}</tbody></table></div>
    """
    return layout("/research/trending", f"Tendance — {product['title']}", body, msg, err)


def categories_page(rows: list, msg="", err="") -> str:
    body_rows = "".join(
        f"<tr><td>{e(r['category'])}</td><td>{r['products']}</td><td>{r['emerging']}</td>"
        f"<td>{r['growing']}</td><td>{_pct(r.get('avg_growth_30d'))}</td></tr>"
        for r in rows
    ) or '<tr><td colspan="5" class="empty">Aucune catégorie observée.</td></tr>'
    body = f"""<div class="row"><a href="/research/trending"><button class="ghost">← Tendances</button></a></div>
    <div class="card"><table><thead><tr><th>Catégorie</th><th>Produits</th><th>Émergents</th><th>Progression</th><th>Croissance 30 j moyenne</th></tr></thead>
    <tbody>{body_rows}</tbody></table></div>"""
    return layout("/research/trending/categories", "Catégories tendance", body, msg, err)


def watchlist_page(data: dict, msg="", err="") -> str:
    items = "".join(
        f"""<tr><td><a href="/research/trending/{i['trend_product_id']}">{e(i['title'])}</a></td>
        <td>{e(i['watchlist_name'])}</td><td>{_state_badge(i.get('classification'))}</td>
        <td class="sub">{e(i.get('notes') or '—')}</td>
        <td><form class="inline" method="post" action="/research/trending/watchlist/remove"><input type="hidden" name="item_id" value="{i['id']}"><button class="danger">Retirer</button></form></td></tr>"""
        for i in data["items"]
    ) or '<tr><td colspan="5" class="empty">Aucun produit suivi.</td></tr>'
    alerts = "".join(
        f"""<tr><td>{badge(a['severity'])}</td><td>{e(a['title'])}</td><td>{e(a['message'])}</td>
        <td><form class="inline" method="post" action="/research/trending/alerts/{a['id']}/ack"><button class="ghost">Acquitter</button></form></td></tr>"""
        for a in data["alerts"]
    ) or '<tr><td colspan="4" class="empty">Aucune alerte ouverte.</td></tr>'
    product_options = "".join(
        f'<option value="{p["id"]}">{e(p["title"][:80])}</option>' for p in data["products"]
    )
    list_options = "".join(f'<option value="{w["id"]}">{e(w["name"])}</option>' for w in data["lists"])
    body = f"""
    <div class="row"><a href="/research/trending"><button class="ghost">← Tendances</button></a></div>
    <div class="card"><h2 style="margin-top:0">Ajouter à une liste</h2>
      <form method="post" action="/research/trending/watchlist/add">
        <div class="grid g3"><div><label>Liste</label><select name="watchlist_id">{list_options}</select></div>
        <div><label>Produit tendance</label><select name="trend_product_id">{product_options}</select></div>
        <div><label>Commentaire</label><input name="notes"></div></div>
        <div style="margin-top:10px"><button>Suivre</button></div>
      </form>
      <form method="post" action="/research/trending/watchlist/create" style="margin-top:12px">
        <div class="grid g2"><div><label>Nouvelle liste</label><input name="name" required></div><div><label>Note</label><input name="notes"></div></div>
        <div style="margin-top:10px"><button class="ghost">Créer la liste</button></div>
      </form>
    </div>
    <h2>Produits suivis</h2><div class="card"><table><thead><tr><th>Produit</th><th>Liste</th><th>Cycle</th><th>Note</th><th></th></tr></thead><tbody>{items}</tbody></table></div>
    <h2>Alertes ouvertes</h2><div class="card"><table><thead><tr><th>Niveau</th><th>Produit</th><th>Message</th><th></th></tr></thead><tbody>{alerts}</tbody></table></div>
    """
    return layout("/research/trending/watchlist", "Watchlists tendances", body, msg, err)


def import_page(imports: list, sources: list, msg="", err="") -> str:
    source_options = "".join(f'<option value="{e(s["key"])}">{e(s["name"])}{" (simulé)" if int(s.get("is_simulated") or 0) else ""}</option>'
                             for s in sources if s["key"] in ("manual", "csv", "supplier", "trending"))
    import_rows = "".join(
        f'<tr><td>#{i["id"]}</td><td>{e(i["kind"])}</td><td>{i["created"]} / {i["updated"]} / {i["errors"]}</td><td>{badge(i["state"])}</td><td class="sub">{e(i["created_at"])}</td></tr>'
        for i in imports
    ) or '<tr><td colspan="5" class="empty">Aucun import.</td></tr>'
    body = f"""
    <div class="row"><a href="/research/trending"><button class="ghost">← Tendances</button></a></div>
    <div class="card"><h2 style="margin-top:0">Saisie manuelle</h2>
      <form method="post" action="/research/trending/import/manual">
        <div class="grid g4">
          <div><label>Titre *</label><input name="title" required></div><div><label>Métrique *</label><input name="metric_type" required placeholder="search_volume, sold_count…"></div>
          <div><label>Valeur *</label><input name="value" required></div><div><label>Source</label><select name="source_key">{source_options}</select></div>
          <div><label>Unité</label><input name="unit"></div><div><label>Devise</label><input name="currency" placeholder="EUR"></div>
          <div><label>Date UTC</label><input name="observed_at" placeholder="2026-12-09 12:00:00"></div><div><label>Confiance 0-1</label><input name="confidence"></div>
          <div><label>Catégorie</label><input name="category"></div><div><label>Niche</label><input name="niche"></div>
          <div><label>Pays</label><input name="country"></div><div><label>Identifiant source</label><input name="external_id"></div>
        </div><div style="margin-top:10px"><button>Ajouter l'observation</button></div>
      </form>
    </div>
    <div class="card"><h2 style="margin-top:0">Import CSV</h2>
      <form method="post" action="/research/trending/import/csv" enctype="multipart/form-data">
        <div class="grid g2"><div><label>Source</label><select name="source_key">{source_options}</select></div><div><label>Fichier CSV</label><input type="file" name="file" accept=".csv,text/csv" required></div></div>
        <div style="margin-top:10px"><button>Importer</button></div>
      </form>
    </div>
    <h2>Historique</h2><div class="card"><table><thead><tr><th>#</th><th>Type</th><th>Créés / MAJ / erreurs</th><th>État</th><th>Date</th></tr></thead><tbody>{import_rows}</tbody></table></div>
    """
    return layout("/research/trending/import", "Import tendances", body, msg, err)
