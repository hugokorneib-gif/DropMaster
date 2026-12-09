"""Pages HTML du scoring produit (Sprint 4.2)."""
from __future__ import annotations

from ..views import badge, e, layout
from . import scoring_rules as rules
from ..research_views import UNVERIFIED

STATUS_LABELS = {
    "scored": "Score calculé",
    "insufficient": "Couverture insuffisante",
    "stale": "Score obsolète",
}
STATUS_CLASSES = {
    "scored": "ok",
    "insufficient": "warn",
    "stale": "warn",
}


def _status_badge(item: dict) -> str:
    status = item.get("status") or "scored"
    cls = STATUS_CLASSES.get(status, "neutral")
    return f'<span class="badge {cls}">{e(STATUS_LABELS.get(status, status))}</span>'


def _score_value(value) -> str:
    if value is None:
        return '<span class="badge neutral">Non calculé</span>'
    return f'<span class="mono" style="font-size:20px;font-weight:800">{value:.1f}</span><span class="sub">/100</span>'


def _pct(value) -> str:
    if value is None:
        return UNVERIFIED
    return f'<span class="mono">{value * 100:.0f} %</span>'


def _freshness(item: dict) -> str:
    days = item.get("freshness_days")
    if days is None:
        return UNVERIFIED
    return f'<span class="mono">{days:.0f} jour(s)</span>'


def _review_cell(item: dict) -> str:
    flag = rules.review_flag(item.get("score"), item.get("coverage"),
                             item.get("confidence"))
    cls = "ok" if flag.startswith("Mérite") else (
        "warn" if flag.startswith("Score élevé") else "neutral")
    return f'<span class="badge {cls}">{e(flag)}</span>'


def scoring_panel(item: dict, info: dict, msg: str = "", err: str = "") -> str:
    """Bloc à insérer dans la fiche produit de recherche."""
    latest = info.get("latest")
    if latest is None:
        return f"""<div class="card"><h3 style="margin-top:0">Scoring produit</h3>
        <p class="sub">Aucun score enregistré. Le calcul est explicable et ne
          constitue pas une garantie de ventes.</p>
        <form class="inline" method="post" action="/research/{item['id']}/score">
          <button>Calculer le score</button></form>
        {f'<div class="msg ok">{e(msg)}</div>' if msg else ''}
        {f'<div class="msg bad">{e(err)}</div>' if err else ''}
        </div>"""

    sub_rows = ""
    subs = latest.get("sub_scores") or {}
    for name in rules.CRITERIA:
        value = subs.get(name)
        weight = (latest.get("weights") or rules.WEIGHTS).get(name, 0)
        sub_rows += f"""<tr><td>{e(rules.CRITERIA_LABELS.get(name, name))}</td>
          <td class="mono">{f'{value:.1f}/100' if value is not None else 'Non vérifié'}</td>
          <td class="mono">{weight * 100:.0f} %</td>
          <td>{'—' if value is None else f'<span class="mono">{value:.1f}</span>'}</td></tr>"""

    missing = latest.get("missing") or []
    missing_html = "".join(
        f'<li>{e(m.get("label"))} — champs : {e(", ".join(m.get("fields") or []))}</li>'
        for m in missing) or '<li>Aucune donnée manquante sur les six critères.</li>'

    explanation = latest.get("explanation") or {}
    reasons = explanation.get("reasons") or []
    reason_html = "".join(f"<li>{e(r)}</li>" for r in reasons)

    change = info.get("change") or {}
    change_reasons = change.get("reasons") or []
    change_html = ""
    if change_reasons:
        change_html = f"""<div class="card" style="margin-top:12px">
          <h4 style="margin-top:0">Évolution depuis le score précédent</h4>
          <ul class="sub">{''.join(f'<li>{e(r)}</li>' for r in change_reasons)}</ul>
        </div>"""

    history_rows = "".join(
        f"""<tr><td class="mono">{e(h.get('created_at') or '')}</td>
        <td>{_score_value(h.get('score'))}</td>
        <td>{_pct(h.get('coverage'))}</td>
        <td>{_pct(h.get('confidence'))}</td>
        <td>{_status_badge(h)}</td><td class="mono">{e(h.get('engine_version') or '')}</td></tr>"""
        for h in info.get("history") or []) or \
        '<tr><td colspan="6" class="empty">Aucun historique.</td></tr>'

    return f"""<div class="card">
      <div class="row" style="justify-content:space-between">
        <div><h3 style="margin:0">Scoring produit</h3>
          <div class="sub">{e(rules.label_for(latest.get('score')))}{' · Score partiel' if latest.get('score') is not None and (latest.get('coverage') or 0) < 1 else ''} · {_review_cell(latest)}</div></div>
        <div>{_status_badge(latest)}</div>
      </div>
      {f'<div class="msg ok">{e(msg)}</div>' if msg else ''}
      {f'<div class="msg bad">{e(err)}</div>' if err else ''}
      <div class="kpis" style="margin-top:14px">
        <div class="kpi"><div class="v">{'—' if latest.get('score') is None else f"{latest['score']:.1f}"}</div>
          <div class="l">Score /100</div></div>
        <div class="kpi"><div class="v">{_pct(latest.get('coverage'))}</div><div class="l">Couverture</div></div>
        <div class="kpi"><div class="v">{_pct(latest.get('confidence'))}</div><div class="l">Confiance</div></div>
        <div class="kpi"><div class="v">{_freshness(latest)}</div><div class="l">Fraîcheur</div></div>
      </div>
      <div class="sub">Moteur {e(latest.get('engine_version') or '')} · calcul
        {e(latest.get('created_at') or '')} · {e(rules.label_for(latest.get('score')))}</div>
      <table style="margin-top:12px"><thead><tr><th>Critère</th><th>Sous-score</th>
        <th>Poids</th><th>Contribution</th></tr></thead><tbody>{sub_rows}</tbody></table>
      <div class="grid g2" style="margin-top:14px">
        <div><h4>Données manquantes</h4><ul class="sub">{missing_html}</ul></div>
        <div><h4>Explication</h4><ul class="sub">{reason_html}</ul></div>
      </div>
      {change_html}
      <h4>Historique des scores</h4>
      <table><thead><tr><th>Date</th><th>Score</th><th>Couverture</th>
        <th>Confiance</th><th>Statut</th><th>Version</th></tr></thead>
        <tbody>{history_rows}</tbody></table>
      <div class="row" style="margin-top:12px">
        <form class="inline" method="post" action="/research/{item['id']}/score">
          <button class="ghost">Recalculer</button></form>
      </div>
      <div class="sub" style="margin-top:8px">{e(latest.get('explanation', {}).get('disclaimer') or 'Indicateur de recherche, pas une garantie de ventes.')}</div>
    </div>"""


def scoring_page(items: list, stats: dict, filters: dict, versions: list,
                 msg="", err="") -> str:
    rows = ""
    for item in items:
        score = ('<span class="mono" style="font-weight:800">'
                 f'{item["score"]:.1f}</span>' if item.get("score") is not None
                 else '<span class="badge neutral">Non calculé</span>')
        missing = len(item.get("missing") or [])
        rows += f"""<tr>
          <td><input type="checkbox" name="ids" value="{item['research_product_id']}"
                     style="width:auto"></td>
          <td><a href="/research/{item['research_product_id']}"><strong>{e((item.get('title') or '')[:80])}</strong></a>
            <div class="sub">#{item['research_product_id']} · {e(item.get('source_name') or '—')}</div></td>
          <td class="mono">{score}</td>
          <td>{_pct(item.get('coverage'))}</td>
          <td class="mono">{_pct(item.get('confidence'))}</td>
          <td>{_freshness(item)}</td>
          <td>{_status_badge(item)}</td>
          <td>{_review_cell(item)}</td>
          <td class="mono">{missing}</td></tr>"""
    if not rows:
        rows = '<tr><td colspan="9" class="empty">Aucun score. Lance un calcul global.</td></tr>'

    version_rows = "".join(
        f"""<tr><td class="mono">{e(v['version'])}</td>
        <td class="sub mono">{e(v['weights'])}</td>
        <td class="sub">{e(v.get('description') or '')}</td>
        <td>{badge('active' if int(v.get('is_active') or 0) else 'disconnected')}</td></tr>"""
        for v in versions) or '<tr><td colspan="4" class="empty">Aucune version.</td></tr>'

    min_conf = filters.get("min_confidence")
    body = f"""
    <div class="sub">Score explicable, renormalisé sur les critères vérifiés.
      À moins de 50 % de couverture, aucun score numérique n'est affiché.
      Un score n'est jamais une garantie de ventes.</div>
    <div class="kpis">
      <div class="kpi"><div class="v">{stats['scored']}</div><div class="l">Scores numériques</div></div>
      <div class="kpi"><div class="v">{'—' if stats['average'] is None else f"{stats['average']:.1f}"}</div><div class="l">Score moyen</div></div>
      <div class="kpi"><div class="v">{stats['insufficient']}</div><div class="l">Couverture insuffisante</div></div>
      <div class="kpi"><div class="v">{stats['stale']}</div><div class="l">Scores obsolètes</div></div>
    </div>
    <div class="card"><form method="get" action="/research/scoring">
      <div class="grid g4">
        <div><label>Recherche</label><input name="q" value="{e(filters.get('q', ''))}"></div>
        <div><label>Score minimum</label><input name="min_score" inputmode="decimal" value="{e(filters.get('min_score', ''))}"></div>
        <div><label>Score maximum</label><input name="max_score" inputmode="decimal" value="{e(filters.get('max_score', ''))}"></div>
        <div><label>Confiance minimum (%)</label><input name="min_confidence" inputmode="decimal" value="{e('' if min_conf is None else f'{min_conf * 100:.0f}')}"></div>
      </div>
      <div class="row" style="margin-top:10px">
        <label style="text-transform:none;color:var(--txt)">
          <input type="checkbox" name="stale" value="1" style="width:auto"
                 {'checked' if filters.get('stale') else ''}> données périmées</label>
        <label style="text-transform:none;color:var(--txt)">
          <input type="checkbox" name="insufficient" value="1" style="width:auto"
                 {'checked' if filters.get('insufficient') else ''}> couverture insuffisante</label>
        <button>Filtrer</button>
        <a href="/research/scoring"><button type="button" class="ghost">Réinitialiser</button></a>
      </div>
    </form></div>
    <div class="card">
      <form method="post" action="/research/scoring/run" class="row" style="margin-bottom:12px">
        <label style="margin:0;text-transform:none;color:var(--txt)">Calcul global</label>
        <select name="mode" style="width:220px">
          <option value="all">Tous les produits</option>
          <option value="unscored">Seulement non scorés</option>
          <option value="stale">Seulement obsolètes</option>
        </select>
        <button>Lancer le scoring</button>
        <span class="sub">Les alertes de variation sont créées automatiquement.</span>
      </form>
      <form method="get" action="/research/compare">
        <table><thead><tr><th></th><th>Produit</th><th>Score</th><th>Couverture</th>
          <th>Confiance</th><th>Fraîcheur</th><th>Statut</th><th>Recommandation</th>
          <th>Manquants</th>
          </tr></thead><tbody>{rows}</tbody></table>
        <div class="row" style="margin-top:10px">
          <button>Comparer la sélection</button>
          <span class="sub">Sélectionne jusqu'à 8 produits.</span>
        </div>
      </form>
    </div>
    <div class="card"><h3 style="margin-top:0">Versions du moteur</h3>
      <table><thead><tr><th>Version</th><th>Pondérations</th><th>Description</th>
      <th>Actif</th></tr></thead><tbody>{version_rows}</tbody></table></div>
    """
    return layout("/research", "Scoring produit", body, msg, err)


def scoring_compare_page(items: list) -> str:
    if not items:
        body = """<div class="card"><h3 style="margin-top:0">Comparaison</h3>
        <p class="sub">Aucun produit sélectionné. Reviens au scoring et coche
          des produits.</p>
        <a href="/research/scoring"><button class="ghost">← Scoring</button></a></div>"""
        return layout("/research", "Comparer les produits", body)

    headers = "".join(
        f"<th>{e((item.get('title') or '')[:60])}<div class=\"sub\">"
        f"#{item['research_id']} · {e(item.get('engine_version') or 'sans score')}"
        f"</div></th>" for item in items)
    rows = "".join(
        f"<tr><td><strong>{e(rules.CRITERIA_LABELS.get(name, name))}</strong>"
        f"<div class=\"sub\">{rules.WEIGHTS.get(name, 0) * 100:.0f} %</div></td>"
        + "".join(
            f"<td class=\"mono\">{(item.get('sub_scores') or {}).get(name):.1f}"
            if (item.get('sub_scores') or {}).get(name) is not None else
            f"<td class=\"mono\">—"
            for item in items)
        + "</tr>"
        for name in rules.CRITERIA)
    body = f"""
    <div class="row" style="margin-bottom:12px">
      <a href="/research/scoring"><button class="ghost">← Scoring</button></a>
      <span class="sub">Comparaison de {len(items)} produit(s). Les valeurs
        manquantes sont affichées « — ».</span>
    </div>
    <div class="card"><table><thead><tr><th>Critère</th>{headers}</tr></thead>
      <tbody>
        <tr><td><strong>Score global</strong></td>
        {''.join(f'<td class="mono" style="font-weight:800">{item["score"]:.1f}</td>'
                 if item.get('score') is not None else '<td>—</td>' for item in items)}
        </tr>
        <tr><td>Couverture</td>
        {''.join(f'<td class="mono">{item["coverage"] * 100:.0f} %</td>'
                 if item.get('coverage') is not None else '<td>—</td>' for item in items)}
        </tr>
        <tr><td>Confiance</td>
        {''.join(f'<td class="mono">{item["confidence"] * 100:.0f} %</td>'
                 if item.get('confidence') is not None else '<td>—</td>' for item in items)}
        </tr>
        <tr><td>Fraîcheur</td>
        {''.join(f'<td class="mono">{item["freshness_days"]:.0f} j</td>'
                 if item.get('freshness_days') is not None else '<td>—</td>' for item in items)}
        </tr>
        {rows}
      </tbody></table></div>
    <div class="card"><div class="sub">Ce tableau compare des indicateurs de
      recherche. Il ne garantit ni les ventes ni la disponibilité fournisseur.</div></div>
    """
    return layout("/research", "Comparer les produits", body)
