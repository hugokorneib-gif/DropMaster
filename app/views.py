"""Rendu HTML (aucune dépendance de template externe)."""
from __future__ import annotations

import html
import json
from datetime import datetime
from urllib.parse import quote
from . import __version__

from .connectors import channel_label, STORE_CONNECTORS, SUPPLIER_CONNECTORS
from .pricing import ROUND_MODES

CSS = """
:root{--bg:#090b10;--card:#121722;--card2:#171d2a;--line:#263044;--txt:#edf1f7;
--muted:#9aa4b5;--ok:#34d399;--warn:#fbbf24;--bad:#fb7185;--accent:#648cff;--accent2:#9b87f5}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(circle at 85% 0,#17213a 0,transparent 28%),var(--bg);color:var(--txt);font:14px/1.55 Inter,system-ui,"Segoe UI",sans-serif}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
.app{display:flex;min-height:100vh}nav{width:224px;background:rgba(8,10,15,.94);border-right:1px solid var(--line);padding:18px 12px;position:sticky;top:0;height:100vh;overflow-y:auto}
nav .brand{font-weight:900;letter-spacing:.7px;padding:2px 10px 20px;font-size:17px}nav .brand span{color:var(--accent)}
nav a{display:block;padding:9px 11px;border-radius:9px;color:var(--muted);font-weight:650;font-size:13px;margin:1px 0}
nav a:hover{background:var(--card2);color:var(--txt);text-decoration:none}nav a.active{background:linear-gradient(90deg,#1d2a48,#171d2a);color:#fff;box-shadow:inset 3px 0 0 var(--accent)}
nav .foot{position:fixed;bottom:12px;width:200px;font-size:11px;color:#667188}
main{flex:1;padding:28px 34px 48px;max-width:1500px;width:calc(100% - 224px)}h1{font-size:24px;letter-spacing:-.02em;margin:0 0 6px}h2{font-size:16px;margin:24px 0 10px}
.sub{color:var(--muted);font-size:12px}.card{background:linear-gradient(145deg,var(--card),#10141d);border:1px solid var(--line);border-radius:14px;padding:18px;margin-bottom:18px;box-shadow:0 14px 38px rgba(0,0,0,.12)}
.kpis{display:grid;grid-template-columns:repeat(4,minmax(120px,1fr));gap:14px;margin:18px 0}.kpi{background:linear-gradient(145deg,var(--card2),var(--card));border:1px solid var(--line);border-radius:14px;padding:16px}
.kpi .v{font-size:27px;font-weight:850;letter-spacing:-.5px}.kpi .l{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.07em}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{padding:10px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{color:var(--muted);font-size:10px;text-transform:uppercase;letter-spacing:.07em;font-weight:800}
.badge{display:inline-block;padding:3px 8px;border-radius:999px;font-size:11px;font-weight:800}.ok{background:rgba(52,211,153,.13);color:var(--ok)}.warn{background:rgba(251,191,36,.13);color:var(--warn)}.bad{background:rgba(251,113,133,.13);color:var(--bad)}.neutral{background:#252d3d;color:var(--muted)}
label{display:block;font-size:10px;color:var(--muted);margin:0 0 5px;text-transform:uppercase;letter-spacing:.07em}input,select,textarea{width:100%;background:#090c12;border:1px solid var(--line);border-radius:9px;color:var(--txt);padding:9px 11px;font:inherit}
input:focus,select:focus,textarea:focus{outline:2px solid rgba(100,140,255,.25);border-color:var(--accent)}input[type=file]{padding:6px}button{background:linear-gradient(135deg,var(--accent),#5479dd);border:0;color:#fff;padding:9px 14px;border-radius:9px;font-weight:800;cursor:pointer;font-size:13px}button.ghost{background:#242d3d}button.danger{background:#44242c;color:#ffc1cb}
form.inline{display:inline}.grid{display:grid;gap:12px}.g2{grid-template-columns:1fr 1fr}.g3{grid-template-columns:1fr 1fr 1fr}.g4{grid-template-columns:repeat(4,1fr)}
.msg{padding:11px 14px;border-radius:9px;margin-bottom:14px;font-size:13px}.msg.ok{background:rgba(52,211,153,.1);color:var(--ok);border:1px solid rgba(52,211,153,.25)}.msg.bad{background:rgba(251,113,133,.1);color:var(--bad);border:1px solid rgba(251,113,133,.25)}
.mono{font-family:ui-monospace,Consolas,monospace;font-size:12px}.empty{color:var(--muted);padding:18px 0}.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
@media(max-width:980px){nav{width:188px}main{width:calc(100% - 188px);padding:22px}.kpis{grid-template-columns:repeat(2,1fr)}.g4{grid-template-columns:1fr 1fr}}
@media(max-width:720px){.app{display:block}nav{position:relative;width:100%;height:auto;display:flex;gap:4px;overflow-x:auto}nav .brand,nav .foot{display:none}nav a{white-space:nowrap}main{width:100%;padding:18px}.g2,.g3,.g4{grid-template-columns:1fr}}
"""

NAV = [
    ("/", "Dashboard"),
    ("/orders", "Commandes"),
    ("/stores", "Boutiques"),
    ("/suppliers", "Fournisseurs"),
    ("/import", "Import"),
    ("/products", "Produits & brouillons"),
    ("/research", "Recherche produits"),
    ("/research/trending", "Tendances"),
    ("/pricing", "Tarification"),
    ("/monitoring", "Surveillance"),
    ("/sync", "Synchronisation"),
    ("/tasks", "Tâches"),
    ("/notifications", "Notifications"),
    ("/errors", "Erreurs & logs"),
    ("/backup", "Sauvegardes"),
    ("/finance", "Finance"),
    ("/ads", "Ads Intelligence"),
    ("/assistant", "Assistant IA"),
    ("/studio", "AI Studio"),
    ("/support", "Support"),
    ("/automation", "Automatisations"),
    ("/accounts", "Comptes"),
]


def e(value) -> str:
    return html.escape("" if value is None else str(value))


def layout(active: str, title: str, body: str, msg: str = "", err: str = "") -> str:
    links = "".join(
        f'<a href="{href}" class="{"active" if href == active else ""}">{label}</a>'
        for href, label in NAV
    )
    flash = ""
    if msg:
        flash += f'<div class="msg ok">{e(msg)}</div>'
    if err:
        flash += f'<div class="msg bad">{e(err)}</div>'
    return f"""<!doctype html><html lang="fr"><head><meta charset="utf-8">
<title>{e(title)} — DROPMASTER</title><style>{CSS}</style></head><body>
<div class="app"><nav>
  <div class="brand">DROP<span>MASTER</span></div>
  {links}
  <div class="foot">v{e(__version__)}<br>base locale</div>
</nav><main><h1>{e(title)}</h1>{flash}{body}</main></div></body></html>"""


def badge(status: str) -> str:
    cls = {"connected": "ok", "draft": "neutral", "active": "ok", "failed": "bad",
           "error": "bad", "expired": "warn", "disconnected": "neutral",
           "done": "ok", "partial": "warn", "running": "neutral",
           "scheduled": "warn", "published": "ok", "queued": "neutral",
           "cancelled": "neutral", "simulated": "warn", "available": "ok",
           "orphan": "bad", "warning": "warn", "critical": "bad",
           "info": "neutral"}.get(status, "neutral")
    return f'<span class="badge {cls}">{e(status)}</span>'


def money(v) -> str:
    try:
        return f"{float(v):,.2f} €".replace(",", " ").replace(".", ",")
    except (TypeError, ValueError):
        return "—"


# ---------------------------------------------------------------- dashboard

def dashboard(stats: dict, alerts: list, jobs: list, errors: list) -> str:
    kpis = "".join(
        f'<div class="kpi"><div class="v">{e(v)}</div><div class="l">{e(l)}</div></div>'
        for l, v in stats["kpis"]
    )
    alert_rows = "".join(
        f'<tr><td>{badge(a["severity"])}</td><td>{e(a["title"])}</td>'
        f'<td class="sub">{e(a["created_at"])}</td></tr>' for a in alerts
    ) or '<tr><td colspan="3" class="empty">Aucune alerte.</td></tr>'

    job_rows = "".join(
        f'<tr><td><a href="/import/{j["id"]}">#{j["id"]}</a></td><td>{e(j["filename"] or "—")}</td>'
        f'<td>{badge(j["state"])}</td><td>{j["created_rows"]} créés / {j["skipped_rows"]} doublons'
        f' / {j["error_rows"]} erreurs</td><td class="sub">{e(j["created_at"])}</td></tr>'
        for j in jobs
    ) or '<tr><td colspan="5" class="empty">Aucun import.</td></tr>'

    err_rows = "".join(
        f'<tr><td>{e(x["scope"])}</td><td>{badge(x["severity"])}</td><td>{e(x["message"][:120])}</td>'
        f'<td class="sub">{e(x["created_at"])}</td></tr>' for x in errors
    ) or '<tr><td colspan="4" class="empty">Aucune erreur enregistrée.</td></tr>'

    body = f"""
    <div class="sub">Sprint 1 — socle, boutiques, fournisseurs, import CSV, tarification, export, sauvegardes.</div>
    <div class="kpis">{kpis}</div>
    <div class="card"><h2 style="margin-top:0">Alertes</h2>
      <table><thead><tr><th>Niveau</th><th>Titre</th><th>Date</th></tr></thead>
      <tbody>{alert_rows}</tbody></table></div>
    <div class="card"><h2 style="margin-top:0">Derniers imports</h2>
      <table><thead><tr><th>Job</th><th>Fichier</th><th>État</th><th>Résultat</th><th>Date</th></tr></thead>
      <tbody>{job_rows}</tbody></table></div>
    <div class="card"><h2 style="margin-top:0">Dernières erreurs</h2>
      <table><thead><tr><th>Portée</th><th>Niveau</th><th>Message</th><th>Date</th></tr></thead>
      <tbody>{err_rows}</tbody></table></div>
    """
    return layout("/", "Dashboard", body)


# ---------------------------------------------------------------- boutiques

def stores_page(stores: list, msg: str = "", err: str = "") -> str:
    rows = ""
    for s in stores:
        domain = s["domain"] or "—"
        rows += f"""<tr>
          <td><strong>{e(s['name'])}</strong><div class="sub">{e(domain)}</div></td>
          <td>{e(channel_label(s['channel']))}</td>
          <td>{badge(s['status'])}</td>
          <td class="sub">{e(s['last_sync_at'] or 'jamais')}{
            ('<br>' + e((s['last_error'] or '')[:80])) if s['last_error'] else ''}</td>
          <td><div class="row">
            <form class="inline" method="post" action="/stores/{s['id']}/test">
              <button class="ghost">Tester</button></form>
            <form class="inline" method="post" action="/stores/{s['id']}/delete"
                  onsubmit="return confirm('Supprimer cette boutique ?')">
              <button class="danger">Suppr.</button></form>
          </div></td></tr>"""
    if not rows:
        rows = '<tr><td colspan="5" class="empty">Aucune boutique connectée.</td></tr>'

    options = "".join(
        f'<option value="{k}">{e(channel_label(k))}</option>' for k in STORE_CONNECTORS
    ) + "".join(
        f'<option value="{k}">{e(channel_label(k))} (connecteur à venir)</option>'
        for k in ("woocommerce", "etsy", "tiktok_shop", "wix")
    )

    body = f"""
    <div class="sub">Le test de connexion appelle réellement l'API du canal. Aucun jeton n'est affiché ni journalisé.</div>
    <div class="card"><table>
      <thead><tr><th>Boutique</th><th>Canal</th><th>Statut</th><th>Dernier sync / erreur</th><th></th></tr></thead>
      <tbody>{rows}</tbody></table></div>
    <div class="card"><h2 style="margin-top:0">Ajouter une boutique</h2>
      <form method="post" action="/stores">
        <div class="grid g4">
          <div><label>Nom</label><input name="name" required placeholder="Ma boutique"></div>
          <div><label>Canal</label><select name="channel">{options}</select></div>
          <div><label>Domaine</label><input name="domain" placeholder="ma-boutique.myshopify.com"></div>
          <div><label>Devise</label><input name="currency" value="EUR"></div>
        </div>
        <div class="grid g2" style="margin-top:10px">
          <div><label>Jeton / clé API (chiffré en base)</label>
            <input name="token" type="password" placeholder="shpat_… ou token OAuth"></div>
          <div><label>Type de jeton</label>
            <select name="kind"><option value="api_token">API token</option>
            <option value="oauth_token">OAuth token</option></select></div>
        </div>
        <div style="margin-top:12px"><button>Enregistrer</button></div>
      </form></div>
    """
    return layout("/stores", "Boutiques", body, msg, err)


# ---------------------------------------------------------------- fournisseurs

def suppliers_page(suppliers: list, msg: str = "", err: str = "") -> str:
    rows = ""
    for s in suppliers:
        caps = ", ".join(sorted(SUPPLIER_CONNECTORS[s["connector_type"]].capabilities)) \
            if s["connector_type"] in SUPPLIER_CONNECTORS else "—"
        rows += f"""<tr>
          <td><strong>{e(s['name'])}</strong><div class="sub mono">{e(s['slug'])}</div></td>
          <td>{e(s['connector_type'])}</td>
          <td class="sub">{e(caps)}</td>
          <td>{e(s['country'] or '—')}</td>
          <td><form class="inline" method="post" action="/suppliers/{s['id']}/delete"
              onsubmit="return confirm('Supprimer ce fournisseur ?')">
              <button class="danger">Suppr.</button></form></td></tr>"""
    if not rows:
        rows = '<tr><td colspan="5" class="empty">Aucun fournisseur.</td></tr>'

    options = "".join(f'<option value="{k}">{k}</option>' for k in SUPPLIER_CONNECTORS)

    body = f"""
    <div class="sub">Un fournisseur = une ligne + un connecteur. Ajouter un connecteur ne demande aucune modification du moteur.</div>
    <div class="card"><table>
      <thead><tr><th>Nom</th><th>Connecteur</th><th>Capacités</th><th>Pays</th><th></th></tr></thead>
      <tbody>{rows}</tbody></table></div>
    <div class="card"><h2 style="margin-top:0">Ajouter un fournisseur</h2>
      <form method="post" action="/suppliers">
        <div class="grid g4">
          <div><label>Nom</label><input name="name" required placeholder="AliExpress"></div>
          <div><label>Identifiant (slug)</label><input name="slug" required placeholder="aliexpress"></div>
          <div><label>Connecteur</label><select name="connector_type">{options}</select></div>
          <div><label>Pays</label><input name="country" placeholder="CN"></div>
        </div>
        <div class="grid g2" style="margin-top:10px">
          <div><label>Clé API (optionnel, chiffrée)</label><input name="api_key" type="password"></div>
          <div><label>Notes</label><input name="notes"></div>
        </div>
        <div style="margin-top:12px"><button>Enregistrer</button></div>
      </form></div>
    """
    return layout("/suppliers", "Fournisseurs", body, msg, err)


# ---------------------------------------------------------------- import

def import_page(suppliers: list, jobs: list, mapping_hint: str, msg="", err="") -> str:
    options = "".join(
        f'<option value="{s["id"]}">{e(s["name"])} ({e(s["connector_type"])})</option>'
        for s in suppliers
    ) or '<option value="">— aucun fournisseur —</option>'

    rows = "".join(
        f'<tr><td><a href="/import/{j["id"]}">#{j["id"]}</a></td><td>{e(j["filename"] or "—")}</td>'
        f'<td>{badge(j["state"])}</td><td>{j["total_rows"]}</td><td>{j["created_rows"]}</td>'
        f'<td>{j["updated_rows"]}</td><td>{j["skipped_rows"]}</td><td>{j["error_rows"]}</td>'
        f'<td class="sub">{e(j["created_at"])}</td></tr>' for j in jobs
    ) or '<tr><td colspan="9" class="empty">Aucun import encore.</td></tr>'

    body = f"""
    <div class="sub">Colonnes attendues : external_id, title, cost. Optionnelles : shipping, url, rating, reviews, sold, stock, image, currency.
      Les doublons sont détectés par (fournisseur, external_id) et dans le fichier. Chaque ligne est tracée.</div>
    <div class="card"><h2 style="margin-top:0">Importer un CSV</h2>
      <form method="post" action="/import" enctype="multipart/form-data">
        <div class="grid g3">
          <div><label>Fournisseur</label><select name="supplier_id" required>{options}</select></div>
          <div><label>Fichier CSV</label><input type="file" name="file" accept=".csv,text/csv" required></div>
          <div><label>Actions</label><div class="row"><button>Importer</button></div></div>
        </div>
        <div style="margin-top:10px"><label>Mapping manuel (optionnel, JSON)</label>
          <input name="mapping" placeholder='{{"external_id":"ID","title":"Nom","cost":"Prix"}}'></div>
      </form>
      <div class="sub" style="margin-top:10px">Exemple de mapping détecté : {e(mapping_hint)}</div>
      <div style="margin-top:10px"><a href="/import/template.csv">Télécharger un CSV modèle</a></div>
    </div>
    <div class="card"><h2 style="margin-top:0">Historique des imports</h2>
      <table><thead><tr><th>Job</th><th>Fichier</th><th>État</th><th>Lignes</th><th>Créés</th>
      <th>MAJ</th><th>Doublons</th><th>Erreurs</th><th>Date</th></tr></thead>
      <tbody>{rows}</tbody></table></div>
    """
    return layout("/import", "Import CSV", body, msg, err)


def import_detail(job: dict, rows: list) -> str:
    body_rows = "".join(
        f"<tr><td>{e(r['row_number'])}</td><td class='mono'>{e(r['external_id'] or '—')}</td>"
        f"<td>{e((r['title'] or '')[:70])}</td><td>{badge(r['action'])}</td>"
        f"<td class='sub'>{e(r['error'] or '')}</td></tr>" for r in rows
    ) or '<tr><td colspan="5" class="empty">Aucune ligne.</td></tr>'

    body = f"""
    <div class="card">
      <div class="row"><a href="/import">← Retour</a></div>
      <table style="margin-top:10px">
        <tr><th>Fichier</th><td>{e(job['filename'] or '—')}</td></tr>
        <tr><th>État</th><td>{badge(job['state'])}</td></tr>
        <tr><th>Mapping</th><td class="mono">{e(job['mapping_json'])}</td></tr>
        <tr><th>Résultat</th><td>{job['total_rows']} lignes · {job['created_rows']} créés ·
          {job['updated_rows']} mis à jour · {job['skipped_rows']} doublons · {job['error_rows']} erreurs</td></tr>
        <tr><th>Date</th><td>{e(job['created_at'])} → {e(job['finished_at'] or 'en cours')}</td></tr>
      </table>
    </div>
    <div class="card"><table>
      <thead><tr><th>#</th><th>ID source</th><th>Titre</th><th>Action</th><th>Erreur</th></tr></thead>
      <tbody>{body_rows}</tbody></table></div>
    """
    return layout("/import", f"Import #{job['id']}", body)


# ---------------------------------------------------------------- produits

def _pagination(path: str, page_key: str, current_page: int,
                total_items: int, page_size: int, extra_query: str = "") -> str:
    total_pages = max(1, (total_items + page_size - 1) // page_size)
    if total_pages <= 1:
        return ""
    start = (current_page - 1) * page_size + 1
    end = min(current_page * page_size, total_items)
    previous = (f'<a href="{path}?{page_key}={current_page - 1}{extra_query}">'
                "Précédent</a>" if current_page > 1 else "")
    next_page = (f'<a href="{path}?{page_key}={current_page + 1}{extra_query}">'
                 "Suivant</a>" if current_page < total_pages else "")
    return (f'<div class="row" style="justify-content:space-between;margin-top:12px">'
            f'<span class="sub">{start}–{end} sur {total_items}</span>'
            f'<span>{previous} · page {current_page}/{total_pages} · {next_page}</span>'
            "</div>")


def products_page(products: list, msg="", err="", *, current_page: int = 1,
                  total_items: int | None = None, page_size: int = 50) -> str:
    total_items = len(products) if total_items is None else total_items
    rows = ""
    for p in products:
        ratio = (p["price"] / p["cost_snapshot"]) if p["cost_snapshot"] and p["price"] else 0
        rows += f"""<tr>
          <td><strong>{e(p['title'][:80])}</strong><div class="sub mono">#{p['id']} · {e(p['draft_state'] or 'sans brouillon')}</div></td>
          <td>{e(p['vendor'] or '—')}</td>
          <td class="mono">{money(p['cost_snapshot'])}</td>
          <td class="mono">{money(p['price'])}</td>
          <td class="mono">×{f"{ratio:.2f}".replace(".", ",")}</td>
          <td>{badge(p['status'])}</td>
          <td>{badge(p['draft_state'] or 'none')}</td>
          <td><form class="inline" method="post" action="/products/{p['id']}/reprice">
            <button class="ghost">Recalculer</button></form></td></tr>"""
    if not rows:
        rows = '<tr><td colspan="8" class="empty">Aucun produit. Importe un CSV pour commencer.</td></tr>'

    pagination = _pagination("/products", "page", current_page,
                             total_items, page_size)
    body = f"""
    <div class="sub">Un produit importé crée automatiquement un brouillon. Un produit dont le prix calculé est bloqué reste en brouillon « failed ».</div>
    <div class="card"><table>
      <thead><tr><th>Produit</th><th>Fournisseur</th><th>Coût livré</th><th>Prix</th>
      <th>Ratio</th><th>Statut</th><th>Brouillon</th><th></th></tr></thead>
      <tbody>{rows}</tbody></table>{pagination}</div>
    <div class="card"><div class="row">
      <a href="/export/shopify.csv"><button class="ghost">Exporter Shopify CSV</button></a>
    </div></div>
    """
    return layout("/products", "Produits & brouillons", body, msg, err)


# ---------------------------------------------------------------- tarification

def pricing_page(rules: list, sim: dict | None, msg="", err="") -> str:
    rows = ""
    for r in rules:
        rows += f"""<tr>
          <td class="mono">#{r['id']}</td><td>{e(r['name'])}</td><td>{e(r['scope'])}</td>
          <td class="mono">{r['margin_pct']*100:.0f} %</td><td class="mono">{money(r['profit_fixed'])}</td>
          <td class="mono">{r['fee_pct']*100:.1f} %</td><td class="mono">{money(r['fee_fixed'])}</td>
          <td class="mono">{e(r['round_mode'])}</td><td class="mono">{r['priority']}</td>
          <td>{badge('active' if r['is_active'] else 'disconnected')}</td></tr>"""
    if not rows:
        rows = '<tr><td colspan="10" class="empty">Aucune règle.</td></tr>'

    sim_html = ""
    if sim:
        cls = "bad" if sim["blocked"] else "ok"
        sim_html = f"""<div class="card"><h2 style="margin-top:0">Résultat</h2>
        <div class="kpis">
          <div class="kpi"><div class="v">{money(sim['price'])}</div><div class="l">Prix de vente</div></div>
          <div class="kpi"><div class="v">{money(sim['profit'])}</div><div class="l">Bénéfice / unité</div></div>
          <div class="kpi"><div class="v">{sim['margin_on_price_pct']:.1f} %</div><div class="l">Marge sur prix</div></div>
          <div class="kpi"><div class="v">×{sim['ratio']:.2f}</div><div class="l">Ratio</div></div>
        </div>
        <div class="sub">Prix brut avant arrondi : {money(sim['price_raw'])} · arrondi : {e(sim['round_mode'])}</div>
        <div class="msg {cls}" style="margin-top:12px">{'BLOQUÉ — ' + e(sim['block_reason']) if sim['blocked'] else 'Publication autorisée'}</div>
        </div>"""

    body = f"""
    <div class="sub">Formule : S = (C + C×M + P) / (1 − F) + K. La règle active de plus petite priorité qui correspond gagne.</div>
    {sim_html}
    <div class="card"><h2 style="margin-top:0">Simulateur</h2>
      <form method="post" action="/pricing/simulate">
        <div class="grid g4">
          <div><label>Coût livré (C)</label><input name="cost" value="20" type="number" step="0.01"></div>
          <div><label>Marge % (M)</label><input name="margin_pct" value="10" type="number" step="0.1"></div>
          <div><label>Profit fixe (P)</label><input name="profit_fixed" value="5" type="number" step="0.01"></div>
          <div><label>Frais % (F)</label><input name="fee_pct" value="15" type="number" step="0.1"></div>
        </div>
        <div class="grid g4" style="margin-top:10px">
          <div><label>Frais fixes (K)</label><input name="fee_fixed" value="0" type="number" step="0.01"></div>
          <div><label>Marge mini %</label><input name="min_margin_pct" value="0" type="number" step="0.1"></div>
          <div><label>Arrondi</label><select name="round_mode">
            {''.join(f'<option value="{m}">{m}</option>' for m in ROUND_MODES)}</select></div>
          <div><label>&nbsp;</label><button>Calculer</button></div>
        </div>
      </form></div>
    <div class="card"><h2 style="margin-top:0">Règles</h2>
      <table><thead><tr><th>#</th><th>Nom</th><th>Portée</th><th>M</th><th>P</th>
      <th>F</th><th>K</th><th>Arrondi</th><th>Prio</th><th>Active</th></tr></thead>
      <tbody>{rows}</tbody></table></div>
    <div class="card"><h2 style="margin-top:0">Ajouter une règle</h2>
      <form method="post" action="/pricing/rules">
        <div class="grid g4">
          <div><label>Nom</label><input name="name" required></div>
          <div><label>Portée</label><select name="scope">
            <option value="global">globale</option><option value="supplier">fournisseur</option>
            <option value="price_band">tranche de coût</option></select></div>
          <div><label>Coût min</label><input name="min_cost" type="number" step="0.01"></div>
          <div><label>Coût max</label><input name="max_cost" type="number" step="0.01"></div>
        </div>
        <div class="grid g4" style="margin-top:10px">
          <div><label>Marge %</label><input name="margin_pct" value="30" type="number" step="0.1"></div>
          <div><label>Profit fixe</label><input name="profit_fixed" value="3" type="number" step="0.01"></div>
          <div><label>Frais %</label><input name="fee_pct" value="2.9" type="number" step="0.1"></div>
          <div><label>Frais fixes</label><input name="fee_fixed" value="0.25" type="number" step="0.01"></div>
        </div>
        <div class="grid g3" style="margin-top:10px">
          <div><label>Marge mini %</label><input name="min_margin_pct" value="25" type="number" step="0.1"></div>
          <div><label>Arrondi</label><select name="round_mode">
            {''.join(f'<option value="{m}">{m}</option>' for m in ROUND_MODES)}</select></div>
          <div><label>Priorité</label><input name="priority" value="100" type="number"></div>
        </div>
        <div style="margin-top:12px"><button>Ajouter</button></div>
      </form></div>
    """
    return layout("/pricing", "Tarification", body, msg, err)


# ---------------------------------------------------------------- erreurs

def errors_page(errors: list, syncs: list) -> str:
    rows = "".join(
        f"<tr><td class='sub'>{e(x['created_at'])}</td><td>{e(x['scope'])}</td><td>{badge(x['severity'])}</td>"
        f"<td class='mono'>{e(x['code'] or '—')}</td><td>{e(x['message'])}</td>"
        f"<td class='sub mono'>{e((x['context_json'] or '')[:120])}</td></tr>" for x in errors
    ) or '<tr><td colspan="6" class="empty">Aucune erreur.</td></tr>'

    srows = "".join(
        f"<tr><td class='sub'>{e(s['created_at'])}</td><td>{e(s['operation'])}</td>"
        f"<td>{badge(s['state'])}</td><td>{e(s['message'] or '')}</td></tr>" for s in syncs
    ) or '<tr><td colspan="4" class="empty">Aucune synchronisation.</td></tr>'

    body = f"""
    <div class="sub">Les secrets sont masqués avant écriture. Fichier complet : data/logs/app.log (rotation 5 × 2 Mo).</div>
    <div class="card"><h2 style="margin-top:0">Erreurs applicatives</h2>
      <table><thead><tr><th>Date</th><th>Portée</th><th>Niveau</th><th>Code</th><th>Message</th><th>Contexte</th></tr></thead>
      <tbody>{rows}</tbody></table></div>
    <div class="card"><h2 style="margin-top:0">Journal de synchronisation</h2>
      <table><thead><tr><th>Date</th><th>Opération</th><th>État</th><th>Message</th></tr></thead>
      <tbody>{srows}</tbody></table></div>
    """
    return layout("/errors", "Erreurs & logs", body)


# ---------------------------------------------------------------- sauvegardes

def backup_page(backups: list, msg="", err="") -> str:
    rows = "".join(
        f'<tr><td class="mono">{e(b["name"])}</td><td>{b["size"]/1024:.0f} Ko</td>'
        f'<td class="sub">{e(b["created_at"])}</td>'
        f'<td><a href="/backup/download/{quote(b["name"])}">télécharger</a></td></tr>'
        for b in backups
    ) or '<tr><td colspan="4" class="empty">Aucune sauvegarde.</td></tr>'

    body = f"""
    <div class="sub">La sauvegarde contient la base et la clé de chiffrement. Traite l'archive comme un secret.</div>
    <div class="card"><div class="row">
      <form method="post" action="/backup/create"><button>Créer une sauvegarde</button></form>
      <form method="post" action="/backup/restore" enctype="multipart/form-data" class="row"
            onsubmit="return confirm('Restaurer cette sauvegarde ? La base actuelle sera remplacée (une sauvegarde de sécurité est créée).')">
        <input type="file" name="file" accept=".zip" required>
        <button class="danger">Restaurer</button>
      </form>
    </div></div>
    <div class="card"><table>
      <thead><tr><th>Fichier</th><th>Taille</th><th>Date</th><th></th></tr></thead>
      <tbody>{rows}</tbody></table></div>
    """
    return layout("/backup", "Sauvegardes", body, msg, err)


# ---------------------------------------------------------------- surveillance
def monitoring_page(suppliers: list, rows: list, sched: dict,
                    msg: str = "", err: str = "") -> str:
    cards = ""
    for s in suppliers:
        last = s["last_checked_at"] or "jamais"
        error = (f'<div class="sub" style="color:var(--bad)">{e(s["last_error"])}</div>'
                 if s.get("last_error") else "")
        checked = lambda value: " checked" if value else ""
        cards += f"""<div class="card">
          <div class="row" style="justify-content:space-between;align-items:flex-start">
            <div><strong>{e(s['name'])}</strong>
              <div class="sub">dernier contrôle : {e(last)} · {badge(s['status'])}</div>{error}</div>
            <form method="post" action="/monitoring/check/{s['id']}">
              <button>Vérifier maintenant</button></form>
          </div>
          <form method="post" action="/monitoring/settings/{s['id']}">
            <div class="grid g4" style="margin-top:12px">
              <div><label>Intervalle (minutes)</label>
                <input name="interval_minutes" type="number" min="5"
                       value="{int(s['interval_minutes'])}"></div>
              <div><label>Seuil d'alerte prix (%)</label>
                <input name="price_alert_pct" type="number" step="0.1"
                       value="{float(s['price_alert_pct']):g}"></div>
              <div><label>Seuil stock faible</label>
                <input name="low_stock_threshold" type="number" min="0"
                       value="{int(s['low_stock_threshold'])}"></div>
              <div><label>Activation</label>
                <label class="sub" style="text-transform:none">
                  <input type="checkbox" name="enabled" style="width:auto"{checked(s['enabled'])}>
                  surveiller ce fournisseur</label></div>
            </div>
            <div class="grid g4" style="margin-top:8px">
              <label class="sub" style="text-transform:none">
                <input type="checkbox" name="price_enabled" style="width:auto"{checked(s['price_enabled'])}>
                prix</label>
              <label class="sub" style="text-transform:none">
                <input type="checkbox" name="stock_enabled" style="width:auto"{checked(s['stock_enabled'])}>
                stocks</label>
              <div></div>
              <div><button class="ghost">Enregistrer</button></div>
            </div>
          </form>
        </div>"""

    body_rows = ""
    for r in rows:
        stock = "—" if r["stock"] is None else r["stock"]
        price = r["product_price"] if r["product_price"] is not None else "—"
        body_rows += f"""<tr>
          <td><strong>{e(r['product_title'] or r['title'])}</strong>
            <div class="sub mono">{e(r['external_id'])}</div></td>
          <td>{e(r['supplier_name'])}</td>
          <td class="mono">{money(float(r['cost'] or 0) + float(r['shipping_cost'] or 0))}</td>
          <td class="mono">{e(price) if r['product_price'] is None else money(price)}</td>
          <td class="mono">{e(stock)}</td>
          <td class="sub">{e(r['last_checked_at'] or 'jamais')}</td>
          <td>{badge('error' if r['stock'] is not None and r['stock'] <= 0 else 'available')}</td>
        </tr>"""
    if not body_rows:
        body_rows = '<tr><td colspan="7" class="empty">Aucun produit fournisseur.</td></tr>'

    sched_txt = ("actif" if sched.get("running") else "arrêté")
    body = f"""
    <div class="sub">Boucle 1 (3–6 h par défaut). Un échec de lecture n'est jamais
      interprété comme une rupture de stock. Ordonnanceur : {e(sched_txt)}
      {('· dernier tick ' + e(sched.get('last_tick'))) if sched.get('last_tick') else ''}.</div>
    {cards}
    <div class="card"><h2 style="margin-top:0">Produits suivis</h2>
      <table><thead><tr><th>Produit fournisseur</th><th>Fournisseur</th><th>Coût livré</th>
      <th>Prix de vente</th><th>Stock</th><th>Dernier contrôle</th><th>État</th></tr></thead>
      <tbody>{body_rows}</tbody></table></div>
    """
    return layout("/monitoring", "Surveillance fournisseurs", body, msg, err)


# ---------------------------------------------------------------- synchronisation
def _drift_badges(listing) -> str:
    try:
        drift = json.loads(listing["drift"] or "{}")
    except ValueError:
        drift = {}
    tags = []
    if drift.get("price"):
        tags.append('<span class="badge warn">prix</span>')
    if drift.get("stock"):
        tags.append('<span class="badge warn">stock</span>')
    if drift.get("manual_change") or listing["manual_override"]:
        tags.append('<span class="badge bad">manuel</span>')
    if drift.get("missing"):
        tags.append('<span class="badge bad">absente</span>')
    return " ".join(tags) or '<span class="badge ok">aligné</span>'


def sync_page(stores: list, listings: list, logs: list, products: list,
              sched: dict, msg: str = "", err: str = "", *,
              listing_page: int = 1, listing_total: int | None = None,
              listing_page_size: int = 50, product_q: str = "") -> str:
    listing_total = len(listings) if listing_total is None else listing_total
    cards = ""
    for s in stores:
        checked = lambda value: " checked" if value else ""
        cards += f"""<div class="card">
          <div class="row" style="justify-content:space-between;align-items:flex-start">
            <div><strong>{e(s['name'])}</strong>
              <div class="sub">{e(s['channel'])} · {badge(s['status'])} ·
                dernier sync : {e(s['last_sync_at'] or 'jamais')}</div></div>
            <div class="row">
              <form method="post" action="/sync/{s['id']}/pull"><button class="ghost">Lire la boutique</button></form>
              <form method="post" action="/sync/{s['id']}/push"><button>Pousser</button></form>
              <form method="post" action="/sync/{s['id']}/simulate"><button class="ghost">Simuler</button></form>
              <form method="post" action="/sync/{s['id']}/repair"><button class="ghost">Réparer la connexion</button></form>
            </div>
          </div>
          <form method="post" action="/sync/settings/{s['id']}">
            <div class="grid g4" style="margin-top:12px">
              <div><label>Intervalle (minutes)</label>
                <input name="interval_minutes" type="number" min="5"
                       value="{int(s['interval_minutes'])}"></div>
              <div><label>Mode</label>
                <label class="sub" style="text-transform:none">
                  <input type="checkbox" name="simulation" style="width:auto"{checked(s['simulation'])}>
                  simulation (aucune écriture)</label></div>
              <div><label>Application auto</label>
                <label class="sub" style="text-transform:none">
                  <input type="checkbox" name="auto_apply" style="width:auto"{checked(s['auto_apply'])}>
                  pousser après lecture</label></div>
              <div><label>Écraser le manuel</label>
                <label class="sub" style="text-transform:none">
                  <input type="checkbox" name="allow_manual_overwrite" style="width:auto"{checked(s['allow_manual_overwrite'])}>
                  autoriser</label></div>
            </div>
            <div class="grid g4" style="margin-top:8px">
              <label class="sub" style="text-transform:none">
                <input type="checkbox" name="enabled" style="width:auto"{checked(s['enabled'])}> active</label>
              <label class="sub" style="text-transform:none">
                <input type="checkbox" name="pull_enabled" style="width:auto"{checked(s['pull_enabled'])}> lecture</label>
              <label class="sub" style="text-transform:none">
                <input type="checkbox" name="push_prices" style="width:auto"{checked(s['push_prices'])}> prix</label>
              <label class="sub" style="text-transform:none">
                <input type="checkbox" name="push_stock" style="width:auto"{checked(s['push_stock'])}> stock</label>
            </div>
            <div style="margin-top:10px"><button class="ghost">Enregistrer</button></div>
          </form>
        </div>"""

    options = "".join(
        f'<option value="{p["id"]}">{e(p["title"][:60])}</option>' for p in products
    ) or '<option value="">— aucun produit —</option>'
    store_options = "".join(
        f'<option value="{s["id"]}">{e(s["name"])}</option>' for s in stores
    )

    rows = ""
    for l in listings:
        rows += f"""<tr>
          <td><strong>{e(l['title'][:70])}</strong>
            <div class="sub">{e(l['store_name'])} · #{e(l['external_listing_id'] or '—')}</div></td>
          <td class="mono">{money(l['local_price'])}</td>
          <td class="mono">{money(l['remote_price']) if l['remote_price'] is not None else '—'}</td>
          <td class="mono">{e(l['local_stock'])}</td>
          <td class="mono">{e(l['remote_stock']) if l['remote_stock'] is not None else '—'}</td>
          <td>{_drift_badges(l)}</td>
          <td class="sub">{e(l['last_sync_at'] or 'jamais')}</td>
        </tr>"""
    if not rows:
        rows = '<tr><td colspan="7" class="empty">Aucune annonce liée.</td></tr>'
    listing_pagination = _pagination(
        "/sync", "listing_page", listing_page, listing_total,
        listing_page_size,
        "&product_q=" + quote(product_q, safe="") if product_q else "")

    log_rows = "".join(
        f"<tr><td class='sub'>{e(x['created_at'])}</td><td>{e(x['operation'])}</td>"
        f"<td>{badge(x['state'])}</td><td>{e(x['items_count'])}</td>"
        f"<td class='sub'>{e((x['message'] or '')[:100])}</td></tr>" for x in logs
    ) or '<tr><td colspan="5" class="empty">Aucune synchronisation.</td></tr>'

    sched_txt = "actif" if sched.get("running") else "arrêté"
    body = f"""
    <div class="sub">Boucle 2 (15–60 min). Trois opérations distinctes : lire, pousser,
      réparer. La simulation est le mode par défaut d'une nouvelle boutique.
      Ordonnanceur : {e(sched_txt)}.</div>
    {cards}
    <div class="card"><h2 style="margin-top:0">Lier une annonce existante</h2>
      <form method="get" action="/sync" class="row" style="margin-bottom:12px">
        <input type="search" name="product_q" value="{e(product_q)}"
               placeholder="Filtrer les produits par titre">
        <button class="ghost">Rechercher</button>
      </form>
      <form method="post" action="/sync/link">
        <div class="grid g4">
          <div><label>Produit local</label><select name="product_id">{options}</select></div>
          <div><label>Boutique</label><select name="store_id">{store_options}</select></div>
          <div><label>ID produit boutique</label><input name="external_listing_id" required placeholder="1234567890"></div>
          <div><label>ID variante boutique</label><input name="external_variant_id" required placeholder="9876543210"></div>
        </div>
        <div style="margin-top:10px"><button class="ghost">Lier</button></div>
      </form></div>
    <div class="card"><h2 style="margin-top:0">Écarts local / boutique</h2>
      <table><thead><tr><th>Annonce</th><th>Prix local</th><th>Prix boutique</th>
      <th>Stock local</th><th>Stock boutique</th><th>Écart</th><th>Dernier sync</th></tr></thead>
      <tbody>{rows}</tbody></table>{listing_pagination}</div>
    <div class="card"><h2 style="margin-top:0">Historique d'envoi</h2>
      <table><thead><tr><th>Date</th><th>Opération</th><th>État</th><th>Éléments</th>
      <th>Message</th></tr></thead><tbody>{log_rows}</tbody></table></div>
    """
    return layout("/sync", "Synchronisation boutiques", body, msg, err)


# ---------------------------------------------------------------- tâches
def tasks_page(task_rows: list, runs: list, stats: dict, sched: dict,
               schedules: list, msg: str = "", err: str = "") -> str:
    kpis = "".join(
        f'<div class="kpi"><div class="v">{e(v)}</div><div class="l">{e(label)}</div></div>'
        for label, v in (
            ("En file", stats["queued"]), ("En cours", stats["running"]),
            ("Terminées", stats["done"]), ("Échecs 24 h", stats["failed_24h"]),
        )
    )
    rows = ""
    for t in task_rows:
        result_status = t["result_status"]
        result_badge = ("" if not result_status or result_status == t["state"]
                        else badge(result_status))
        rows += f"""<tr>
          <td class="mono">#{t['id']}</td><td>{e(t['kind'])}</td>
          <td class="sub">{e(t['target_type'] or '')} {e(t['target_id'] or '')}</td>
          <td>{badge(t['state'])}{result_badge}</td><td class="mono">{t['priority']}</td>
          <td class="mono">{t['attempts']}/{e((t['payload'] or '').count('max_attempts') and 3 or 3)}</td>
          <td class="sub">{e(t['run_after'] or '')}</td>
          <td class="sub">{e((t['last_error'] or '')[:80])}</td>
          <td><div class="row">
            <form method="post" action="/tasks/{t['id']}/run"><button class="ghost">Exécuter</button></form>
            <form method="post" action="/tasks/{t['id']}/cancel"><button class="danger">Annuler</button></form>
          </div></td></tr>"""
    if not rows:
        rows = '<tr><td colspan="9" class="empty">Aucune tâche.</td></tr>'

    run_rows = "".join(
        f"<tr><td class='sub'>{e(r['created_at'])}</td><td>{e(r['kind'])}</td>"
        f"<td>{badge(r['state'])}"
        f"{badge(r['result_status']) if r['result_status'] and r['result_status'] != r['state'] else ''}"
        f"</td><td class='mono'>{e(r['duration_ms'])} ms</td>"
        f"<td class='sub'>{e((r['message'] or '')[:120])}</td></tr>" for r in runs
    ) or '<tr><td colspan="5" class="empty">Aucune exécution.</td></tr>'

    schedule_rows = "".join(
        f"""<form class="row" method="post" action="/tasks/schedules/{e(s['kind'])}">
          <strong>{e(s['kind'])}</strong>
          <label>Intervalle (minutes)
            <input name="interval_minutes" type="number" min="1" max="10080"
                   value="{int(s['interval_minutes'])}"></label>
          <span class="sub">Prochaine : {e(s['next_run_at'])}</span>
          <button class="ghost">Enregistrer</button>
        </form>""" for s in schedules
    )
    sched_txt = "actif" if sched.get("running") else "arrêté"
    body = f"""
    <div class="sub">Ordonnanceur {e(sched_txt)}
      {('· dernier tick ' + e(sched.get('last_tick'))) if sched.get('last_tick') else ''}
      · une seule tâche exécutée à la fois · reprise automatique après interruption.</div>
    <div class="kpis">{kpis}</div>
    <div class="card"><div class="row">
      <form method="post" action="/tasks/run-pending"><button>Exécuter la file</button></form>
      <form method="post" action="/tasks/plan"><button class="ghost">Planifier maintenant</button></form>
    </div></div>
    <div class="card"><h2 style="margin-top:0">Intervalles Trending</h2>
      {schedule_rows}</div>
    <div class="card"><table>
      <thead><tr><th>#</th><th>Type</th><th>Cible</th><th>État</th><th>Prio</th>
      <th>Tentatives</th><th>Planifiée</th><th>Erreur</th><th></th></tr></thead>
      <tbody>{rows}</tbody></table></div>
    <div class="card"><h2 style="margin-top:0">Historique d'exécution</h2>
      <table><thead><tr><th>Date</th><th>Type</th><th>État</th><th>Durée</th>
      <th>Message</th></tr></thead><tbody>{run_rows}</tbody></table></div>
    """
    return layout("/tasks", "Tâches planifiées", body, msg, err)


# ---------------------------------------------------------------- notifications
def notifications_page(items: list, groups: list, stats: dict, filters: dict,
                       msg: str = "", err: str = "") -> str:
    group_rows = "".join(
        f"<tr><td>{e(g['group'])}</td><td class='mono'>{g['total']}</td>"
        f"<td class='sub'>{e(', '.join(f'{k} : {v}' for k, v in g['severities'].items()))}</td></tr>"
        for g in groups
    ) or '<tr><td colspan="3" class="empty">Aucune alerte non lue.</td></tr>'

    rows = ""
    for n in items:
        read = "" if n["is_read"] else ' style="background:#141b28"'
        action = ("" if n["is_read"] else
                  f'''<form method="post" action="/notifications/{n['id']}/read">
                        <button class="ghost">Marquer lu</button></form>''')
        rows += f"""<tr{read}>
          <td>{badge(n['severity'])}</td>
          <td><strong>{e(n['title'])}</strong>
            <div class="sub">{e(n['body'] or '')}</div></td>
          <td class="sub">{e(n['kind'])}</td>
          <td class="sub">{e(n['created_at'])}</td>
          <td>{action}</td></tr>"""
    if not rows:
        rows = '<tr><td colspan="5" class="empty">Aucune notification.</td></tr>'

    def link(label, query):
        return f'<a href="/notifications{query}">{label}</a>'

    body = f"""
    <div class="row" style="margin-bottom:12px">
      {link("Tout", "")} · {link("Non lues", "?unread=1")} ·
      {link("Urgentes", "?severity=critical")} ·
      {link("Attention", "?severity=warning")} ·
      <form method="post" action="/notifications/read-all" style="margin-left:auto">
        <button class="ghost">Tout marquer comme lu</button></form>
    </div>
    <div class="kpis">
      <div class="kpi"><div class="v">{stats['unread']}</div><div class="l">Non lues</div></div>
      <div class="kpi"><div class="v">{stats['critical']}</div><div class="l">Urgentes</div></div>
      <div class="kpi"><div class="v">{stats['total']}</div><div class="l">Total</div></div>
      <div class="kpi"><div class="v">{len(groups)}</div><div class="l">Groupes actifs</div></div>
    </div>
    <div class="card"><h2 style="margin-top:0">Alertes groupées</h2>
      <table><thead><tr><th>Groupe</th><th>Non lues</th><th>Détail</th></tr></thead>
      <tbody>{group_rows}</tbody></table></div>
    <div class="card"><table>
      <thead><tr><th>Niveau</th><th>Alerte</th><th>Type</th><th>Date</th><th></th></tr></thead>
      <tbody>{rows}</tbody></table></div>
    """
    return layout("/notifications", "Notifications", body, msg, err)


# ---------------------------------------------------------------- commandes
ORDER_STATUS_LABEL = {
    "pending": "À traiter",
    "ordered": "En commande",
    "shipped": "Expédiée",
    "delivered": "Livrée",
    "cancelled": "Annulée",
    "refunded": "Remboursée",
    "error": "Erreur",
}
SUPPLIER_STATE_LABEL = {
    "draft": "Brouillon",
    "awaiting_validation": "À valider",
    "approved": "Validée",
    "submitted": "Passée",
    "confirmed": "Confirmée",
    "shipped": "Expédiée",
    "delivered": "Livrée",
    "cancelled": "Annulée",
    "failed": "Échec",
}


def _order_status_label(status: str) -> str:
    return ORDER_STATUS_LABEL.get(status, status)


def orders_page(order_rows: list, kpis: dict, stores: list, syncs: list,
                active_filter: str, msg: str = "", err: str = "") -> str:
    kpis_html = "".join(
        f'<div class="kpi"><div class="v">{e(v)}</div><div class="l">{e(label)}</div></div>'
        for label, v in (
            ("Toutes les commandes", kpis["total"]),
            ("À traiter", kpis["to_process"]),
            ("En attente fournisseur", kpis["awaiting_supplier"]),
            ("Expédiées ou terminées", kpis["done"]),
            ("À vérifier", kpis["review"]),
        )
    )

    def tab(label: str, key: str) -> str:
        cls = "active" if active_filter == key else ""
        return f'<a class="{cls}" href="/orders?filter={key}">{e(label)}</a>'

    sync_rows = ""
    for s in syncs:
        sync_rows += f"""<tr>
          <td><strong>{e(s['name'])}</strong>
            <div class="sub">{e(s['channel'])}</div></td>
          <td class="sub">{e(s['last_sync_at'] or 'jamais')}</td>
          <td class="mono">{e(s['interval_minutes'])} min</td>
          <td class="sub">{e(s['last_error'] or '')}</td>
          <td>
            <form method="post" action="/orders/sync/{s['id']}"><button class="ghost">Nouvelles</button></form>
          </td>
          <td>
            <form method="post" action="/orders/sync/{s['id']}/full"><button class="ghost">Historique</button></form>
          </td>
        </tr>"""
    if not sync_rows:
        sync_rows = '<tr><td colspan="6" class="empty">Aucune boutique Shopify.</td></tr>'

    rows = ""
    for o in order_rows:
        review = (f'<span class="badge warn" title="{e(o["review_reason"] or "")}">à vérifier</span>'
                  if o["review_required"] else "")
        rows += f"""<tr>
          <td><a href="/orders/{o['id']}"><strong>{e(o['order_number'] or ('#' + str(o['id'])))}</strong></a>
            <div class="sub">{e(o['item_count'])} produit(s) · {e(o['store_name'])}</div></td>
          <td class="mono">{money(o['total_sale'])}</td>
          <td class="mono">{money(o['total_cost'])}</td>
          <td class="mono">{money(o['profit_estimated'])}</td>
          <td>{badge(o['status'])} <span class="sub">{e(_order_status_label(o['status']))}</span></td>
          <td>{review}</td>
          <td class="sub">{e(o['created_at'])}</td>
          <td><a href="/orders/{o['id']}">Ouvrir</a></td>
        </tr>"""
    if not rows:
        rows = '<tr><td colspan="8" class="empty">Aucune commande importée.</td></tr>'

    body = f"""
    <div class="sub">Commandes importées depuis les boutiques. L'import ne passe
      aucune commande fournisseur et ne paie rien. La validation humaine est obligatoire.</div>
    <div class="kpis">{kpis_html}</div>
    <div class="card"><div class="row" style="margin-bottom:8px">
      {tab("Toutes", "all")} {tab("À traiter", "to_process")}
      {tab("À vérifier", "review")} {tab("Attente fournisseur", "awaiting_supplier")}
      {tab("Expédiées", "shipped")}
    </div>
    <div class="sub">Synchronisation des commandes</div>
    <table><thead><tr><th>Boutique</th><th>Dernier import</th><th>Intervalle</th>
      <th>Erreur</th><th></th><th></th></tr></thead><tbody>{sync_rows}</tbody></table></div>
    <div class="card"><h2 style="margin-top:0">Commandes récentes</h2>
      <table><thead><tr><th>Commande</th><th>Vente</th><th>Coût</th><th>Bénéfice</th>
      <th>Statut</th><th></th><th>Import</th><th></th></tr></thead>
      <tbody>{rows}</tbody></table></div>
    """
    return layout("/orders", "Commandes", body, msg, err)


def order_detail_page(order: dict, variants: list, msg: str = "", err: str = "") -> str:
    address = order.get("address") or {}
    address_html = "<br>".join(
        e(x) for x in (
            address.get("name") or " ".join(filter(None, [address.get("first_name"),
                                                          address.get("last_name")])),
            address.get("company"),
            address.get("address1"),
            address.get("address2"),
            " ".join(filter(None, [address.get("zip"), address.get("city")])),
            address.get("country"),
            address.get("phone"),
        ) if x
    ) or '<span class="sub">Adresse non disponible</span>'

    review = ""
    if order["review_required"]:
        review = (f'<div class="msg bad" style="margin:10px 0">À vérifier : '
                  f'{e(order["review_reason"] or "")}</div>')

    item_rows = ""
    for it in order["items"]:
        state = (f'<span class="badge warn">{e(it["item_state"])}</span>'
                 if it["item_state"] != "ready" else '<span class="badge ok">associé</span>')
        issue = f'<div class="sub" style="color:var(--bad)">{e(it["issue"] or "")}</div>'
        options = "".join(
            f'<option value="{v["id"]}">{e(v["label"])}</option>' for v in variants
        )
        map_form = f"""<form method="post" action="/order-items/{it['id']}/map" class="row">
            <select name="variant_id" style="min-width:220px">{options}</select>
            <button class="ghost">Associer</button></form>""" if it["item_state"] != "ready" else ""
        item_rows += f"""<tr>
          <td><strong>{e(it['title'])}</strong>
            <div class="sub">{e(it['variant_title'] or '')} · SKU {e(it['sku'] or '—')}</div>{issue}</td>
          <td class="mono">{e(it['quantity'])}</td>
          <td class="mono">{money(it['sale_price'])}</td>
          <td class="mono">{money(it['cost_price'])}</td>
          <td>{state}</td>
          <td>{map_form}</td>
        </tr>"""
    if not item_rows:
        item_rows = '<tr><td colspan="6" class="empty">Aucun article.</td></tr>'

    so_rows = ""
    for so in order["supplier_orders"]:
        actions = ""
        if so["state"] == "awaiting_validation":
            actions += (f'<form method="post" action="/supplier-orders/{so["id"]}/validate">'
                        f'<button>Valider</button></form>')
        if so["state"] == "approved":
            actions += f"""<form method="post" action="/supplier-orders/{so['id']}/record" class="row">
              <input name="reference" placeholder="référence fournisseur" required style="min-width:160px">
              <input name="amount" type="number" step="0.01" placeholder="montant" style="width:110px">
              <label class="sub" style="text-transform:none"><input type="checkbox" name="simulate"
                style="width:auto" checked> simuler</label>
              <button>Enregistrer</button></form>"""
        if so["state"] == "submitted":
            actions += (f'<form method="post" action="/supplier-orders/{so["id"]}/confirm">'
                        f'<button class="ghost">Confirmer</button></form>')
        if so["state"] in ("draft", "awaiting_validation", "approved"):
            actions += (f'<form method="post" action="/supplier-orders/{so["id"]}/cancel">'
                        f'<button class="danger">Annuler</button></form>')
        so_rows += f"""<tr>
          <td>#{so['id']}</td><td>{e(so['supplier_name'])}</td>
          <td>{badge('warning' if so['state'] == 'awaiting_validation' else so['state'])}
            <span class="sub">{e(SUPPLIER_STATE_LABEL.get(so['state'], so['state']))}</span></td>
          <td class="mono">{money(so['total_cost'])}</td>
          <td class="mono">{e(so['reference'] or '—')}</td>
          <td class="sub">{e(so['error'] or '')}</td>
          <td><div class="row">{actions}</div></td>
        </tr>"""
    if not so_rows:
        so_rows = '<tr><td colspan="7" class="empty">Aucune commande fournisseur préparée.</td></tr>'

    ful_rows = ""
    for f in order["fulfillments"]:
        sync = "déjà synchronisé" if f["shopify_fulfillment_id"] else "non synchronisé"
        action = ("" if f["shopify_fulfillment_id"] else
                  f'<form method="post" action="/fulfillments/{f["id"]}/sync-shopify">'
                  f'<button class="ghost">Envoyer le suivi à Shopify</button></form>')
        ful_rows += f"""<tr>
          <td>#{f['id']}</td><td>{badge(f['state'])}</td>
          <td class="mono">{e(f['tracking_no'] or '—')}</td>
          <td>{e(f['carrier'] or '')}</td>
          <td class="sub">{e(sync)}{(' · ' + e(f['last_error'])) if f['last_error'] else ''}</td>
          <td>{action}</td></tr>"""
    if not ful_rows:
        ful_rows = '<tr><td colspan="6" class="empty">Aucune expédition.</td></tr>'

    tracking_rows = "".join(
        f"<tr><td class='sub'>{e(t['created_at'])}</td><td>{e(t['carrier'] or '')}</td>"
        f"<td class='mono'>{e(t['tracking_no'] or '')}</td><td>{badge('available')} "
        f"{e(t['status'] or '')}</td><td class='sub'>{e(t['location'] or '')}</td></tr>"
        for t in order["tracking"]
    ) or '<tr><td colspan="5" class="empty">Aucun événement de suivi.</td></tr>'

    history_rows = "".join(
        f"<tr><td class='sub'>{e(h['created_at'])}</td><td>{e(h['field'])}</td>"
        f"<td>{e(h['old_value'] or '—')}</td><td>{e(h['new_value'] or '—')}</td>"
        f"<td class='sub'>{e(h['reason'] or '')}</td></tr>"
        for h in order["history"]
    ) or '<tr><td colspan="5" class="empty">Aucun historique.</td></tr>'

    body = f"""
    <div class="row" style="justify-content:space-between;align-items:flex-start">
      <div><h2 style="margin:0">{e(order['order_number'] or ('#' + str(order['id'])))}</h2>
        <div class="sub">{e(order['store_name'])} · importée {e(order['created_at'])}
          · statut {badge(order['status'])} {e(_order_status_label(order['status']))}</div></div>
      <div class="row">
        <form method="post" action="/orders/{order['id']}/prepare">
          <button>Préparer la commande fournisseur</button></form>
        <form method="post" action="/orders/{order['id']}/cancel">
          <button class="danger">Annuler</button></form>
        <form method="post" action="/orders/{order['id']}/refund">
          <button class="danger">Rembourser</button></form>
      </div>
    </div>
    {review}
    <div class="kpis">
      <div class="kpi"><div class="v">{money(order['total_sale'])}</div><div class="l">Vente</div></div>
      <div class="kpi"><div class="v">{money(order['total_cost'])}</div><div class="l">Coût réel estimé</div></div>
      <div class="kpi"><div class="v">{money(order['fees_total'])}</div><div class="l">Frais</div></div>
      <div class="kpi"><div class="v">{money(order['profit_estimated'])}</div><div class="l">Bénéfice estimé</div></div>
    </div>
    <div class="grid g2">
      <div class="card"><h3 style="margin-top:0">Livraison</h3>{address_html}
        <div class="sub" style="margin-top:8px">Données chiffrées localement, jamais journalisées.</div></div>
      <div class="card"><h3 style="margin-top:0">Informations</h3>
        <div class="sub">Paiement : {e(order['financial_status'] or '—')}</div>
        <div class="sub">Expédition boutique : {e(order['fulfillment_status'] or '—')}</div>
        <div class="sub">Annulée : {e(order['cancelled_at'] or 'non')}</div>
        <div class="sub">Remboursé : {money(order['refunded_total'])}</div>
        <div class="sub">Taxes : {money(order.get('total_tax'))}</div>
        <div class="sub">Réductions : {money(order.get('total_discounts'))}</div></div>
    </div>
    <div class="card"><h3 style="margin-top:0">Articles</h3>
      <table><thead><tr><th>Article</th><th>Qté</th><th>Vente</th><th>Coût</th>
      <th>Association</th><th></th></tr></thead><tbody>{item_rows}</tbody></table></div>
    <div class="card"><h3 style="margin-top:0">Commandes fournisseur</h3>
      <table><thead><tr><th>#</th><th>Fournisseur</th><th>Statut</th><th>Coût</th>
      <th>Référence</th><th>Erreur</th><th>Actions</th></tr></thead>
      <tbody>{so_rows}</tbody></table></div>
    <div class="card"><h3 style="margin-top:0">Expéditions et suivi</h3>
      <form method="post" action="/orders/{order['id']}/tracking" class="row">
        <input name="tracking_no" placeholder="numéro de suivi" required>
        <input name="carrier" placeholder="transporteur">
        <input name="location" placeholder="localisation (facultatif)">
        <button class="ghost">Enregistrer le suivi</button>
      </form>
      <table style="margin-top:10px"><thead><tr><th>#</th><th>État</th><th>Suivi</th>
      <th>Transporteur</th><th>Shopify</th><th></th></tr></thead><tbody>{ful_rows}</tbody></table>
      <table style="margin-top:10px"><thead><tr><th>Date</th><th>Transporteur</th>
      <th>Suivi</th><th>Statut</th><th>Lieu</th></tr></thead><tbody>{tracking_rows}</tbody></table>
    </div>
    <div class="card"><h3 style="margin-top:0">Historique</h3>
      <table><thead><tr><th>Date</th><th>Champ</th><th>Avant</th><th>Après</th>
      <th>Motif</th></tr></thead><tbody>{history_rows}</tbody></table></div>
    """
    return layout("/orders", "Commande", body, msg, err)


def finance_page(summary: dict, stores: list, expenses: list,
                 msg: str = "", err: str = "") -> str:
    kpis = "".join(
        f'<div class="kpi"><div class="v">{money(summary[k])}</div><div class="l">{label}</div></div>'
        for k, label in (
            ("revenue", "Chiffre d'affaires"),
            ("profit_net", "Bénéfice net"),
            ("refunds", "Remboursements"),
            ("ads_spend", "Dépenses Ads"),
        )
    )
    store_rows = "".join(
        f"<tr><td>{e(r['name'])}</td><td>{e(r['channel'])}</td>"
        f"<td>{r['orders']}</td><td>{money(r['revenue'])}</td>"
        f"<td>{money(r['profit'])}</td></tr>" for r in stores
    ) or '<tr><td colspan="5" class="empty">Aucune donnée boutique.</td></tr>'
    expense_rows = "".join(
        f"<tr><td>{e(r['occurred_at'])}</td><td>{e(r['kind'])}</td>"
        f"<td>{money(r['amount'])}</td><td>{e(r['notes'] or '—')}</td></tr>"
        for r in expenses
    ) or '<tr><td colspan="4" class="empty">Aucune dépense manuelle.</td></tr>'
    body = f"""
    <div class="sub">Finance locale calculée à partir des commandes et dépenses enregistrées. Aucun taux bancaire ou vente externe n'est inventé.</div>
    <div class="kpis">{kpis}</div>
    <div class="card"><h2 style="margin-top:0">Performance par boutique</h2>
      <table><thead><tr><th>Boutique</th><th>Canal</th><th>Commandes</th><th>CA</th><th>Bénéfice</th></tr></thead><tbody>{store_rows}</tbody></table></div>
    <div class="card"><h2 style="margin-top:0">Dépenses</h2>
      <table><thead><tr><th>Date</th><th>Nature</th><th>Montant</th><th>Note</th></tr></thead><tbody>{expense_rows}</tbody></table></div>
    <div class="card"><h2 style="margin-top:0">Ajouter une dépense</h2>
      <form method="post" action="/finance/expenses" class="grid g4">
        <div><label>Nature</label><select name="kind"><option>ads</option><option>shipping</option><option>software</option><option>taxes</option><option>other</option></select></div>
        <div><label>Montant</label><input name="amount" type="number" step="0.01" required></div>
        <div><label>Boutique ID</label><input name="store_id" type="number" min="1"></div>
        <div><label>Date</label><input name="occurred_at" placeholder="AAAA-MM-JJ"></div>
        <div style="grid-column:1/-1"><label>Note</label><input name="notes"></div>
        <div><button>Enregistrer</button></div>
      </form>
      <div class="row" style="margin-top:12px"><a href="/finance/export.csv"><button type="button" class="ghost">Exporter le journal CSV</button></a></div>
    </div>"""
    return layout("/finance", "Finance", body, msg, err)


def ads_page(stats: dict, records: list, platform: str = "",
             msg: str = "", err: str = "") -> str:
    status = "connecté" if stats["status"] == "available" else "non connecté"
    rows = "".join(
        f"<tr><td>{e(r['platform'])}</td><td>{e(r['product_title'] or '—')}</td>"
        f"<td>{e(r['advertiser'] or '—')}</td><td>{money(r['spend'])}</td>"
        f"<td>{e(r['impressions'] or '—')}</td><td>{e(r['observed_at'] or '—')}</td></tr>"
        for r in records
    ) or '<tr><td colspan="6" class="empty">Aucun import publicitaire.</td></tr>'
    body = f"""
    <div class="sub">Source publicitaire : <strong>{e(status)}</strong>. Les données absentes restent vides.</div>
    <div class="kpis">
      <div class="kpi"><div class="v">{stats['records']}</div><div class="l">Observations</div></div>
      <div class="kpi"><div class="v">{money(stats['spend'])}</div><div class="l">Dépenses importées</div></div>
    </div>
    <div class="card"><h2 style="margin-top:0">Observations Ads</h2>
      <form method="get" action="/ads" class="row"><input name="platform" value="{e(platform)}" placeholder="Plateforme" style="max-width:220px"><button class="ghost">Filtrer</button></form>
      <table style="margin-top:10px"><thead><tr><th>Plateforme</th><th>Produit</th><th>Annonceur</th><th>Dépense</th><th>Impressions</th><th>Observation</th></tr></thead><tbody>{rows}</tbody></table></div>
    <div class="card"><h2 style="margin-top:0">Importer un CSV autorisé</h2>
      <form method="post" action="/ads/import" enctype="multipart/form-data" class="grid g3">
        <div><label>Plateforme</label><input name="platform" required placeholder="meta, tiktok, google"></div>
        <div><label>Fichier CSV</label><input name="file" type="file" accept=".csv,text/csv" required></div>
        <div><button style="margin-top:16px">Importer</button></div>
      </form></div>"""
    return layout("/ads", "Ads Intelligence", body, msg, err)


def assistant_page(question: str = "", answer: str = "", evidence: str = "") -> str:
    evidence_html = ""
    if evidence:
        try:
            items = json.loads(evidence)
            evidence_html = "".join(
                f"<pre class='mono'>{e(json.dumps(item, ensure_ascii=False, indent=2))}</pre>"
                for item in items
            )
        except (json.JSONDecodeError, TypeError):
            evidence_html = ""
    body = f"""
    <div class="sub">Assistant déterministe sur les données locales. Il ne contacte aucun modèle externe et indique les données absentes.</div>
    <div class="card"><form method="post" action="/assistant/ask" class="row">
      <input name="question" value="{e(question)}" placeholder="Ex. quels produits sont les moins rentables ?" required style="flex:1">
      <button>Analyser</button></form></div>
    {('<div class="card"><h2 style="margin-top:0">Réponse</h2>'+e(answer).replace(chr(10),'<br>')+'<h3>Preuves</h3>'+evidence_html+'</div>') if answer else ''}"""
    return layout("/assistant", "Assistant IA", body)


def studio_page(kinds: dict, jobs: list, msg: str = "", err: str = "") -> str:
    options = "".join(f'<option value="{k}">{e(v)}</option>' for k, v in kinds.items())
    rows = "".join(
        f"<tr><td>#{r['id']}</td><td>{e(r['kind'])}</td><td>{e(r['provider'])}</td>"
        f"<td>{badge('simulated' if r['is_simulated'] else 'done')}</td>"
        f"<td class='sub'>{e((r['output_text'] or '')[:180])}</td></tr>"
        for r in jobs
    ) or '<tr><td colspan="5" class="empty">Aucune génération.</td></tr>'
    body = f"""
    <div class="sub">Ollama est optionnel et reste local. Sans Ollama, les réponses utilisent un modèle déterministe marqué comme tel.</div>
    <div class="card"><h2 style="margin-top:0">Nouvelle génération</h2>
      <form method="post" action="/studio/generate" class="grid g2">
        <div><label>Type</label><select name="kind">{options}</select></div>
        <div><label>Langue</label><input name="language" value="fr"></div>
        <div><label>Titre / sujet</label><input name="title" required></div>
        <div><label>Coût connu</label><input name="cost" type="number" step="0.01"></div>
        <div style="grid-column:1/-1"><label>Caractéristiques (une par ligne)</label><textarea name="features" rows="5"></textarea></div>
        <div><label class="row"><input type="checkbox" name="use_ollama" style="width:auto"> utiliser Ollama local</label></div>
        <div><button>Générer</button></div>
      </form></div>
    <div class="card"><h2 style="margin-top:0">Historique</h2>
      <table><thead><tr><th>#</th><th>Type</th><th>Fournisseur</th><th>État</th><th>Aperçu</th></tr></thead><tbody>{rows}</tbody></table></div>"""
    return layout("/studio", "AI Studio", body, msg, err)


def support_page(tickets: list, canned: list, stats: dict, status: str = "",
                 msg: str = "", err: str = "") -> str:
    rows = "".join(
        f"<tr><td>#{r['id']}</td><td><strong>{e(r['subject'])}</strong><div class='sub'>{e(r['customer_name'] or '—')}</div></td>"
        f"<td>{badge(r['status'])}</td><td>{badge(r['priority'])}</td>"
        f"<td><form method='post' action='/support/tickets/{r['id']}/status' class='row'>"
        f"<select name='status' style='max-width:120px'>"
        + "".join(f"<option {'selected' if r['status']==s else ''} value='{s}'>{s}</option>" for s in ("open","pending","waiting","resolved","closed"))
        + f"</select><button class='ghost'>OK</button></form></td>"
        f"<td><form method='post' action='/support/tickets/{r['id']}/messages' class='row'><input name='body' placeholder='Réponse / note' required><input type='hidden' name='direction' value='out'><button>Envoyer</button></form></td></tr>"
        for r in tickets
    ) or '<tr><td colspan="6" class="empty">Aucun ticket.</td></tr>'
    canned_rows = "".join(
        f"<tr><td>{e(r['title'])}</td><td>{e(r['body'][:180])}</td></tr>" for r in canned
    ) or '<tr><td colspan="2" class="empty">Aucune réponse enregistrée.</td></tr>'
    body = f"""
    <div class="kpis"><div class="kpi"><div class="v">{stats['total']}</div><div class="l">Tickets</div></div><div class="kpi"><div class="v">{stats['open']}</div><div class="l">Ouverts</div></div></div>
    <div class="card"><h2 style="margin-top:0">Filtre</h2><form method="get" action="/support" class="row"><select name="status" style="max-width:180px"><option value="">Tous</option>{''.join(f'<option {('selected' if status==s else '')} value="{s}">{s}</option>' for s in ('open','pending','waiting','resolved','closed'))}</select><button class="ghost">Afficher</button></form></div>
    <div class="card"><h2 style="margin-top:0">Tickets</h2><table><thead><tr><th>#</th><th>Sujet</th><th>Statut</th><th>Priorité</th><th>Changer</th><th>Réponse locale</th></tr></thead><tbody>{rows}</tbody></table></div>
    <div class="card"><h2 style="margin-top:0">Nouveau ticket</h2><form method="post" action="/support/tickets" class="grid g3">
      <div><label>Sujet</label><input name="subject" required></div><div><label>Client</label><input name="customer_name"></div><div><label>Priorité</label><select name="priority"><option>normal</option><option>low</option><option>high</option><option>urgent</option></select></div>
      <div><label>Canal</label><input name="channel" placeholder="email, boutique, chat"></div><div><label>Commande ID</label><input name="order_id" type="number" min="1"></div><div><label>Boutique ID</label><input name="store_id" type="number" min="1"></div>
      <div style="grid-column:1/-1"><label>Notes</label><textarea name="notes" rows="4"></textarea></div><div><button>Créer</button></div>
    </form></div>
    <div class="card"><h2 style="margin-top:0">Réponses enregistrées</h2><table><thead><tr><th>Titre</th><th>Aperçu</th></tr></thead><tbody>{canned_rows}</tbody></table></div>"""
    return layout("/support", "Support", body, msg, err)


def automation_page(rules: list, runs: list, publications: list,
                   msg: str = "", err: str = "") -> str:
    rule_rows = "".join(
        f"<tr><td>{e(r['name'])}</td><td>{e(r['trigger_kind'])}</td>"
        f"<td>{badge('ok' if r['enabled'] else 'cancelled')}</td>"
        f"<td><form method='post' action='/automation/rules/{r['id']}/toggle'>"
        f"<label class='row'><input type='checkbox' name='enabled' {'checked' if r['enabled'] else ''} style='width:auto'> actif</label>"
        f"<button class='ghost' style='margin-top:6px'>Appliquer</button></form></td></tr>"
        for r in rules
    ) or '<tr><td colspan="4" class="empty">Aucune règle.</td></tr>'
    run_rows = "".join(
        f"<tr><td>#{r['id']}</td><td>{e(r['rule_id'])}</td><td>{badge(r['state'])}</td><td>{e(r['message'])}</td></tr>"
        for r in runs
    ) or '<tr><td colspan="4" class="empty">Aucune exécution.</td></tr>'
    pub_rows = "".join(
        f"<tr><td>#{r['id']}</td><td>{e(r['title'])}</td><td>{e(r['run_at'])}</td><td>{badge(r['state'])}</td></tr>"
        for r in publications
    ) or '<tr><td colspan="4" class="empty">Aucune publication planifiée.</td></tr>'
    body = f"""
    <div class="sub">Les automatisations sont locales. Les publications restent bloquées tant que l'intégration distante n'est pas validée.</div>
    <div class="card"><h2 style="margin-top:0">Règles</h2><table><thead><tr><th>Nom</th><th>Déclencheur</th><th>État</th><th>Action</th></tr></thead><tbody>{rule_rows}</tbody></table>
      <form method="post" action="/automation/rules" class="grid g4" style="margin-top:14px">
        <div><label>Nom</label><input name="name" required></div><div><label>Déclencheur</label><select name="trigger_kind"><option value="price_change">Variation de prix</option><option value="stock_change">Variation de stock</option></select></div>
        <div><label>Hausse minimum %</label><input name="min_price_increase_pct" type="number" step="0.1"></div><div><label>Titre notification</label><input name="notify_title"></div><div><button>Créer</button></div>
      </form></div>
    <div class="card"><h2 style="margin-top:0">Exécutions</h2><table><thead><tr><th>#</th><th>Règle</th><th>État</th><th>Résultat</th></tr></thead><tbody>{run_rows}</tbody></table></div>
    <div class="card"><h2 style="margin-top:0">Publications programmées</h2><table><thead><tr><th>#</th><th>Produit</th><th>Date</th><th>État</th></tr></thead><tbody>{pub_rows}</tbody></table>
      <form method="post" action="/automation/publications" class="grid g3" style="margin-top:12px"><div><label>Produit ID</label><input name="product_id" type="number" min="1" required></div><div><label>Date locale</label><input name="run_at" required placeholder="AAAA-MM-JJ HH:MM"></div><div><label>Boutique ID</label><input name="store_id" type="number" min="1"></div><div><button>Planifier localement</button></div></form></div>"""
    return layout("/automation", "Automatisations", body, msg, err)


def accounts_page(users: list, audit_rows: list, login_required: bool,
                  msg: str = "", err: str = "") -> str:
    user_rows = "".join(
        f"<tr><td>{e(r['id'])}</td><td><strong>{e(r['email'])}</strong><div class='sub'>{e(r['display_name'])}</div></td>"
        f"<td>{badge(r['role'])}</td><td>{e(r['last_login_at'] or 'jamais')}</td></tr>"
        for r in users
    ) or '<tr><td colspan="4" class="empty">Aucun compte local configuré.</td></tr>'
    audit = "".join(
        f"<tr><td>{e(r['created_at'])}</td><td>{e(r['actor'])}</td>"
        f"<td>{e(r['action'])}</td><td>{e(r['entity_type'] or '—')} #{e(r['entity_id'] or '—')}</td>"
        f"<td>{e(r['detail'] or '')}</td></tr>" for r in audit_rows
    ) or '<tr><td colspan="5" class="empty">Aucune action auditable.</td></tr>'
    body = f"""
    <div class="sub">Mode actuel : {'connexion locale exigée par configuration ou compte configuré' if login_required else 'application locale ouverte sur 127.0.0.1'}.</div>
    <div class="card"><h2 style="margin-top:0">Comptes locaux</h2>
      <table><thead><tr><th>#</th><th>Utilisateur</th><th>Rôle</th><th>Dernière connexion</th></tr></thead><tbody>{user_rows}</tbody></table></div>
    <div class="card"><h2 style="margin-top:0">Créer un compte</h2>
      <form method="post" action="/accounts/users" class="grid g4">
        <div><label>E-mail</label><input name="email" type="email" required></div>
        <div><label>Nom</label><input name="display_name" required></div>
        <div><label>Mot de passe</label><input name="password" type="password" minlength="12" required></div>
        <div><label>Rôle</label><select name="role"><option>owner</option><option>member</option><option>viewer</option></select></div>
        <div><button>Créer</button></div>
      </form></div>
    <div class="card"><h2 style="margin-top:0">Journal d'audit</h2>
      <table><thead><tr><th>Date</th><th>Acteur</th><th>Action</th><th>Entité</th><th>Détail</th></tr></thead><tbody>{audit}</tbody></table></div>"""
    return layout("/accounts", "Comptes", body, msg, err)


def login_page(err: str = "") -> str:
    error = f'<div class="msg bad">{e(err)}</div>' if err else ""
    body = f"""
    <div class="card" style="max-width:420px;margin:12vh auto">
      <div class="brand" style="font-size:18px;margin-bottom:14px">DROP<span>MASTER</span></div>
      {error}
      <form method="post" action="/login" class="grid">
        <div><label>E-mail</label><input name="email" type="email" required autofocus></div>
        <div><label>Mot de passe</label><input name="password" type="password" required></div>
        <div><button>Se connecter</button></div>
      </form>
      <div class="sub" style="margin-top:12px">Accès local réservé. Aucun compte exposé sur le réseau.</div>
    </div>"""
    return f"""<!doctype html><html lang="fr"><head><meta charset="utf-8">
<title>Connexion — DROPMASTER</title><style>{CSS}</style></head><body>{body}</body></html>"""
