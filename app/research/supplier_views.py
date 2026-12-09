"""Pages HTML du Supplier Intelligence Engine (Sprint 4.3)."""
from __future__ import annotations

import json

from ..views import badge, e, layout, money
from . import supplier_rules as rules

UNVERIFIED = '<span class="badge neutral">Non vérifié</span>'

STATE_CLASSES = {
    "real": "ok",
    "connected": "ok",
    "simulated": "warn",
    "assisted": "warn",
    "not_connected": "neutral",
}
DECISION_LABELS = {
    "auto": "Auto validée",
    "suggested": "À valider",
    "confirmed": "Validée",
    "rejected": "Rejetée",
}


def _amount(value, currency: str | None = "EUR") -> str:
    if value is None:
        return UNVERIFIED
    if not currency or currency.upper() == "EUR":
        return f'<span class="mono">{money(value)}</span>'
    return f'<span class="mono">{value:,.2f} {e(currency)}</span>'.replace(",", " ")


def _pct(value) -> str:
    if value is None:
        return UNVERIFIED
    return f'<span class="mono">{float(value) * 100:.0f} %</span>'


def _state_badge(state: str) -> str:
    return f'<span class="badge {STATE_CLASSES.get(state, "neutral")}">{e(state)}</span>'


def _decision_badge(decision: str) -> str:
    cls = {"auto": "ok", "confirmed": "ok", "suggested": "warn",
           "rejected": "bad"}.get(decision, "neutral")
    return (f'<span class="badge {cls}">'
            f'{e(DECISION_LABELS.get(decision, decision))}</span>')


def _cost_cell(row: dict) -> str:
    if row.get("landed_cost_eur") is not None:
        return f'<span class="mono" style="font-weight:800">{money(row["landed_cost_eur"])}</span>'
    if row.get("known_total") is not None:
        return _amount(row.get("known_total"), row.get("currency")) + \
            ' <span class="badge warn">partiel</span>'
    return UNVERIFIED


def _flags(row: dict) -> str:
    flags = list(row.get("cost_flags") or [])
    if not row.get("fx_known"):
        flags.append("conversion non vérifiée")
    if row.get("stale"):
        flags.append("données périmées")
    if row.get("stock_available") is False:
        flags.append("rupture de stock")
    if row.get("match_decision") == "suggested":
        flags.append("correspondance à valider")
    return "".join(f'<span class="badge warn">{e(flag)}</span> ' for flag in flags) \
        or '<span class="sub">—</span>'


def _supplier_options(suppliers: list, selected=None) -> str:
    options = []
    for item in suppliers:
        sel = " selected" if selected and int(selected) == int(item["id"]) else ""
        options.append(
            f'<option value="{item["id"]}"{sel}>{e(item["name"])} '
            f'({e(item.get("connector_type") or "?")})</option>')
    return "".join(options) or '<option value="">Aucun fournisseur</option>'


def _kpis(stats: dict) -> str:
    return f"""<div class="kpis">
      <div class="kpi"><div class="v">{stats['suppliers']}</div><div class="l">Fournisseurs</div></div>
      <div class="kpi"><div class="v">{stats['offers']}</div><div class="l">Offres catalogue</div></div>
      <div class="kpi"><div class="v">{stats['observations']}</div><div class="l">Observations prix</div></div>
      <div class="kpi"><div class="v">{stats['pending_matches']}</div><div class="l">Correspondances à valider</div></div>
      <div class="kpi"><div class="v">{stats['risk_open']}</div><div class="l">Alertes risque</div></div>
    </div>"""


def _adapter_rows(adapters: list) -> str:
    return "".join(
        f"""<tr><td><strong>{e(item['name'])}</strong><div class="sub mono">{e(item['key'])}</div></td>
        <td>{_state_badge(item['state'])}</td>
        <td class="sub">{e(item['detail'])}</td></tr>"""
        for item in adapters) or '<tr><td colspan="3" class="empty">Aucun adaptateur.</td></tr>'


def _offer_rows(offers: list, *, show_match=False) -> str:
    rows = ""
    for row in offers:
        delivery = "—"
        if row.get("delivery_days_min") is not None or row.get("delivery_days_max") is not None:
            delivery = f'{row.get("delivery_days_min") or "?"}–{row.get("delivery_days_max") or "?"} j'
        rating = "—"
        if row.get("rating") is not None:
            rating = f'{float(row["rating"]):.1f}/5'
            if row.get("reviews_count") is not None:
                rating += f' · {row["reviews_count"]} avis'
        stock = row.get("stock")
        stock_html = (UNVERIFIED if stock is None
                      else ('<span class="badge bad">rupture</span>'
                            if int(stock) <= 0 else f'<span class="mono">{stock}</span>'))
        link = f'/research/suppliers/offers/{row["id"]}'
        match_cell = ""
        if show_match:
            match_cell = (f'<td>{_decision_badge(row.get("match_decision", ""))}'
                          f'<div class="sub mono">{float(row.get("match_confidence") or 0) * 100:.0f} %</div></td>')
        rows += f"""<tr>
          <td><a href="{link}"><strong>{e((row.get('title') or '')[:90])}</strong></a>
            <div class="sub mono">{e(row.get('external_id') or '')} · {e(row.get('supplier_name') or '')}</div></td>
          <td>{_amount(row.get('cost'), row.get('currency'))}</td>
          <td>{_amount(row.get('known_shipping') if row.get('shipping_known') else None, row.get('currency'))}</td>
          <td>{_cost_cell(row)}</td>
          <td class="mono">{e(delivery)}</td>
          <td>{stock_html}</td>
          <td>{e(rating)}</td>
          {match_cell}
          <td>{_flags(row)}</td>
          <td class="sub mono">{e(row.get('last_checked_at') or '—')}</td>
        </tr>"""
    if not rows:
        header = 10 if show_match else 9
        rows = f'<tr><td colspan="{header}" class="empty">Aucune offre fournisseur.</td></tr>'
    return rows


def suppliers_home(suppliers: list, data: dict, stats: dict, filters: dict,
                   imports: list, risks: list, msg="", err="") -> str:
    rows = _offer_rows(data["offers"])
    import_rows = "".join(
        f"""<tr><td class="mono">#{i['id']}</td><td>{e(i.get('supplier_name') or '')}</td>
        <td>{e(i.get('filename') or '')}</td><td class="mono">{i['created']} / {i['updated']} / {i['errors']}</td>
        <td>{badge(i['state'])}</td><td class="sub">{e(i.get('created_at') or '')}</td></tr>"""
        for i in imports) or '<tr><td colspan="6" class="empty">Aucun import fournisseur.</td></tr>'
    risk_rows = "".join(
        f"""<tr><td>{badge(r['severity'])}</td><td>{e(r.get('supplier_name') or '')}</td>
        <td>{e((r.get('offer_title') or '')[:70])}</td><td>{e(r['message'])}</td>
        <td class="sub mono">{e(r['detected_at'])}</td></tr>"""
        for r in risks) or '<tr><td colspan="5" class="empty">Aucune alerte ouverte.</td></tr>'

    body = f"""
    <div class="sub">Recherche dans le catalogue fournisseur local, les imports CSV et les
      saisies manuelles. Les adaptateurs non connectés restent explicitement marqués.
      Aucun prix, frais ou taux de change n'est inventé.</div>
    {_kpis(stats)}
    <div class="row">
      <a href="/research/suppliers/compare"><button>Comparer des offres</button></a>
      <a href="/research/suppliers/watchlist"><button class="ghost">Watchlist & risques</button></a>
      <a href="/research"><button class="ghost">← Recherche produits</button></a>
    </div>
    <div class="card"><h3 style="margin-top:0">Découvrir des offres</h3>
      <form method="get" action="/research/suppliers">
        <div class="grid g4">
          <div><label>Titre / mots-clés</label><input name="q" value="{e(filters.get('q', ''))}"></div>
          <div><label>URL</label><input name="url" value="{e(filters.get('url', ''))}"></div>
          <div><label>SKU</label><input name="sku" value="{e(filters.get('sku', ''))}"></div>
          <div><label>GTIN / EAN / UPC</label><input name="gtin" value="{e(filters.get('gtin', ''))}"></div>
          <div><label>Identifiant fournisseur</label><input name="external_id" value="{e(filters.get('external_id', ''))}"></div>
          <div><label>Marque</label><input name="brand" value="{e(filters.get('brand', ''))}"></div>
          <div><label>Catégorie</label><input name="category" value="{e(filters.get('category', ''))}"></div>
          <div><label>Caractéristique</label><input name="features" value="{e(filters.get('features', ''))}"></div>
        </div>
        <div class="row" style="margin-top:10px"><button>Rechercher</button>
          <a href="/research/suppliers"><button type="button" class="ghost">Réinitialiser</button></a>
          <span class="sub">{data['count']} offre(s) affichée(s).</span></div>
      </form>
    </div>
    <div class="card"><h3 style="margin-top:0">Offres trouvées</h3>
      <table><thead><tr><th>Offre</th><th>Prix produit</th><th>Livraison</th>
      <th>Coût livré / EUR</th><th>Délai</th><th>Stock</th><th>Note</th>
      <th>Vérification</th><th>Observé</th></tr></thead>
      <tbody>{rows}</tbody></table>
    </div>
    <div class="grid g2">
      <div class="card"><h3 style="margin-top:0">Ajouter une offre manuelle</h3>
        <form method="post" action="/research/suppliers/offers">
          <div><label>Fournisseur</label><select name="supplier_id" required>{_supplier_options(suppliers)}</select></div>
          <div><label>Identifiant fournisseur</label><input name="external_id" required></div>
          <div><label>Titre</label><input name="title" required></div>
          <div class="grid g2">
            <div><label>Prix produit</label><input name="cost" inputmode="decimal" required></div>
            <div><label>Devise</label><input name="currency" value="EUR"></div>
            <div><label>Frais de livraison</label><input name="shipping_cost" inputmode="decimal"></div>
            <div><label>Frais obligatoires</label><input name="mandatory_fees" inputmode="decimal"></div>
            <div><label>SKU</label><input name="sku"></div>
            <div><label>GTIN / EAN</label><input name="gtin"></div>
            <div><label>Marque</label><input name="brand"></div>
            <div><label>Catégorie</label><input name="category"></div>
            <div><label>Stock</label><input name="stock" inputmode="numeric"></div>
            <div><label>Note / 5</label><input name="rating" inputmode="decimal"></div>
            <div><label>Avis</label><input name="reviews" inputmode="numeric"></div>
            <div><label>Délai min / max (jours)</label>
              <div class="row"><input name="delivery_min" inputmode="numeric" style="min-width:0">
              <input name="delivery_max" inputmode="numeric" style="min-width:0"></div></div>
          </div>
          <div><label>Variantes (JSON ou liste)</label><input name="variants" placeholder='["Noir","Blanc"]'></div>
          <div><label>Caractéristiques</label><input name="features"></div>
          <div class="row" style="margin-top:10px"><button>Enregistrer l'offre</button>
            <span class="sub">Le port vide reste « non vérifié » et l'offre ne peut pas être la moins chère.</span></div>
        </form>
      </div>
      <div class="card"><h3 style="margin-top:0">Importer un CSV fournisseur</h3>
        <form method="post" action="/research/suppliers/import" enctype="multipart/form-data">
          <div><label>Fournisseur</label><select name="supplier_id" required>{_supplier_options(suppliers)}</select></div>
          <div><label>Fichier CSV</label><input type="file" name="file" accept=".csv" required></div>
          <div><label>Mapping JSON (optionnel)</label><input name="mapping" class="mono"></div>
          <div class="sub">Colonnes minimales : external_id, title, cost. Le port et les frais
            obligatoires ne sont pris en compte que si les colonnes existent.</div>
          <div class="row" style="margin-top:10px"><button>Importer</button></div>
        </form>
        <h4>Historique des imports</h4>
        <table><thead><tr><th>#</th><th>Fournisseur</th><th>Fichier</th>
        <th>Créés / MAJ / erreurs</th><th>État</th><th>Date</th></tr></thead>
        <tbody>{import_rows}</tbody></table>
      </div>
    </div>
    <div class="card"><h3 style="margin-top:0">Adaptateurs fournisseurs</h3>
      <table><thead><tr><th>Adaptateur</th><th>État</th><th>Détail</th></tr></thead>
      <tbody>{_adapter_rows(data['adapters'])}</tbody></table></div>
    <div class="card"><h3 style="margin-top:0">Alertes risque ouvertes</h3>
      <table><thead><tr><th>Gravité</th><th>Fournisseur</th><th>Offre</th><th>Message</th><th>Date</th></tr></thead>
      <tbody>{risk_rows}</tbody></table></div>
    """
    return layout("/research", "Supplier Finder", body, msg, err)


def supplier_detail_page(data: dict, msg="", err="") -> str:
    supplier = data["supplier"]
    reliability = data.get("reliability")
    rel = ""
    if reliability:
        subs = json.loads(reliability.get("sub_scores") or "{}")
        missing = json.loads(reliability.get("missing") or "[]")
        sub_rows = "".join(
            f"<tr><td>{e(rules.RELIABILITY_LABELS[name])}</td>"
            f"<td class=\"mono\">{('—' if subs.get(name) is None else f'{subs[name]:.1f}/100')}</td>"
            f"<td class=\"mono\">{rules.RELIABILITY_WEIGHTS[name] * 100:.0f} %</td></tr>"
            for name in rules.CRITERIA_ORDER)
        explanation = json.loads(reliability.get("explanation") or "{}")
        reasons = explanation.get("reasons") if isinstance(explanation, dict) else []
        rel = f"""<div class="card"><h3 style="margin-top:0">Supplier Reliability Score</h3>
          <div class="kpis">
            <div class="kpi"><div class="v">{'—' if reliability['score'] is None else f"{reliability['score']:.1f}"}</div><div class="l">Fiabilité /100</div></div>
            <div class="kpi"><div class="v">{_pct(reliability['coverage'])}</div><div class="l">Couverture</div></div>
            <div class="kpi"><div class="v">{_pct(reliability['confidence'])}</div><div class="l">Confiance</div></div>
            <div class="kpi"><div class="v">{_pct(reliability['freshness'])}</div><div class="l">Fraîcheur</div></div>
          </div>
          <div class="sub">{e(rules.label_for(reliability['score']))} · moteur {e(reliability['engine_version'])}</div>
          <table><thead><tr><th>Critère</th><th>Sous-score</th><th>Poids</th></tr></thead>
          <tbody>{sub_rows}</tbody></table>
          <ul class="sub">{''.join(f'<li>{e(r)}</li>' for r in (reasons or []))}</ul>
        </div>"""
    else:
        rel = """<div class="card"><h3 style="margin-top:0">Supplier Reliability Score</h3>
          <p class="sub">Aucun score calculé. Les données manquantes resteront non vérifiées.</p></div>"""
    risk_rows = "".join(
        f"<tr><td>{badge(r['severity'])}</td><td>{e(r['kind'])}</td>"
        f"<td>{e(r['message'])}</td><td class=\"sub mono\">{e(r['detected_at'])}</td></tr>"
        for r in data.get("risk_events") or []) or \
        '<tr><td colspan="4" class="empty">Aucune alerte.</td></tr>'
    offer_rows = _offer_rows(data["offers"])
    body = f"""
    <div class="row" style="margin-bottom:12px">
      <a href="/research/suppliers"><button class="ghost">← Supplier Finder</button></a>
      {badge(supplier.get('status') or 'available')}
      <span class="sub">Connecteur : {e(supplier.get('connector_type'))}</span>
      <span class="sub">Pays : {e(supplier.get('country') or 'non vérifié')}</span>
      <span class="sub">Dernier contrôle : {e(supplier.get('last_checked_at') or '—')}</span>
    </div>
    <div class="card"><h2 style="margin-top:0">{e(supplier['name'])}</h2>
      <div class="sub">Le score de fiabilité est distinct du score produit.
        Il évalue les observations, la disponibilité et la performance documentée.</div>
      <div class="row" style="margin-top:10px">
        <form class="inline" method="post" action="/research/suppliers/{supplier['id']}/reliability">
          <button>Calculer la fiabilité</button></form>
        <form class="inline" method="post" action="/research/suppliers/{supplier['id']}/risk-scan">
          <button class="ghost">Analyser les risques</button></form>
      </div>
    </div>
    {rel}
    <div class="card"><h3 style="margin-top:0">Offres ({len(data['offers'])})</h3>
      <table><thead><tr><th>Offre</th><th>Prix</th><th>Livraison</th><th>Coût livré / EUR</th>
      <th>Délai</th><th>Stock</th><th>Note</th><th>Vérification</th><th>Observé</th></tr></thead>
      <tbody>{offer_rows}</tbody></table>
    </div>
    <div class="card"><h3 style="margin-top:0">Alertes de risque</h3>
      <table><thead><tr><th>Gravité</th><th>Type</th><th>Message</th><th>Date</th></tr></thead>
      <tbody>{risk_rows}</tbody></table></div>
    <div class="card"><h3 style="margin-top:0">Imports CSV</h3>
      <table><thead><tr><th>#</th><th>Fichier</th><th>Créés / MAJ / erreurs</th>
      <th>État</th><th>Date</th></tr></thead><tbody>
      {''.join(f"<tr><td>#{i['id']}</td><td>{e(i.get('filename') or '')}</td><td class='mono'>{i['created']} / {i['updated']} / {i['errors']}</td><td>{badge(i['state'])}</td><td class='sub mono'>{e(i['created_at'])}</td></tr>" for i in data.get('imports') or []) or '<tr><td colspan="5" class="empty">Aucun import.</td></tr>'}
      </tbody></table></div>
    """
    return layout("/research", "Fournisseur", body, msg, err)


def offer_detail_page(data: dict, msg="", err="") -> str:
    offer = data["offer"]
    obs = data["observations"]
    obs_rows = "".join(
        f"""<tr><td class="mono">{e(o['observed_at'])}</td>
        <td>{_amount(o.get('cost'), o.get('currency'))}</td>
        <td>{_amount(o.get('shipping_cost'), o.get('currency'))}</td>
        <td>{_amount(o.get('mandatory_fees'), o.get('currency'))}</td>
        <td class="mono">{e(o.get('stock') if o.get('stock') is not None else '—')}</td>
        <td class="mono">{e(o.get('delivery_days_max') if o.get('delivery_days_max') is not None else '—')}</td>
        <td>{_pct(o.get('confidence'))}</td>
        <td>{badge('simulated') if int(o.get('is_simulated') or 0) else 'non'}</td></tr>"""
        for o in obs) or '<tr><td colspan="8" class="empty">Aucune observation.</td></tr>'
    risk_rows = "".join(
        f"<tr><td>{badge(r['severity'])}</td><td>{e(r['kind'])}</td>"
        f"<td>{e(r['message'])}</td><td class='sub mono'>{e(r['detected_at'])}</td></tr>"
        for r in data.get("risk_events") or []) or \
        '<tr><td colspan="4" class="empty">Aucune alerte.</td></tr>'
    body = f"""
    <div class="row" style="margin-bottom:12px">
      <a href="/research/suppliers/{offer['supplier_id']}"><button class="ghost">← Fournisseur</button></a>
      <a href="/research/suppliers"><button class="ghost">Supplier Finder</button></a>
      <span class="sub">Offre #{offer['id']} · {e(offer.get('supplier_name'))}</span>
    </div>
    <div class="card"><h2 style="margin-top:0">{e(offer['title'])}</h2>
      <div class="sub mono">{e(offer.get('external_id'))} · SKU {e(offer.get('sku') or '—')}
        · GTIN {e(offer.get('gtin') or '—')}</div>
      <div class="kpis" style="margin-top:12px">
        <div class="kpi"><div class="v">{_amount(offer.get('cost'), offer.get('currency'))}</div><div class="l">Prix produit</div></div>
        <div class="kpi"><div class="v">{_amount(offer.get('known_shipping') if offer.get('shipping_known') else None, offer.get('currency'))}</div><div class="l">Livraison</div></div>
        <div class="kpi"><div class="v">{_amount(offer.get('known_fees') if offer.get('fees_known') else None, offer.get('currency'))}</div><div class="l">Frais obligatoires</div></div>
        <div class="kpi"><div class="v">{_cost_cell(offer)}</div><div class="l">Coût livré / EUR</div></div>
      </div>
      <div style="margin-top:10px">{_flags(offer)}</div>
      <div class="grid g4" style="margin-top:12px">
        <div><div class="sub">Devise</div><div>{e(offer.get('currency') or '—')}</div></div>
        <div><div class="sub">Taux source</div><div class="sub">{e(offer.get('fx_source') or 'non vérifié')}</div></div>
        <div><div class="sub">Stock</div><div>{e(offer.get('stock') if offer.get('stock') is not None else 'non vérifié')}</div></div>
        <div><div class="sub">Délai</div><div>{e(offer.get('delivery_days_min') or '?')}–{e(offer.get('delivery_days_max') or '?')} j</div></div>
      </div>
      <div class="row" style="margin-top:12px">
        <form class="inline" method="post" action="/research/suppliers/offers/{offer['id']}/observe">
          <button>Enregistrer une observation</button></form>
        <form class="inline" method="post" action="/research/suppliers/offers/{offer['id']}/risk-scan">
          <button class="ghost">Analyser les risques</button></form>
        <form class="inline" method="post" action="/research/suppliers/offers/{offer['id']}/watch">
          <button class="ghost">Surveiller</button></form>
      </div>
    </div>
    <div class="card"><h3 style="margin-top:0">Historique des prix et disponibilité</h3>
      <table><thead><tr><th>Date</th><th>Prix produit</th><th>Livraison</th>
      <th>Frais</th><th>Stock</th><th>Délai max</th><th>Confiance</th><th>Simulé</th>
      </tr></thead><tbody>{obs_rows}</tbody></table></div>
    <div class="card"><h3 style="margin-top:0">Alertes</h3>
      <table><thead><tr><th>Gravité</th><th>Type</th><th>Message</th><th>Date</th></tr></thead>
      <tbody>{risk_rows}</tbody></table></div>
    """
    return layout("/research", "Offre fournisseur", body, msg, err)


def research_suppliers_page(comparison: dict, report: dict | None,
                            msg="", err="") -> str:
    research = comparison["research"]
    counts = comparison["counts"]
    best = comparison.get("best")
    selected = comparison.get("selected")
    best_html = ""
    if best:
        best_html = f"""<div class="card" style="border-color:var(--ok)">
          <div class="row" style="justify-content:space-between">
            <div><h3 style="margin:0">Meilleure offre complète</h3>
              <div class="sub">{e(best.get('supplier_name'))} · {e(best.get('title')[:90])}</div></div>
            <div class="mono" style="font-size:24px;font-weight:800">{money(best['landed_cost_eur'])}</div>
          </div>
          <div class="sub" style="margin-top:8px">Coût livré complet, converti en EUR avec un
            taux sourcé et daté. {_flags(best)}</div>
        </div>"""
    else:
        best_html = """<div class="card"><h3 style="margin-top:0">Comparaison incomplète</h3>
          <p class="sub">Aucune offre ne permet de calculer un coût livré complet avec une
          devise vérifiée. Une offre dont le port, les frais ou le taux sont inconnus
          ne peut pas être déclarée la moins chère.</p></div>"""

    rows = _offer_rows(comparison["rows"], show_match=True)
    match_actions = ""
    for row in comparison["rows"]:
        match_actions += f"""<tr><td class="mono">#{row['match_id']}</td>
          <td>{e((row.get('title') or '')[:60])}<div class="sub">{e(row.get('supplier_name'))}</div></td>
          <td>{_decision_badge(row.get('match_decision'))}
            <div class="sub mono">{float(row.get('match_confidence') or 0) * 100:.0f} %</div></td>
          <td class="sub">{e('; '.join((row.get('match_conflicts') or [])[:3]) or '—')}</td>
          <td>{_cost_cell(row)}</td>
          <td>
            <form class="inline" method="post" action="/research/{research['id']}/suppliers/matches/{row['match_id']}/confirm"><button class="ghost">Valider</button></form>
            <form class="inline" method="post" action="/research/{research['id']}/suppliers/matches/{row['match_id']}/reject"><button class="ghost">Rejeter</button></form>
            <form class="inline" method="post" action="/research/{research['id']}/suppliers/select"><input type="hidden" name="supplier_product_id" value="{row['id']}"><button>Sélectionner</button></form>
          </td></tr>"""
    if not match_actions:
        match_actions = ('<tr><td colspan="6" class="empty">Aucune correspondance. '
                         'Lance une recherche fournisseur.</td></tr>')

    selected_html = ""
    if selected:
        selected_html = f"""<div class="card"><h3 style="margin-top:0">Fournisseur sélectionné</h3>
          <div class="row" style="justify-content:space-between">
            <div><strong>{e(selected.get('supplier_name'))}</strong>
              <div class="sub">{e(selected.get('offer_title'))} · offre #{selected['supplier_product_id']}</div></div>
            <div class="mono">{money(selected.get('landed_cost_eur')) if selected.get('landed_cost_eur') is not None else 'coût non complet'}</div>
          </div>
          <div class="sub" style="margin-top:8px">Sélection enregistrée le {e(selected.get('selected_at'))}.
            Aucune commande, aucun paiement, aucun remplacement de fournisseur sur un produit vendu.</div>
          <div class="row" style="margin-top:10px">
            <form class="inline" method="post" action="/research/{research['id']}/draft">
              <button>Créer un brouillon</button></form>
            <a href="/products"><button type="button" class="ghost">Voir les produits</button></a>
          </div>
        </div>"""
    alternatives = comparison.get("alternatives") or []
    alt_rows = "".join(
        f"""<tr><td>{e((a.get('title') or '')[:70])}</td><td>{e(a.get('supplier_name'))}</td>
        <td class="mono">{money(a['landed_cost_eur'])}</td>
        <td class="mono">{e(a.get('delivery_days_max') or '—')} j</td>
        <td>{_decision_badge(a.get('match_decision'))}</td></tr>"""
        for a in alternatives[:8]) or \
        '<tr><td colspan="5" class="empty">Aucune alternative complète.</td></tr>'

    body = f"""
    <div class="row" style="margin-bottom:12px">
      <a href="/research/{research['id']}"><button class="ghost">← Produit de recherche</button></a>
      <a href="/research/suppliers"><button class="ghost">Supplier Finder</button></a>
      <a href="/research/suppliers/compare?research_id={research['id']}"><button class="ghost">Comparaison détaillée</button></a>
    </div>
    <div class="card"><h2 style="margin-top:0">{e(research['title'])}</h2>
      <div class="sub">Correspondance, comparaison et sélection fournisseur. Les variantes
        incompatibles ne sont jamais fusionnées automatiquement. Une correspondance
        incertaine doit être validée à la main.</div>
      <div class="kpis" style="margin-top:12px">
        <div class="kpi"><div class="v">{counts['total']}</div><div class="l">Offres comparées</div></div>
        <div class="kpi"><div class="v">{counts['complete']}</div><div class="l">Coûts complets</div></div>
        <div class="kpi"><div class="v">{counts['pending']}</div><div class="l">À valider</div></div>
        <div class="kpi"><div class="v">{counts['incomplete']}</div><div class="l">Comparaison incomplète</div></div>
      </div>
      <div class="row" style="margin-top:12px">
        <form class="inline" method="post" action="/research/{research['id']}/suppliers/match">
          <button>Rechercher les fournisseurs</button></form>
        <form class="inline" method="post" action="/research/{research['id']}/suppliers/alternatives">
          <button class="ghost">Trouver des alternatives</button></form>
      </div>
      {f'<div class="sub" style="margin-top:8px">Dernier calcul : {report["auto"]} auto, {report["suggested"]} à valider, {report["rejected"]} rejeté(s).</div>' if report else ''}
    </div>
    {best_html}
    {selected_html}
    <div class="card"><h3 style="margin-top:0">Correspondances fournisseur</h3>
      <table><thead><tr><th>#</th><th>Offre</th><th>Correspondance</th><th>Conflits</th>
      <th>Coût livré</th><th>Action</th></tr></thead><tbody>{match_actions}</tbody></table>
    </div>
    <div class="card"><h3 style="margin-top:0">Comparaison des offres</h3>
      <table><thead><tr><th>Offre</th><th>Prix produit</th><th>Livraison</th>
      <th>Coût livré / EUR</th><th>Délai</th><th>Stock</th><th>Note</th><th>Correspondance</th>
      <th>Vérification</th><th>Observé</th></tr></thead><tbody>{rows}</tbody></table>
    </div>
    <div class="card"><h3 style="margin-top:0">Alternatives compatibles</h3>
      <table><thead><tr><th>Offre</th><th>Fournisseur</th><th>Coût livré EUR</th>
      <th>Délai max</th><th>Correspondance</th></tr></thead><tbody>{alt_rows}</tbody></table>
    </div>
    <div class="card"><div class="sub">Sélectionner un fournisseur enregistre un devis et
      alimente la recherche. Aucune commande réelle, aucun paiement, aucun remplacement
      silencieux d'un fournisseur sur un produit déjà commercialisé.</div></div>
    """
    return layout("/research", "Fournisseurs du produit", body, msg, err)


def compare_page(comparison: dict | None, msg="", err="") -> str:
    if comparison is None:
        body = """<div class="card"><h3 style="margin-top:0">Comparer des offres</h3>
        <p class="sub">Choisis un produit de recherche depuis le Supplier Finder ou sa fiche.</p>
        <a href="/research/suppliers"><button class="ghost">← Supplier Finder</button></a></div>"""
        return layout("/research", "Comparer les fournisseurs", body, msg, err)
    rows = comparison["rows"]
    html_rows = ""
    for row in rows:
        best = comparison.get("best") and row["id"] == comparison["best"]["id"]
        html_rows += f"""<tr{' style="background:rgba(0,200,120,.08)"' if best else ''}>
          <td><a href="/research/suppliers/offers/{row['id']}"><strong>{e((row.get('title') or '')[:70])}</strong></a>
            <div class="sub">{e(row.get('supplier_name'))} · {e(row.get('external_id'))}</div></td>
          <td>{_amount(row.get('cost'), row.get('currency'))}</td>
          <td>{_amount(row.get('known_shipping') if row.get('shipping_known') else None, row.get('currency'))}</td>
          <td>{_amount(row.get('known_fees') if row.get('fees_known') else None, row.get('currency'))}</td>
          <td class="mono">{_amount(row.get('known_total'), row.get('currency'))}</td>
          <td class="mono">{e(row.get('currency') or '—')}</td>
          <td class="mono">{money(row['landed_cost_eur']) if row.get('landed_cost_eur') is not None else '—'}</td>
          <td class="mono">{e(row.get('delivery_days_min') or '?')}–{e(row.get('delivery_days_max') or '?')} j</td>
          <td>{e(row.get('stock') if row.get('stock') is not None else '—')}</td>
          <td>{e(f"{float(row['rating']):.1f}/5" if row.get('rating') is not None else '—')}</td>
          <td>{e(f"{float(row['reliability_score']):.1f}" if row.get('reliability_score') is not None else '—')}</td>
          <td>{_pct(row.get('match_confidence'))}</td>
          <td>{_flags(row)}</td></tr>"""
    if not html_rows:
        html_rows = '<tr><td colspan="13" class="empty">Aucune offre comparable.</td></tr>'
    counts = comparison["counts"]
    body = f"""
    <div class="row" style="margin-bottom:12px">
      <a href="/research/{comparison['research']['id']}/suppliers"><button class="ghost">← Fiche produit</button></a>
      <a href="/research/suppliers"><button class="ghost">Supplier Finder</button></a>
    </div>
    <div class="card"><h2 style="margin-top:0">{e(comparison['research']['title'])}</h2>
      <div class="sub">Comparaison normalisée en EUR. Les frais inconnus restent exclus :
        une offre incomplète ne peut jamais être déclarée la moins chère.</div>
      <div class="kpis" style="margin-top:12px">
        <div class="kpi"><div class="v">{counts['total']}</div><div class="l">Offres</div></div>
        <div class="kpi"><div class="v">{counts['complete']}</div><div class="l">Coûts complets</div></div>
        <div class="kpi"><div class="v">{counts['incomplete']}</div><div class="l">Incomplètes</div></div>
        <div class="kpi"><div class="v">{counts['fx_missing']}</div><div class="l">Devise non vérifiée</div></div>
      </div>
    </div>
    <div class="card"><table><thead><tr><th>Offre</th><th>Prix produit</th><th>Livraison</th>
      <th>Frais</th><th>Total connu</th><th>Devise</th><th>Total EUR</th><th>Délai</th>
      <th>Stock</th><th>Note</th><th>Fiabilité</th><th>Match</th><th>Vérification</th>
      </tr></thead><tbody>{html_rows}</tbody></table></div>
    <div class="card"><div class="sub">Les taxes et droits inconnus ne sont jamais présentés
      comme inclus. Les coûts sont uniquement comparés après normalisation de la devise et
      du périmètre des frais.</div></div>
    """
    return layout("/research", "Comparer les fournisseurs", body, msg, err)


def watchlist_page(watchlist: list, risks: list, rates: list, msg="", err="") -> str:
    rows = "".join(
        f"""<tr><td>{e((w.get('offer_title') or '')[:70])}<div class="sub">{e(w.get('supplier_name'))}</div></td>
        <td>{_cost_cell(w)}</td><td class="mono">{e(w.get('stock') if w.get('stock') is not None else '—')}</td>
        <td>{e(w.get('research_title') or '—')}</td><td class="sub">{e(w.get('reason') or '')}</td>
        <td class="sub mono">{e(w.get('created_at') or '')}</td>
        <td><form class="inline" method="post" action="/research/suppliers/offers/{w['supplier_product_id']}/unwatch"><button class="ghost">Retirer</button></form></td></tr>"""
        for w in watchlist) or '<tr><td colspan="7" class="empty">Watchlist vide.</td></tr>'
    risk_rows = "".join(
        f"""<tr><td>{badge(r['severity'])}</td><td>{e(r.get('supplier_name') or '')}</td>
        <td>{e(r.get('kind'))}</td><td>{e(r['message'])}</td><td class="sub mono">{e(r['detected_at'])}</td>
        <td><form class="inline" method="post" action="/research/suppliers/risk/{r['id']}/ack"><button class="ghost">Acquitter</button></form></td></tr>"""
        for r in risks) or '<tr><td colspan="6" class="empty">Aucune alerte ouverte.</td></tr>'
    rate_rows = "".join(
        f"""<tr><td class="mono">{e(r['currency'])} → {e(r['base_currency'])}</td>
        <td class="mono">{float(r['rate']):.6f}</td><td>{e(r['source'])}</td>
        <td class="sub mono">{e(r['observed_at'])}</td><td>{badge('simulated') if int(r['is_simulated']) else 'non'}</td></tr>"""
        for r in rates) or '<tr><td colspan="5" class="empty">Aucun taux manuel. EUR reste la devise de référence.</td></tr>'
    body = f"""
    <div class="row" style="margin-bottom:12px">
      <a href="/research/suppliers"><button class="ghost">← Supplier Finder</button></a>
      <form class="inline" method="post" action="/research/suppliers/risk-scan">
        <button>Analyser tous les risques</button></form>
    </div>
    <div class="card"><h2 style="margin-top:0">Watchlist fournisseur</h2>
      <table><thead><tr><th>Offre</th><th>Coût livré</th><th>Stock</th><th>Produit recherche</th>
      <th>Raison</th><th>Ajouté</th><th></th></tr></thead><tbody>{rows}</tbody></table></div>
    <div class="card"><h2 style="margin-top:0">Alertes de risque</h2>
      <table><thead><tr><th>Gravité</th><th>Fournisseur</th><th>Type</th><th>Message</th>
      <th>Date</th><th></th></tr></thead><tbody>{risk_rows}</tbody></table></div>
    <div class="card"><h2 style="margin-top:0">Taux de change manuels</h2>
      <div class="sub">Aucun taux n'est téléchargé automatiquement. Un taux doit avoir
        une source et une date ; sinon la conversion reste non vérifiée.</div>
      <table><thead><tr><th>Paire</th><th>Taux</th><th>Source</th><th>Date</th><th>Simulé</th>
      </tr></thead><tbody>{rate_rows}</tbody></table>
      <form method="post" action="/research/suppliers/fx" class="grid g4" style="margin-top:12px">
        <div><label>Devise</label><input name="currency" placeholder="USD" required></div>
        <div><label>Taux vers EUR</label><input name="rate" inputmode="decimal" required></div>
        <div><label>Source</label><input name="source" placeholder="relevé manuel" required></div>
        <div><label>Date</label><input name="observed_at" placeholder="2026-12-09" required></div>
        <div class="row"><button>Enregistrer le taux</button></div>
      </form>
    </div>
    """
    return layout("/research", "Watchlist fournisseur", body, msg, err)
