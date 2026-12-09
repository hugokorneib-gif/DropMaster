"""DROPMASTER — application FastAPI locale (Sprint 1)."""
from __future__ import annotations

import json
import re
from contextlib import asynccontextmanager
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, File, Form, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__
from . import (
    accounts, ads, assistant, automation, backup, db, finance, fulfillment,
    monitoring, notifications, orders, publishing, scheduler, studio,
    support, sync, tasks, views,
)
from . import research, research_views
from .research import scoring_service, scoring_views
from .research import supplier_repository, supplier_service, supplier_views
from .research import trend_repository, trend_rules, trend_service
from .research import trend_views
from .connectors import get_store_connector, get_supplier_connector
from .errors import log_error
from .export import build_csv
from .importer import auto_map, import_csv, parse_csv
from .pricing import compute_price
from .security import decrypt, encrypt

TEMPLATE_CSV = (
    "external_id;title;cost;shipping;url;rating;reviews;sold;stock;image;currency\n"
    "AE-1005007984738565;Manchons guidon hiver 7,59;;2.50;"
    "https://fr.aliexpress.com/item/1005007984738565.html;4.7;317;317;500;;EUR\n"
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    tasks.recover_interrupted()
    scheduler.start()
    try:
        yield
    finally:
        scheduler.stop()


app = FastAPI(title="DROPMASTER", version=__version__, lifespan=lifespan)


@app.middleware("http")
async def protect_local_mutations(request: Request, call_next):
    if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return await call_next(request)
    if request.headers.get("sec-fetch-site", "").lower() == "cross-site":
        return Response("Cross-site mutation blocked", status_code=403)
    host = request.headers.get("host", "")
    try:
        hostname = urlsplit("//" + host).hostname
    except ValueError:
        hostname = None
    if hostname not in {"127.0.0.1", "localhost", "::1"}:
        return Response("Local host required", status_code=403)
    source = request.headers.get("origin") or request.headers.get("referer")
    if source:
        try:
            parsed = urlsplit(source)
        except ValueError:
            return Response("Invalid mutation origin", status_code=403)
        if (parsed.scheme != request.url.scheme
                or parsed.netloc.casefold() != host.casefold()):
            return Response("Cross-origin mutation blocked", status_code=403)
    if (accounts.auth_required()
            and request.url.path not in {"/login"}
            and not accounts.session_user(
                request.cookies.get("dropmaster_session")
            )):
        return Response("Local login required", status_code=401)
    return await call_next(request)


def redirect(path: str, ok: str = "", err: str = "") -> RedirectResponse:
    params = []
    if ok:
        params.append("ok=" + quote(ok))
    if err:
        params.append("err=" + quote(err))
    url = path + ("?" + "&".join(params) if params else "")
    return RedirectResponse(url, status_code=303)


def page(html: str) -> HTMLResponse:
    return HTMLResponse(html)


# ------------------------------------------------------------------ dashboard
def dashboard_data() -> dict:
    def scalar(sql: str, params: tuple = ()) -> int:
        row = db.one(sql, params)
        return int(row[0]) if row else 0

    def amount(sql: str, params: tuple = ()) -> float:
        row = db.one(sql, params)
        return float(row[0] or 0) if row else 0.0

    products = scalar("SELECT COUNT(*) FROM products WHERE status = 'active'")
    jobs = scalar("SELECT COUNT(*) FROM import_jobs")
    drafts = scalar("SELECT COUNT(*) FROM drafts")
    errors = scalar("SELECT COUNT(*) FROM error_logs WHERE severity IN ('error','critical')")
    revenue = amount("SELECT SUM(total_sale) FROM orders WHERE status NOT IN ('cancelled','refunded')")
    profit = amount(
        "SELECT SUM(COALESCE(profit_actual, profit_estimated, 0)) FROM orders "
        "WHERE status NOT IN ('cancelled','refunded')"
    )
    return {
        "kpis": [
            ("Produits actifs", f"{products}"),
            ("Brouillons", f"{drafts}"),
            ("Imports", f"{jobs}"),
            ("Erreurs", f"{errors}"),
            ("Commandes", f"{orders.order_kpis()['total']}"),
            ("À traiter", f"{orders.order_kpis()['to_process']}"),
            ("Notifications", f'{notifications.unread_count()} non lues'),
            ("Chiffre d'affaires", views.money(revenue)),
            ("Bénéfice estimé", views.money(profit)),
        ],
    }


@app.get("/", response_class=HTMLResponse)
def dashboard():
    alerts = db.query("SELECT * FROM notifications WHERE is_read = 0 ORDER BY created_at DESC LIMIT 5")
    jobs = db.query("SELECT * FROM import_jobs ORDER BY id DESC LIMIT 5")
    errors = db.query("SELECT * FROM error_logs ORDER BY id DESC LIMIT 5")
    return page(views.dashboard(dashboard_data(), alerts, jobs, errors))


@app.get("/api/health")
def health():
    return {"ok": True, "app": "DROPMASTER", "version": __version__,
            "db": str(db.DB_PATH)}


# -------------------------------------------------------- modules 1.0 locaux
@app.get("/finance", response_class=HTMLResponse)
def finance_page(ok: str = "", err: str = ""):
    return page(views.finance_page(finance.summary(), finance.by_store(),
                                   finance.expenses(), ok, err))


@app.post("/finance/expenses")
def finance_expense(kind: str = Form(...), amount: str = Form(...),
                    store_id: int = Form(0), notes: str = Form(""),
                    occurred_at: str = Form("")):
    try:
        value = float(amount.replace(",", "."))
        finance.add_expense(kind, value, store_id=store_id or None,
                            notes=notes, occurred_at=occurred_at or None)
    except (TypeError, ValueError) as exc:
        return redirect("/finance", err=f"Dépense invalide : {exc}")
    return redirect("/finance", ok="Dépense enregistrée.")


@app.get("/finance/export.csv")
def finance_export():
    return Response(
        finance.accounting_csv(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=dropmaster-finance.csv"},
    )


@app.get("/ads", response_class=HTMLResponse)
def ads_page(platform: str = "", ok: str = "", err: str = ""):
    return page(views.ads_page(ads.stats(), ads.list_records(platform or None),
                               platform, ok, err))


@app.post("/ads/import")
async def ads_import(platform: str = Form(...),
                     file: UploadFile = File(...)):
    try:
        content = (await file.read()).decode("utf-8-sig")
        report = ads.import_csv(content, platform, file.filename or "")
    except Exception as exc:
        return redirect("/ads", err=f"Import Ads impossible : {exc}")
    return redirect("/ads", ok=f"{report['created']} ligne(s) Ads importée(s), "
                               f"{report['errors']} erreur(s).")


@app.get("/assistant", response_class=HTMLResponse)
def assistant_page(question: str = "", answer: str = "", evidence: str = ""):
    return page(views.assistant_page(question, answer, evidence))


@app.post("/assistant/ask")
def assistant_ask(question: str = Form(...)):
    result = assistant.answer(question)
    evidence = json.dumps(result["evidence"], ensure_ascii=False)[:4000]
    return page(views.assistant_page(question, result["answer"], evidence))


@app.get("/studio", response_class=HTMLResponse)
def studio_page(kind: str = "", ok: str = "", err: str = ""):
    return page(views.studio_page(studio.KINDS, studio.list_jobs(), ok, err))


@app.post("/studio/generate")
def studio_generate(kind: str = Form(...), title: str = Form(""),
                    cost: str = Form(""), features: str = Form(""),
                    language: str = Form("fr"), use_ollama: str = Form("")):
    try:
        cost_value = float(cost.replace(",", ".")) if cost.strip() else None
        result = studio.generate(kind, {
            "title": title,
            "cost": cost_value,
            "features": [x.strip() for x in features.splitlines() if x.strip()],
            "language": language,
            "use_ollama": bool(use_ollama),
        })
    except Exception as exc:
        return redirect("/studio", err=f"Génération impossible : {exc}")
    provider = "Ollama local" if not result["is_simulated"] else "modèle local déterministe"
    return redirect("/studio", ok=f"Génération #{result['id']} avec {provider}.")


@app.get("/support", response_class=HTMLResponse)
def support_page(status: str = "", ok: str = "", err: str = ""):
    tickets = support.list_tickets(status or None)
    return page(views.support_page(tickets, support.canned(),
                                   support.stats(), status, ok, err))


@app.post("/support/tickets")
def support_ticket(subject: str = Form(...), customer_name: str = Form(""),
                   priority: str = Form("normal"), channel: str = Form(""),
                   notes: str = Form(""), order_id: int = Form(0),
                   store_id: int = Form(0)):
    try:
        support.create_ticket(subject, store_id=store_id or None,
                              order_id=order_id or None, channel=channel,
                              customer_name=customer_name, priority=priority,
                              notes=notes)
    except Exception as exc:
        return redirect("/support", err=f"Ticket impossible : {exc}")
    return redirect("/support", ok="Ticket support créé.")


@app.post("/support/tickets/{ticket_id}/status")
def support_ticket_status(ticket_id: int, status: str = Form(...)):
    try:
        support.set_status(ticket_id, status)
    except Exception as exc:
        return redirect("/support", err=f"Statut impossible : {exc}")
    return redirect("/support", ok="Statut du ticket enregistré.")


@app.post("/support/tickets/{ticket_id}/messages")
def support_ticket_message(ticket_id: int, body: str = Form(...),
                           direction: str = Form("out")):
    try:
        support.add_message(ticket_id, body, direction)
    except Exception as exc:
        return redirect("/support", err=f"Message impossible : {exc}")
    return redirect("/support", ok="Message enregistré.")


@app.get("/automation", response_class=HTMLResponse)
def automation_page(ok: str = "", err: str = ""):
    return page(views.automation_page(automation.list_rules(),
                                      automation.runs(),
                                      publishing.list_jobs(), ok, err))


@app.post("/automation/rules")
def automation_rule(name: str = Form(...), trigger_kind: str = Form(...),
                    min_price_increase_pct: str = Form(""),
                    notify_title: str = Form("")):
    conditions = {}
    if min_price_increase_pct:
        conditions["min_price_increase_pct"] = float(min_price_increase_pct)
    actions = [{"kind": "notify", "title": notify_title or name,
                "severity": "warning"}]
    automation.create_rule(name, trigger_kind, conditions, actions)
    return redirect("/automation", ok="Règle d'automatisation créée.")


@app.post("/automation/rules/{rule_id}/toggle")
def automation_toggle(rule_id: int, enabled: str = Form("")):
    automation.toggle(rule_id, bool(enabled))
    return redirect("/automation", ok="Règle mise à jour.")


@app.post("/automation/publications")
def automation_publication(product_id: int = Form(...),
                           run_at: str = Form(...),
                           store_id: int = Form(0)):
    publishing.schedule(product_id, run_at, store_id or None)
    return redirect("/automation", ok="Publication locale planifiée; aucun envoi distant.")


@app.get("/accounts", response_class=HTMLResponse)
def accounts_page(ok: str = "", err: str = ""):
    audit_rows = db.query(
        "SELECT * FROM audit_log ORDER BY id DESC LIMIT 100"
    )
    return page(views.accounts_page(accounts.list_users(), audit_rows,
                                    accounts.auth_required(), ok, err))


@app.post("/accounts/users")
def accounts_create_user(email: str = Form(...),
                         display_name: str = Form(...),
                         password: str = Form(...),
                         role: str = Form("member")):
    try:
        accounts.create_user(email, display_name, password, role)
        accounts.audit("user.created", actor=email, entity_type="user",
                       detail=f"role={role}")
    except Exception as exc:
        return redirect("/accounts", err=f"Compte impossible : {exc}")
    return redirect("/accounts", ok="Compte local créé.")


@app.get("/login", response_class=HTMLResponse)
def login_page(err: str = ""):
    return page(views.login_page(err))


@app.post("/login")
def login(email: str = Form(...), password: str = Form(...)):
    user = accounts.authenticate(email, password)
    if user is None:
        return redirect("/login", err="Identifiants locaux invalides.")
    token = accounts.issue_session(user["id"])
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        "dropmaster_session",
        token,
        httponly=True,
        samesite="strict",
        secure=False,
        max_age=12 * 60 * 60,
    )
    return response


@app.post("/logout")
def logout():
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie("dropmaster_session")
    return response


# ------------------------------------------------------------------ boutiques
@app.get("/stores", response_class=HTMLResponse)
def stores_list(ok: str = "", err: str = ""):
    stores = db.query("SELECT * FROM stores ORDER BY id DESC")
    return page(views.stores_page(stores, ok, err))


@app.post("/stores")
def stores_create(
    name: str = Form(...),
    channel: str = Form(...),
    domain: str = Form(""),
    currency: str = Form("EUR"),
    token: str = Form(""),
    kind: str = Form("api_token"),
):
    store_id = db.execute(
        """INSERT INTO stores(name, channel, domain, currency, status)
           VALUES (?,?,?,?, 'disconnected')""",
        (name.strip(), channel, domain.strip() or None, currency.strip() or "EUR"),
    )
    if token.strip():
        db.execute(
            """INSERT INTO store_credentials(store_id, kind, secret_enc)
               VALUES (?,?,?)""",
            (store_id, kind, encrypt(token.strip())),
        )
    return redirect("/stores", ok=f"Boutique « {name} » enregistrée (jeton chiffré).")


@app.post("/stores/{store_id}/test")
def stores_test(store_id: int):
    store = db.one("SELECT * FROM stores WHERE id = ?", (store_id,))
    if store is None:
        return redirect("/stores", err="Boutique introuvable.")

    cred_rows = db.query("SELECT * FROM store_credentials WHERE store_id = ?", (store_id,))
    credentials = {r["kind"]: decrypt(r["secret_enc"]) for r in cred_rows}
    if "api_token" in credentials:
        credentials["api_token"] = credentials["api_token"]
    if "oauth_token" in credentials:
        credentials["oauth_token"] = credentials["oauth_token"]
        credentials.setdefault("api_token", credentials["oauth_token"])

    try:
        connector = get_store_connector(dict(store), credentials)
        result = connector.test_connection()
    except Exception as exc:
        log_error("connector", f"test boutique #{store_id}: {exc}", code="STORE_TEST",
                  context={"store_id": store_id, "channel": store["channel"]})
        db.execute("UPDATE stores SET status='error', last_error=? WHERE id=?",
                   (str(exc)[:300], store_id))
        return redirect("/stores", err=f"Test impossible : {exc}")

    status = "connected" if result.ok else "error"
    db.execute("UPDATE stores SET status=?, last_error=? WHERE id=?",
               (status, None if result.ok else result.message[:300], store_id))
    db.execute(
        """INSERT INTO sync_logs(store_id, operation, state, message, created_at)
           VALUES (?, 'test_connection', ?, ?, datetime('now'))""",
        (store_id, "ok" if result.ok else "error", result.message[:500]),
    )
    if result.ok:
        return redirect("/stores", ok=result.message)
    return redirect("/stores", err=result.message)


@app.post("/stores/{store_id}/delete")
def stores_delete(store_id: int):
    db.execute("DELETE FROM stores WHERE id = ?", (store_id,))
    return redirect("/stores", ok="Boutique supprimée.")


# --------------------------------------------------------------- fournisseurs
@app.get("/suppliers", response_class=HTMLResponse)
def suppliers_list(ok: str = "", err: str = ""):
    suppliers = db.query("SELECT * FROM suppliers ORDER BY id DESC")
    return page(views.suppliers_page(suppliers, ok, err))


@app.post("/suppliers")
def suppliers_create(
    name: str = Form(...),
    slug: str = Form(...),
    connector_type: str = Form(...),
    country: str = Form(""),
    api_key: str = Form(""),
    notes: str = Form(""),
):
    slug = re.sub(r"[^a-z0-9_]+", "_", slug.strip().lower())
    if db.one("SELECT 1 FROM suppliers WHERE slug = ?", (slug,)):
        return redirect("/suppliers", err=f"Le slug « {slug} » existe déjà.")
    supplier_id = db.execute(
        """INSERT INTO suppliers(slug, name, connector_type, country, notes)
           VALUES (?,?,?,?,?)""",
        (slug, name.strip(), connector_type, country.strip() or None, notes.strip() or None),
    )
    if api_key.strip():
        db.execute(
            "INSERT INTO supplier_credentials(supplier_id, secret_enc) VALUES (?,?)",
            (supplier_id, encrypt(api_key.strip())),
        )
    return redirect("/suppliers", ok=f"Fournisseur « {name} » ajouté.")


@app.post("/suppliers/{supplier_id}/delete")
def suppliers_delete(supplier_id: int):
    used = db.one("SELECT COUNT(*) FROM products WHERE primary_supplier_id = ?", (supplier_id,))
    if used and used[0]:
        return redirect("/suppliers", err="Impossible : des produits sont liés à ce fournisseur.")
    db.execute("DELETE FROM suppliers WHERE id = ?", (supplier_id,))
    return redirect("/suppliers", ok="Fournisseur supprimé.")


# --------------------------------------------------------------------- import
@app.get("/import", response_class=HTMLResponse)
def import_list(ok: str = "", err: str = ""):
    suppliers = db.query("SELECT * FROM suppliers ORDER BY name")
    jobs = db.query("SELECT * FROM import_jobs ORDER BY id DESC LIMIT 50")
    hint = json.dumps(auto_map(list(TEMPLATE_CSV.splitlines()[0].split(";"))),
                     ensure_ascii=False)
    return page(views.import_page(suppliers, jobs, hint, ok, err))


@app.get("/import/template.csv")
def import_template():
    return Response(
        TEMPLATE_CSV.encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=dropmaster-template.csv"},
    )


@app.post("/import")
async def import_post(
    supplier_id: int = Form(...),
    file: UploadFile = File(...),
    mapping: str = Form(""),
):
    data = await file.read()
    if not data:
        return redirect("/import", err="Fichier vide.")
    mapping_dict = None
    if mapping.strip():
        try:
            mapping_dict = json.loads(mapping)
            if not isinstance(mapping_dict, dict):
                raise ValueError("le mapping doit être un objet JSON")
        except ValueError as exc:
            return redirect("/import", err=f"Mapping JSON invalide : {exc}")
    try:
        summary = import_csv(supplier_id, file.filename or "import.csv", data, mapping_dict)
    except Exception as exc:
        log_error("import", f"échec import {file.filename}: {exc}", code="IMPORT_FAIL",
                  context={"supplier_id": supplier_id})
        return redirect("/import", err=f"Import échoué : {exc}")
    return redirect(
        f"/import/{summary.job_id}",
        ok=(f"{summary.created} créé(s), {summary.updated} mis à jour, "
            f"{summary.skipped} doublon(s), {summary.errors} erreur(s)."),
    )


@app.get("/import/{job_id}", response_class=HTMLResponse)
def import_detail(job_id: int):
    job = db.one("SELECT * FROM import_jobs WHERE id = ?", (job_id,))
    if job is None:
        return page(views.layout("/import", "Import introuvable",
                                '<div class="card">Ce job n\'existe pas.</div>'))
    rows = db.query("SELECT * FROM import_rows WHERE job_id = ? ORDER BY id", (job_id,))
    return page(views.import_detail(job, rows))


TEMPLATE_RESEARCH_CSV = (
    "title;url;external_id;cost;suggested_price;currency;category;niche;"
    "image_url;stock;sold;rating;reviews;description\n"
    "Manchons guidon hiver;https://boutique.example/produit;SKU-100;7.59;19.99;"
    "EUR;Accessoires moto;Hiver;https://boutique.example/img.jpg;500;317;4.7;317;"
    "Manchons protecteurs pour guidon\n"
)


# ------------------------------------------------------------------- recherche
@app.get("/research", response_class=HTMLResponse)
def research_home(ok: str = "", err: str = ""):
    return page(research_views.research_overview(
        research.list_products(limit=25), research.stats(),
        research.sources(), research.imports(limit=10), ok, err))


@app.get("/research/finder", response_class=HTMLResponse)
def research_finder(q: str = "", status: str = "", source: str = "",
                    missing: int = 0, ok: str = "", err: str = ""):
    products = research.list_products(
        q=q, status=status, source_key=source, missing=bool(missing))
    filters = {"q": q, "status": status, "source": source, "missing": missing}
    return page(research_views.research_finder_page(
        products, research.sources(), filters, research.stats(), ok, err))


@app.get("/research/import", response_class=HTMLResponse)
def research_import_form(ok: str = "", err: str = ""):
    return page(research_views.research_import_page(
        research.sources(), research.imports(), ok, err))


@app.get("/research/import/{import_id}", response_class=HTMLResponse)
def research_import_detail(import_id: int):
    meta, rows = research.import_detail(import_id)
    if meta is None:
        return page(views.layout("/research", "Import introuvable",
                                '<div class="card">Cet import n\'existe pas.</div>'))
    return page(research_views.research_import_detail_page(meta, rows))


@app.get("/research/template.csv")
def research_template():
    return Response(
        TEMPLATE_RESEARCH_CSV,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=recherche_modele.csv"},
    )


@app.post("/research/manual")
def research_manual(
    title: str = Form(...),
    url: str = Form(""),
    external_id: str = Form(""),
    cost: str = Form(""),
    price: str = Form(""),
    currency: str = Form(""),
    category: str = Form(""),
    niche: str = Form(""),
    image_url: str = Form(""),
    stock: str = Form(""),
    sold: str = Form(""),
    rating: str = Form(""),
    reviews: str = Form(""),
    description: str = Form(""),
    notes: str = Form(""),
):
    values = {
        "title": title, "url": url, "external_id": external_id,
        "cost": cost or None, "price": price or None,
        "currency": currency, "category": category, "niche": niche,
        "image_url": image_url, "stock": stock or None,
        "sold": sold or None, "rating": rating or None,
        "reviews": reviews or None, "description": description, "notes": notes,
    }
    try:
        report = research.import_manual(values)
    except Exception as exc:
        log_error("research", f"saisie manuelle: {exc}", code="RESEARCH_MANUAL")
        return redirect("/research/import", err=f"Ajout impossible : {exc}")
    target = (f"/research/{report.research_ids[0]}" if report.research_ids
              else "/research")
    suffix = " (doublon rattaché à la fiche existante)" if report.updated else ""
    return redirect(target, ok=f"Produit ajouté{suffix}.")


@app.post("/research/import/csv")
async def research_import_csv(file: UploadFile = File(...),
                              source_key: str = Form("csv"),
                              mapping: str = Form("")):
    mapping_dict = None
    if mapping.strip():
        try:
            mapping_dict = json.loads(mapping)
            if not isinstance(mapping_dict, dict):
                raise ValueError("le mapping doit être un objet JSON")
        except ValueError as exc:
            return redirect("/research/import", err=f"Mapping JSON invalide : {exc}")
    try:
        data = await file.read()
        report = research.import_csv(
            file.filename or "recherche.csv", data, mapping_dict,
            source_key=source_key or "csv")
    except Exception as exc:
        log_error("research", f"import CSV recherche: {exc}",
                  code="RESEARCH_CSV")
        return redirect("/research/import", err=f"Import impossible : {exc}")
    return redirect(
        f"/research/import/{report.import_id}",
        ok=(f"{report.created} créé(s), {report.updated} doublon(s) rattaché(s), "
            f"{report.skipped} doublon(s) ignoré(s), {report.errors} erreur(s)."))


@app.post("/research/import/url")
def research_import_url(url: str = Form(...)):
    try:
        report = research.import_url(url)
    except Exception as exc:
        log_error("research", f"import URL: {exc}", code="RESEARCH_URL")
        return redirect("/research/import", err=f"Import URL impossible : {exc}")
    target = (f"/research/{report.research_ids[0]}" if report.research_ids
              else "/research")
    return redirect(target, ok="Page lue et importée avec provenance.")


def _float_or_none(value) -> float | None:
    text = (value or "").strip().replace(",", ".")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


@app.get("/research/scoring", response_class=HTMLResponse)
def research_scoring(q: str = "", min_score: str = "", max_score: str = "",
                     min_confidence: str = "", stale: int = 0,
                     insufficient: int = 0, ok: str = "", err: str = ""):
    confidence = _float_or_none(min_confidence)
    if confidence is not None and confidence > 1:
        confidence = confidence / 100
    items = scoring_service.find(
        q=q, min_score=_float_or_none(min_score),
        max_score=_float_or_none(max_score), min_confidence=confidence,
        stale=bool(stale), insufficient=bool(insufficient))
    filters = {"q": q, "min_score": min_score, "max_score": max_score,
               "min_confidence": confidence, "stale": stale,
               "insufficient": insufficient}
    return page(scoring_views.scoring_page(
        items, scoring_service.stats(), filters,
        scoring_service.versions(), ok, err))


@app.post("/research/scoring/run")
def research_scoring_run(mode: str = Form("all")):
    if mode not in ("all", "unscored", "stale"):
        mode = "all"
    report = scoring_service.score_all(mode=mode)
    message = (f"Scoring : {report['scored']} produit(s) évalué(s), "
               f"{report['saved']} historique(s), "
               f"{report['insufficient']} couverture insuffisante, "
               f"{report['stale']} obsolète(s), {report['errors']} erreur(s).")
    if report["errors"]:
        return redirect("/research/scoring", ok=message,
                        err="; ".join(report["messages"][:3]))
    return redirect("/research/scoring", ok=message)


@app.get("/research/compare", response_class=HTMLResponse)
def research_compare(ids: list[int] = Query(default=[])):
    return page(scoring_views.scoring_compare_page(
        scoring_service.compare(ids[:8])))


# ------------------------------------------------------------------- tendances
@app.get("/research/trending", response_class=HTMLResponse)
def trending_dashboard(q: str = "", category: str = "", niche: str = "",
                      country: str = "", supplier_id: int = 0,
                      min_price: str = "", max_price: str = "",
                      min_score: str = "", max_score: str = "",
                      competition: str = "", classification: str = "",
                      ok: str = "", err: str = ""):
    filters = {
        "q": q, "category": category, "niche": niche, "country": country,
        "supplier_id": supplier_id or None,
        "min_price": _float_or_none(min_price),
        "max_price": _float_or_none(max_price),
        "min_score": _float_or_none(min_score),
        "max_score": _float_or_none(max_score),
        "competition": competition, "classification": classification,
    }
    data = trend_service.dashboard(filters)
    return page(trend_views.trending_dashboard(data, ok, err))


@app.get("/research/trending/categories", response_class=HTMLResponse)
def trending_categories(ok: str = "", err: str = ""):
    return page(trend_views.categories_page(
        trend_service.categories(), ok, err))


@app.get("/research/trending/watchlist", response_class=HTMLResponse)
def trending_watchlist(ok: str = "", err: str = ""):
    return page(trend_views.watchlist_page(
        trend_service.watchlists_data(), ok, err))


@app.get("/research/trending/import", response_class=HTMLResponse)
def trending_import(ok: str = "", err: str = ""):
    return page(trend_views.import_page(
        trend_repository.imports(), trend_repository.sources(), ok, err))


@app.get("/research/trending/{trend_id}", response_class=HTMLResponse)
def trending_detail(trend_id: int, ok: str = "", err: str = ""):
    try:
        data = trend_service.detail(trend_id)
    except trend_service.TrendError as exc:
        return page(views.layout("/research/trending", "Tendance introuvable",
                                 '<div class="card">Cette tendance n\'existe pas.</div>',
                                 err=str(exc)))
    return page(trend_views.trending_detail(data, ok, err))


@app.post("/research/trending/analyse")
def trending_analyse_all():
    report = trend_service.run_all()
    message = (f"{report['analysed']} produit(s) analysé(s), "
               f"{report['created']} snapshot(s), "
               f"{report['errors']} erreur(s).")
    return redirect("/research/trending", ok=message,
                    err="; ".join(report["messages"][:3]) if report["errors"] else "")


@app.post("/research/trending/{trend_id}/analyse")
def trending_analyse_one(trend_id: int):
    try:
        trend_service.analyse(trend_id)
        message = "Analyse recalculée."
    except Exception as exc:
        return redirect(f"/research/trending/{trend_id}",
                        err=f"Analyse impossible : {exc}")
    return redirect(f"/research/trending/{trend_id}", ok=message)


@app.post("/research/trending/import/manual")
def trending_import_manual(
    title: str = Form(...), metric_type: str = Form(...),
    value: str = Form(...), source_key: str = Form("manual"),
    unit: str = Form(""), currency: str = Form(""),
    observed_at: str = Form(""), confidence: str = Form(""),
    category: str = Form(""), niche: str = Form(""),
    country: str = Form(""), external_id: str = Form(""),
):
    values = {
        "title": title, "metric_type": metric_type, "value": value,
        "source_key": source_key, "unit": unit or None,
        "currency": currency or None, "observed_at": observed_at or None,
        "confidence": _float_or_none(confidence),
        "category": category or None, "niche": niche or None,
        "country": country or None, "external_id": external_id or None,
    }
    try:
        report = trend_repository.import_manual(values)
        return redirect(f"/research/trending/import",
                        ok="Observation ajoutée." if report["errors"] == 0
                        else "Observation refusée.")
    except Exception as exc:
        return redirect("/research/trending/import",
                        err=f"Import impossible : {exc}")


@app.post("/research/trending/import/csv")
async def trending_import_csv(file: UploadFile = File(...),
                              source_key: str = Form("csv")):
    try:
        data = await file.read()
        report = trend_repository.import_csv(
            file.filename or "tendances.csv", data,
            default_source=source_key or "csv")
        message = (f"{report['created']} créé(s), {report['updated']} doublon(s), "
                   f"{report['errors']} erreur(s).")
        return redirect("/research/trending/import", ok=message,
                        err="; ".join(report["messages"][:3]) if report["errors"] else "")
    except Exception as exc:
        return redirect("/research/trending/import",
                        err=f"Import CSV impossible : {exc}")


@app.post("/research/trending/watchlist/create")
def trending_watchlist_create(name: str = Form(...),
                              notes: str = Form("")):
    try:
        trend_repository.create_watchlist(name, notes)
        return redirect("/research/trending/watchlist", ok="Liste créée.")
    except Exception as exc:
        return redirect("/research/trending/watchlist",
                        err=f"Liste impossible : {exc}")


@app.post("/research/trending/watchlist/add")
def trending_watchlist_add(watchlist_id: int = Form(...),
                           trend_product_id: int = Form(...),
                           notes: str = Form("")):
    try:
        trend_service.add_to_watchlist(watchlist_id, trend_product_id, notes)
        return redirect("/research/trending/watchlist", ok="Produit suivi.")
    except Exception as exc:
        return redirect("/research/trending/watchlist",
                        err=f"Watchlist impossible : {exc}")


@app.post("/research/trending/watchlist/remove")
def trending_watchlist_remove(item_id: int = Form(...)):
    trend_service.remove_from_watchlist(item_id)
    return redirect("/research/trending/watchlist", ok="Produit retiré.")


@app.post("/research/trending/alerts/{alert_id}/ack")
def trending_alert_ack(alert_id: int):
    trend_service.acknowledge(alert_id)
    return redirect("/research/trending/watchlist", ok="Alerte acquittée.")


@app.post("/research/trending/{trend_id}/convert")
def trending_convert(trend_id: int):
    try:
        result = trend_service.convert(trend_id)
        target = f"/research/{result['research_id']}"
        return redirect(target, ok="Tendance ajoutée à la fiche de recherche.")
    except Exception as exc:
        return redirect(f"/research/trending/{trend_id}",
                        err=f"Conversion impossible : {exc}")


@app.post("/research/trending/{trend_id}/score")
def trending_score(trend_id: int):
    try:
        result = trend_service.analyze_with_scoring(trend_id)
        return redirect(f"/research/{result['research_id']}",
                        ok="Tendance convertie et analysée avec le scoring.")
    except Exception as exc:
        return redirect(f"/research/trending/{trend_id}",
                        err=f"Scoring impossible : {exc}")


@app.post("/research/{research_id}/score")
def research_score_one(research_id: int):
    try:
        result = scoring_service.score_research(research_id)
    except Exception as exc:
        log_error("scoring", f"score recherche #{research_id}: {exc}",
                  code="RESEARCH_SCORE")
        return redirect(f"/research/{research_id}",
                        err=f"Scoring impossible : {exc}")
    if result.get("score") is None:
        message = (f"Score non calculé : couverture "
                   f"{result.get('coverage', 0) * 100:.0f} % "
                   "(seuil 50 %).")
    else:
        message = (f"Score {result['score']:.1f}/100 · "
                   f"couverture {result.get('coverage', 0) * 100:.0f} % · "
                   f"confiance "
                   f"{(result.get('confidence') or 0) * 100:.0f} %.")
    if result.get("status") == "stale":
        message += " Données périmées."
    return redirect(f"/research/{research_id}", ok=message)


@app.post("/research/{research_id}/draft")
def research_make_draft(research_id: int, store_id: str = Form("")):
    try:
        result = research.create_draft(
            research_id, store_id=int(store_id) if store_id else None)
    except Exception as exc:
        log_error("research", f"brouillon recherche #{research_id}: {exc}",
                  code="RESEARCH_DRAFT")
        return redirect(f"/research/{research_id}", err=f"Brouillon impossible : {exc}")
    if result.get("already"):
        return redirect(f"/research/{research_id}",
                        ok="Un brouillon existe déjà pour ce produit.")
    state = "prix bloqué" if result.get("blocked") else "au tarif calculé"
    return redirect(f"/research/{research_id}",
                    ok=(f"Brouillon #{result['draft_id']} créé ({state}), "
                        "aucune publication automatique."))


@app.get("/research/suppliers", response_class=HTMLResponse)
def supplier_finder(q: str = "", url: str = "", external_id: str = "",
                    sku: str = "", gtin: str = "", brand: str = "",
                    category: str = "", features: str = "", supplier_id: int = 0,
                    ok: str = "", err: str = ""):
    filters = {"q": q, "url": url, "external_id": external_id, "sku": sku,
               "gtin": gtin, "brand": brand, "category": category,
               "features": features, "supplier_id": supplier_id or None}
    data = supplier_service.discover(**filters)
    return page(supplier_views.suppliers_home(
        supplier_repository.suppliers(), data, supplier_service.stats(),
        filters, supplier_repository.offer_imports(limit=10),
        supplier_repository.risk_events(limit=15), ok, err))


@app.get("/research/suppliers/compare", response_class=HTMLResponse)
def supplier_compare(research_id: int = 0, ok: str = "", err: str = ""):
    comparison = None
    if research_id:
        try:
            comparison = supplier_service.comparison(research_id)
        except supplier_service.SupplierError as exc:
            err = str(exc)
    return page(supplier_views.compare_page(comparison, ok, err))


@app.get("/research/suppliers/watchlist", response_class=HTMLResponse)
def supplier_watchlist(ok: str = "", err: str = ""):
    return page(supplier_views.watchlist_page(
        supplier_service.watchlist(),
        supplier_repository.risk_events(limit=100),
        supplier_repository.fx_rates(), ok, err))


@app.get("/research/suppliers/offers/{offer_id}", response_class=HTMLResponse)
def supplier_offer_detail(offer_id: int, ok: str = "", err: str = ""):
    data = supplier_service.offer_detail_data(offer_id)
    if data is None:
        return redirect("/research/suppliers", err="Offre fournisseur introuvable.")
    return page(supplier_views.offer_detail_page(data, ok, err))


@app.get("/research/suppliers/{supplier_id}", response_class=HTMLResponse)
def supplier_detail(supplier_id: int, ok: str = "", err: str = ""):
    data = supplier_service.supplier_detail_data(supplier_id)
    if data is None:
        return redirect("/research/suppliers", err="Fournisseur introuvable.")
    return page(supplier_views.supplier_detail_page(data, ok, err))


def _offer_payload(values: dict) -> dict:
    return {key: value for key, value in values.items()
            if value is not None and str(value).strip() != ""}


@app.post("/research/suppliers/offers")
def supplier_offer_create(supplier_id: int = Form(...),
                          external_id: str = Form(...), title: str = Form(...),
                          cost: str = Form(...), currency: str = Form("EUR"),
                          shipping_cost: str = Form(""),
                          mandatory_fees: str = Form(""), sku: str = Form(""),
                          gtin: str = Form(""), brand: str = Form(""),
                          category: str = Form(""), image_url: str = Form(""),
                          url: str = Form(""), stock: str = Form(""),
                          rating: str = Form(""), reviews: str = Form(""),
                          delivery_min: str = Form(""),
                          delivery_max: str = Form(""), moq: str = Form(""),
                          variants: str = Form(""), features: str = Form(""),
                          ship_from: str = Form("")):
    payload = _offer_payload({
        "external_id": external_id, "title": title, "cost": cost,
        "currency": currency, "shipping_cost": shipping_cost,
        "mandatory_fees": mandatory_fees, "sku": sku, "gtin": gtin,
        "brand": brand, "category": category, "image_url": image_url,
        "url": url, "stock": stock, "rating": rating, "reviews": reviews,
        "delivery_min": delivery_min, "delivery_max": delivery_max,
        "moq": moq, "variants": variants, "features": features,
        "ship_from": ship_from,
    })
    try:
        result = supplier_repository.save_offer(
            supplier_id, payload, source_key="manual")
    except Exception as exc:
        log_error("supplier", f"offre manuelle: {exc}", code="SUPPLIER_OFFER")
        return redirect("/research/suppliers", err=f"Offre refusée : {exc}")
    message = ("Offre créée" if result["created"] else "Offre mise à jour")
    message += " avec observation horodatée. Le port vide reste non vérifié."
    return redirect(f"/research/suppliers/offers/{result['offer_id']}", ok=message)


@app.post("/research/suppliers/import")
async def supplier_offer_import(supplier_id: int = Form(...),
                                file: UploadFile = File(...),
                                mapping: str = Form("")):
    data = await file.read()
    parsed_mapping = None
    if mapping.strip():
        try:
            parsed_mapping = json.loads(mapping)
        except json.JSONDecodeError as exc:
            return redirect("/research/suppliers",
                            err=f"Mapping JSON invalide : {exc}")
    try:
        report = supplier_repository.import_offers_csv(
            supplier_id, file.filename or "import.csv", data, parsed_mapping)
    except Exception as exc:
        log_error("supplier", f"import CSV: {exc}", code="SUPPLIER_IMPORT")
        return redirect("/research/suppliers", err=f"Import impossible : {exc}")
    message = (f"Import #{report['import_id']} : {report['created']} créée(s), "
               f"{report['updated']} mise(s) à jour, {report['errors']} erreur(s).")
    if report["errors"]:
        return redirect("/research/suppliers", ok=message,
                        err="; ".join(report["messages"][:3]))
    return redirect("/research/suppliers", ok=message)


@app.post("/research/suppliers/offers/{offer_id}/observe")
def supplier_offer_observe(offer_id: int):
    try:
        supplier_repository.record_offer_observation(offer_id, source_key="manual")
    except Exception as exc:
        return redirect(f"/research/suppliers/offers/{offer_id}",
                        err=f"Observation impossible : {exc}")
    return redirect(f"/research/suppliers/offers/{offer_id}",
                    ok="Observation horodatée enregistrée.")


@app.post("/research/suppliers/offers/{offer_id}/risk-scan")
def supplier_offer_risk_scan(offer_id: int):
    result = supplier_service.scan_offer(offer_id)
    return redirect(f"/research/suppliers/offers/{offer_id}",
                    ok=f"{result['events']} alerte(s) détectée(s).")


@app.post("/research/suppliers/offers/{offer_id}/watch")
def supplier_offer_watch(offer_id: int, research_id: int = Form(0),
                         reason: str = Form("")):
    try:
        supplier_service.watch_offer(offer_id, research_id or None, reason)
    except Exception as exc:
        return redirect("/research/suppliers", err=f"Watchlist : {exc}")
    return redirect("/research/suppliers/watchlist", ok="Offre ajoutée à la watchlist.")


@app.post("/research/suppliers/offers/{offer_id}/unwatch")
def supplier_offer_unwatch(offer_id: int, research_id: int = Form(0)):
    supplier_service.unwatch_offer(offer_id, research_id or None)
    return redirect("/research/suppliers/watchlist", ok="Offre retirée de la watchlist.")


@app.post("/research/suppliers/{supplier_id}/reliability")
def supplier_reliability(supplier_id: int):
    try:
        result = supplier_service.reliability_for(supplier_id)
    except Exception as exc:
        return redirect(f"/research/suppliers/{supplier_id}",
                        err=f"Fiabilité impossible : {exc}")
    if result["score"] is None:
        message = (f"Couverture {result['coverage'] * 100:.0f} % : aucun score "
                   "numérique sous 50 % de critères vérifiés.")
    else:
        message = (f"Fiabilité {result['score']:.1f}/100 · "
                   f"couverture {result['coverage'] * 100:.0f} %.")
    return redirect(f"/research/suppliers/{supplier_id}", ok=message)


@app.post("/research/suppliers/{supplier_id}/risk-scan")
def supplier_risk_scan(supplier_id: int):
    offers = supplier_repository.list_offers(supplier_id=supplier_id, limit=500)
    report = supplier_service.risk_scan(offer_ids=[row["id"] for row in offers])
    return redirect(f"/research/suppliers/{supplier_id}",
                    ok=f"{report['offers']} offre(s) analysée(s), "
                       f"{report['events']} alerte(s).")


@app.post("/research/suppliers/risk-scan")
def supplier_risk_scan_all():
    report = supplier_service.risk_scan()
    return redirect("/research/suppliers/watchlist",
                    ok=f"{report['offers']} offre(s) analysée(s), "
                       f"{report['events']} alerte(s).")


@app.post("/research/suppliers/risk/{event_id}/ack")
def supplier_risk_ack(event_id: int):
    supplier_service.acknowledge(event_id)
    return redirect("/research/suppliers/watchlist", ok="Alerte acquittée.")


@app.post("/research/suppliers/fx")
def supplier_fx(currency: str = Form(...), rate: str = Form(...),
                source: str = Form(...), observed_at: str = Form(...),
                notes: str = Form("")):
    try:
        supplier_service.add_fx_rate(currency, rate, source, observed_at, notes)
    except Exception as exc:
        return redirect("/research/suppliers/watchlist",
                        err=f"Taux refusé : {exc}")
    return redirect("/research/suppliers/watchlist",
                    ok=f"Taux {currency.upper()} enregistré avec source et date.")


@app.get("/research/{research_id}/suppliers", response_class=HTMLResponse)
def research_suppliers(research_id: int, ok: str = "", err: str = ""):
    try:
        comparison = supplier_service.comparison(research_id)
    except supplier_service.SupplierError as exc:
        return redirect("/research", err=str(exc))
    return page(supplier_views.research_suppliers_page(comparison, None, ok, err))


@app.post("/research/{research_id}/suppliers/match")
def research_suppliers_match(research_id: int):
    try:
        report = supplier_service.run_matching(research_id)
    except Exception as exc:
        log_error("supplier", f"matching recherche #{research_id}: {exc}",
                  code="SUPPLIER_MATCH")
        return redirect(f"/research/{research_id}/suppliers",
                        err=f"Recherche fournisseur impossible : {exc}")
    return redirect(
        f"/research/{research_id}/suppliers",
        ok=(f"{report['total']} offre(s) comparée(s) : {report['auto']} auto, "
            f"{report['suggested']} à valider, {report['rejected']} rejetée(s)."))


@app.post("/research/{research_id}/suppliers/matches/{match_id}/confirm")
def research_supplier_match_confirm(research_id: int, match_id: int):
    supplier_service.confirm_match(match_id)
    return redirect(f"/research/{research_id}/suppliers",
                    ok="Correspondance validée manuellement.")


@app.post("/research/{research_id}/suppliers/matches/{match_id}/reject")
def research_supplier_match_reject(research_id: int, match_id: int):
    supplier_service.reject_match(match_id)
    return redirect(f"/research/{research_id}/suppliers",
                    ok="Correspondance rejetée.")


@app.post("/research/{research_id}/suppliers/select")
def research_supplier_select(research_id: int,
                             supplier_product_id: int = Form(...),
                             notes: str = Form(""),
                             variants: str = Form("")):
    variant_map = None
    if variants.strip():
        try:
            variant_map = json.loads(variants)
        except json.JSONDecodeError:
            variant_map = variants.strip()
    try:
        result = supplier_service.select_offer(
            research_id, supplier_product_id, variant_map=variant_map,
            notes=notes)
    except Exception as exc:
        log_error("supplier", f"sélection recherche #{research_id}: {exc}",
                  code="SUPPLIER_SELECT")
        return redirect(f"/research/{research_id}/suppliers",
                        err=f"Sélection refusée : {exc}")
    message = "Fournisseur sélectionné, devis enregistré."
    if result["warnings"]:
        message += " Coût livré incomplet : " + ", ".join(result["warnings"]) + "."
    return redirect(f"/research/{research_id}/suppliers", ok=message)


@app.post("/research/{research_id}/suppliers/alternatives")
def research_supplier_alternatives(research_id: int):
    data = supplier_service.alternative_finder(research_id)
    if data["reason"]:
        return redirect(f"/research/{research_id}/suppliers",
                        ok=f"Alternatives proposées ({data['reason']}).")
    return redirect(f"/research/{research_id}/suppliers",
                    ok=f"{len(data['alternatives'])} alternative(s) complète(s).")


@app.get("/research/{research_id}", response_class=HTMLResponse)
def research_detail(research_id: int, ok: str = "", err: str = ""):
    item = research.get(research_id)
    if item is None:
        return page(views.layout("/research", "Produit introuvable",
                                '<div class="card">Ce produit de recherche n\'existe pas.</div>'))
    return page(research_views.research_detail_page(
        item, research.latest_values(research_id),
        research.observations(research_id), None, ok, err,
        scoring_html=scoring_views.scoring_panel(
            item, scoring_service.detail(research_id))))


# ------------------------------------------------------------------- produits
@app.get("/products", response_class=HTMLResponse)
def products_list(page_number: int = Query(1, ge=1, alias="page"),
                  ok: str = "", err: str = ""):
    page_size = 50
    total = int(db.one("SELECT COUNT(*) FROM products")[0])
    products = db.query(
        """SELECT p.*,
                  (SELECT price FROM product_variants v WHERE v.product_id = p.id
                    ORDER BY v.id LIMIT 1) AS price,
                  (SELECT state FROM drafts d WHERE d.product_id = p.id
                    ORDER BY d.id DESC LIMIT 1) AS draft_state
           FROM products p ORDER BY p.id DESC LIMIT ? OFFSET ?""",
        (page_size, (page_number - 1) * page_size),
    )
    return page(views.products_page(
        products, ok, err, current_page=page_number, total_items=total,
        page_size=page_size))


@app.post("/products/{product_id}/reprice")
def products_reprice(product_id: int):
    product = db.one("SELECT * FROM products WHERE id = ?", (product_id,))
    if product is None:
        return redirect("/products", err="Produit introuvable.")
    rules = [dict(r) for r in db.query("SELECT * FROM pricing_rules")]
    try:
        breakdown = compute_price(
            cost=float(product["cost_snapshot"] or 0),
            margin_pct=0.30, profit_fixed=3.0, fee_pct=0.029, fee_fixed=0.25,
            round_mode="up_99", min_margin_pct=25,
        )
        for rule in rules:
            if rule["scope"] == "global" and rule["is_active"]:
                breakdown = compute_price(
                    cost=float(product["cost_snapshot"] or 0),
                    margin_pct=rule["margin_pct"], profit_fixed=rule["profit_fixed"],
                    fee_pct=rule["fee_pct"], fee_fixed=rule["fee_fixed"],
                    round_mode=rule["round_mode"],
                    min_margin_pct=rule["min_margin_pct"] or 0,
                )
                break
    except Exception as exc:
        log_error("pricing", f"recalcul produit #{product_id}: {exc}", code="REPRICE")
        return redirect("/products", err=f"Recalcul impossible : {exc}")

    old_price = db.one(
        "SELECT price FROM product_variants WHERE product_id = ? ORDER BY id LIMIT 1",
        (product_id,),
    )
    db.execute("UPDATE products SET target_price=?, updated_at=datetime('now') WHERE id=?",
               (breakdown.price, product_id))
    db.execute("UPDATE product_variants SET price=? WHERE product_id=?",
               (breakdown.price, product_id))
    db.execute(
        """INSERT INTO price_history(product_id, source, old_price, new_price, reason)
           VALUES (?, 'manual', ?, ?, 'recalcul manuel')""",
        (product_id, old_price["price"] if old_price else None, breakdown.price),
    )
    state = "failed" if breakdown.blocked else "draft"
    db.execute("UPDATE drafts SET state=? WHERE product_id=?", (state, product_id))
    return redirect("/products", ok=f"Nouveau prix : {views.money(breakdown.price)}.")


@app.get("/export/shopify.csv")
def export_shopify():
    return Response(
        build_csv(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=shopify_import.csv"},
    )


# ---------------------------------------------------------------- tarification
@app.get("/pricing", response_class=HTMLResponse)
def pricing_get(ok: str = "", err: str = ""):
    rules = db.query("SELECT * FROM pricing_rules ORDER BY priority, id")
    return page(views.pricing_page(rules, None, ok, err))


@app.post("/pricing/simulate", response_class=HTMLResponse)
def pricing_simulate(
    cost: float = Form(...),
    margin_pct: float = Form(10),
    profit_fixed: float = Form(0),
    fee_pct: float = Form(15),
    fee_fixed: float = Form(0),
    min_margin_pct: float = Form(0),
    round_mode: str = Form("none"),
):
    rules = db.query("SELECT * FROM pricing_rules ORDER BY priority, id")
    try:
        sim = compute_price(
            cost=cost,
            margin_pct=margin_pct / 100,
            profit_fixed=profit_fixed,
            fee_pct=fee_pct / 100,
            fee_fixed=fee_fixed,
            round_mode=round_mode,
            min_margin_pct=min_margin_pct,
        ).as_dict()
    except Exception as exc:
        return page(views.pricing_page(rules, None, err=f"Calcul impossible : {exc}"))
    return page(views.pricing_page(rules, sim))


@app.post("/pricing/rules")
def pricing_add_rule(
    name: str = Form(...),
    scope: str = Form("global"),
    min_cost: str = Form(""),
    max_cost: str = Form(""),
    margin_pct: float = Form(30),
    profit_fixed: float = Form(3),
    fee_pct: float = Form(2.9),
    fee_fixed: float = Form(0.25),
    min_margin_pct: float = Form(25),
    round_mode: str = Form("up_99"),
    priority: int = Form(100),
):
    def opt(value: str):
        value = (value or "").strip()
        return float(value.replace(",", ".")) if value else None

    db.execute(
        """INSERT INTO pricing_rules
           (name, scope, min_cost, max_cost, margin_pct, profit_fixed, fee_pct,
            fee_fixed, min_margin_pct, round_mode, priority, is_active)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,1)""",
        (name.strip(), scope, opt(min_cost), opt(max_cost), margin_pct / 100,
         profit_fixed, fee_pct / 100, fee_fixed, min_margin_pct, round_mode, priority),
    )
    return redirect("/pricing", ok=f"Règle « {name} » ajoutée.")


# --------------------------------------------------------------------- erreurs
@app.get("/errors", response_class=HTMLResponse)
def errors_page():
    errors = db.query("SELECT * FROM error_logs ORDER BY id DESC LIMIT 200")
    syncs = db.query("SELECT * FROM sync_logs ORDER BY id DESC LIMIT 50")
    return page(views.errors_page(errors, syncs))


# ------------------------------------------------------------------ sauvegardes
@app.get("/backup", response_class=HTMLResponse)
def backup_page(ok: str = "", err: str = ""):
    return page(views.backup_page(backup.list_backups(), ok, err))


@app.post("/backup/create")
def backup_create():
    try:
        path = backup.create_backup()
    except Exception as exc:
        log_error("backup", f"échec sauvegarde: {exc}", code="BACKUP_FAIL")
        return redirect("/backup", err=f"Sauvegarde impossible : {exc}")
    return redirect("/backup", ok=f"Sauvegarde créée : {path.name}.")


@app.post("/backup/restore")
async def backup_restore(file: UploadFile = File(...)):
    try:
        backup.restore_backup(await file.read())
    except Exception as exc:
        log_error("backup", f"échec restauration: {exc}", code="RESTORE_FAIL")
        return redirect("/backup", err=f"Restauration impossible : {exc}")
    return redirect("/backup", ok="Base restaurée. Une sauvegarde de sécurité a été créée.")


@app.get("/backup/download/{name}")
def backup_download(name: str):
    from pathlib import Path

    safe = Path(name).name
    target = backup.BACKUP_DIR / safe
    if not target.exists() or Path(safe).suffix.lower() not in {".zip", ".enc"}:
        return redirect("/backup", err="Fichier introuvable.")
    return Response(
        target.read_bytes(),
        media_type=("application/octet-stream" if safe.lower().endswith(".enc")
                    else "application/zip"),
        headers={"Content-Disposition": f"attachment; filename={safe}"},
    )


# ============================================================ SPRINT 2
# ---------------------------------------------------------------- surveillance
@app.get("/monitoring", response_class=HTMLResponse)
def monitoring_page(ok: str = "", err: str = ""):
    suppliers = db.query(
        """SELECT s.id, s.name, s.status, s.last_checked_at, s.last_error,
                  COALESCE(ms.enabled, 1) AS enabled,
                  COALESCE(ms.interval_minutes, 240) AS interval_minutes,
                  COALESCE(ms.price_enabled, 1) AS price_enabled,
                  COALESCE(ms.stock_enabled, 1) AS stock_enabled,
                  COALESCE(ms.price_alert_pct, 10) AS price_alert_pct,
                  COALESCE(ms.low_stock_threshold, 5) AS low_stock_threshold
           FROM suppliers s
           LEFT JOIN supplier_monitor_settings ms ON ms.supplier_id = s.id
           ORDER BY s.name"""
    )
    rows = db.query(
        """SELECT sp.*, s.name AS supplier_name, p.title AS product_title,
                  (SELECT v.price FROM product_variants v
                    WHERE v.product_id = p.id ORDER BY v.id LIMIT 1) AS product_price
           FROM supplier_products sp
           JOIN suppliers s ON s.id = sp.supplier_id
           LEFT JOIN products p ON p.source_product_id = sp.id
           ORDER BY s.name, sp.id"""
    )
    return page(views.monitoring_page([dict(r) for r in suppliers], rows,
                                      scheduler.status(), ok, err))


@app.post("/monitoring/settings/{supplier_id}")
def monitoring_settings(
    supplier_id: int,
    interval_minutes: int = Form(240),
    price_alert_pct: float = Form(10),
    low_stock_threshold: int = Form(5),
    enabled: str = Form(""),
    price_enabled: str = Form(""),
    stock_enabled: str = Form(""),
):
    monitoring.get_settings(supplier_id)
    monitoring.save_settings(supplier_id, {
        "enabled": bool(enabled),
        "interval_minutes": interval_minutes,
        "price_enabled": bool(price_enabled),
        "stock_enabled": bool(stock_enabled),
        "price_alert_pct": price_alert_pct,
        "low_stock_threshold": low_stock_threshold,
    })
    return redirect("/monitoring", ok="Réglages de surveillance enregistrés.")


@app.post("/monitoring/check/{supplier_id}")
def monitoring_check_now(supplier_id: int):
    try:
        report = monitoring.check_supplier(supplier_id)
    except Exception as exc:
        log_error("monitoring", f"contrôle fournisseur #{supplier_id}: {exc}",
                  code="MONITOR_FAIL")
        return redirect("/monitoring", err=f"Contrôle impossible : {exc}")
    if not report.ok:
        return redirect("/monitoring",
                        err=f"Fournisseur inaccessible : {report.unreachable}")
    return redirect(
        "/monitoring",
        ok=(f"Contrôle terminé : {report.checked} produit(s), "
            f"{report.price_changes} variation(s) de prix, "
            f"{report.stock_changes} de stock, {report.blocked} bloquée(s)."),
    )


# ------------------------------------------------------------ synchronisation
@app.get("/sync", response_class=HTMLResponse)
def sync_page(listing_page: int = Query(1, ge=1), product_q: str = "",
              ok: str = "", err: str = ""):
    stores = db.query(
        """SELECT s.*, COALESCE(ss.enabled, 1) AS enabled,
                  COALESCE(ss.pull_enabled, 1) AS pull_enabled,
                  COALESCE(ss.push_prices, 1) AS push_prices,
                  COALESCE(ss.push_stock, 1) AS push_stock,
                  COALESCE(ss.auto_apply, 1) AS auto_apply,
                  COALESCE(ss.allow_manual_overwrite, 0) AS allow_manual_overwrite,
                  COALESCE(ss.interval_minutes, 30) AS interval_minutes,
                  COALESCE(ss.simulation, 1) AS simulation,
                  ss.last_run_at
           FROM stores s
           LEFT JOIN store_sync_settings ss ON ss.store_id = s.id
           ORDER BY s.id DESC"""
    )
    listing_page_size = 50
    listing_total = int(db.one("SELECT COUNT(*) FROM listings")[0])
    listings = db.query(
        """SELECT l.*, p.title, s.name AS store_name,
                  (SELECT v.price FROM product_variants v WHERE v.product_id = p.id
                    ORDER BY v.id LIMIT 1) AS local_price,
                  (SELECT v.stock FROM product_variants v WHERE v.product_id = p.id
                    ORDER BY v.id LIMIT 1) AS local_stock
           FROM listings l JOIN products p ON p.id = l.product_id
           JOIN stores s ON s.id = l.store_id
           ORDER BY l.id DESC LIMIT ? OFFSET ?""",
        (listing_page_size, (listing_page - 1) * listing_page_size),
    )
    logs = db.query(
        """SELECT * FROM sync_logs WHERE store_id IS NOT NULL
           ORDER BY id DESC LIMIT 30"""
    )
    product_q = product_q.strip()
    if product_q:
        products = db.query(
            """SELECT id, title FROM products WHERE title LIKE ?
               ORDER BY id DESC LIMIT 100""",
            (f"%{product_q}%",),
        )
    else:
        products = db.query(
            "SELECT id, title FROM products ORDER BY id DESC LIMIT 50")
    return page(views.sync_page(stores, listings, logs, products,
                                scheduler.status(), ok, err,
                                listing_page=listing_page,
                                listing_total=listing_total,
                                listing_page_size=listing_page_size,
                                product_q=product_q))


@app.post("/sync/settings/{store_id}")
def sync_settings(
    store_id: int,
    interval_minutes: int = Form(30),
    enabled: str = Form(""),
    pull_enabled: str = Form(""),
    push_prices: str = Form(""),
    push_stock: str = Form(""),
    auto_apply: str = Form(""),
    allow_manual_overwrite: str = Form(""),
    simulation: str = Form(""),
):
    sync.get_settings(store_id)
    sync.save_settings(store_id, {
        "enabled": bool(enabled),
        "pull_enabled": bool(pull_enabled),
        "push_prices": bool(push_prices),
        "push_stock": bool(push_stock),
        "auto_apply": bool(auto_apply),
        "allow_manual_overwrite": bool(allow_manual_overwrite),
        "interval_minutes": interval_minutes,
        "simulation": bool(simulation),
    })
    return redirect("/sync", ok="Réglages de synchronisation enregistrés.")


@app.post("/sync/{store_id}/pull")
def sync_pull(store_id: int):
    try:
        report = sync.pull_store(store_id)
    except Exception as exc:
        log_error("sync", f"lecture boutique #{store_id}: {exc}", code="SYNC_PULL")
        return redirect("/sync", err=f"Lecture impossible : {exc}")
    if not report.ok:
        return redirect("/sync", err="; ".join(report.messages[:3]) or "Lecture en échec.")
    return redirect("/sync", ok=f"Lecture terminée : {report.pulled} annonce(s), "
                                f"{report.drifted} écart(s), {report.manual} manuel(le).")


@app.post("/sync/{store_id}/push")
def sync_push(store_id: int):
    try:
        report = sync.push_store(store_id, dry_run=False)
    except Exception as exc:
        log_error("sync", f"envoi boutique #{store_id}: {exc}", code="SYNC_PUSH")
        return redirect("/sync", err=f"Envoi impossible : {exc}")
    if not report.ok:
        return redirect("/sync", err="; ".join(report.messages[:3]) or "Envoi en échec.")
    return redirect("/sync", ok=f"Envoi terminé : {report.pushed} champ(s) mis à jour, "
                                f"{report.blocked} bloqué(s), {report.errors} erreur(s).")


@app.post("/sync/{store_id}/simulate")
def sync_simulate(store_id: int):
    try:
        report = sync.push_store(store_id, dry_run=True)
    except Exception as exc:
        return redirect("/sync", err=f"Simulation impossible : {exc}")
    return redirect("/sync", ok=f"Simulation : {report.pushed} champ(s) seraient modifiés.")


@app.post("/sync/{store_id}/repair")
def sync_repair(store_id: int):
    try:
        result = sync.repair_connection(store_id)
    except Exception as exc:
        return redirect("/sync", err=f"Réparation impossible : {exc}")
    if result.ok:
        return redirect("/sync", ok=result.message)
    return redirect("/sync", err=result.message)


@app.post("/sync/link")
def sync_link(
    product_id: int = Form(...),
    store_id: int = Form(...),
    external_listing_id: str = Form(...),
    external_variant_id: str = Form(...),
):
    try:
        sync.create_listing(product_id, store_id,
                            external_listing_id.strip(), external_variant_id.strip())
    except Exception as exc:
        return redirect("/sync", err=f"Liaison impossible : {exc}")
    return redirect("/sync", ok="Annonce liée à la fiche locale.")


# ------------------------------------------------------------------- tâches
@app.get("/tasks", response_class=HTMLResponse)
def tasks_page(ok: str = "", err: str = ""):
    return page(views.tasks_page(tasks.list_tasks(), tasks.list_runs(),
                                 tasks.stats(), scheduler.status(),
                                 tasks.list_schedules(), ok, err))


@app.post("/tasks/plan")
def tasks_plan():
    plan = tasks.plan_due_tasks()
    return redirect("/tasks", ok=f"Planification : {plan['suppliers']} fournisseur(s), "
                                 f"{plan['stores']} boutique(s), "
                                 f"{plan.get('orders', 0)} import(s) commandes.")


@app.post("/tasks/schedules/{kind}")
def tasks_schedule(kind: str, interval_minutes: int = Form(...)):
    try:
        tasks.update_schedule(kind, interval_minutes)
    except ValueError as exc:
        return redirect("/tasks", err=str(exc))
    return redirect("/tasks", ok=f"Intervalle {kind} réglé à {interval_minutes} minute(s).")


@app.post("/tasks/run-pending")
def tasks_run_pending():
    results = tasks.execute_pending(limit=5)
    return redirect("/tasks", ok=f"{len(results)} tâche(s) traitée(s).")


@app.post("/tasks/{task_id}/run")
def tasks_run(task_id: int):
    try:
        result = tasks.run_task(task_id)
    except Exception as exc:
        return redirect("/tasks", err=f"Exécution impossible : {exc}")
    return redirect("/tasks", ok=f"Tâche #{task_id} : {result.get('state', 'traitée')}.")


@app.post("/tasks/{task_id}/cancel")
def tasks_cancel(task_id: int):
    db.execute("UPDATE tasks SET state = 'cancelled', finished_at = datetime('now') "
               "WHERE id = ? AND state IN ('queued','running')", (task_id,))
    return redirect("/tasks", ok=f"Tâche #{task_id} annulée.")


# ------------------------------------------------------------ notifications
@app.get("/notifications", response_class=HTMLResponse)
def notifications_page(unread: int = 0, severity: str = "", kind: str = "",
                       ok: str = "", err: str = ""):
    items = notifications.list_notifications(
        unread_only=bool(unread), severity=severity or None, kind=kind or None
    )
    stats = {
        "unread": notifications.unread_count(),
        "critical": int((db.one(
            "SELECT COUNT(*) FROM notifications WHERE severity='critical' AND is_read=0"
        ) or [0])[0] or 0),
        "total": int((db.one("SELECT COUNT(*) FROM notifications") or [0])[0] or 0),
    }
    return page(views.notifications_page(items, notifications.grouped_counts(),
                                         stats, {"unread": unread}, ok, err))


@app.post("/notifications/{notification_id}/read")
def notifications_read(notification_id: int):
    notifications.mark_read(notification_id)
    return redirect("/notifications", ok="Notification marquée comme lue.")


@app.post("/notifications/read-all")
def notifications_read_all():
    count = notifications.mark_all_read()
    return redirect("/notifications", ok=f"{count} notification(s) marquée(s) comme lues.")


# ============================================================ SPRINT 3 — commandes
@app.get("/orders", response_class=HTMLResponse)
def orders_list(filter: str = "all", ok: str = "", err: str = ""):
    status_filter = None if filter in ("", "all") else filter
    rows = orders.list_orders(status_filter)
    stores = db.query("SELECT * FROM stores ORDER BY id DESC")
    syncs = db.query(
        """SELECT s.id, s.name, s.channel, c.last_sync_at, c.last_error,
                  COALESCE(c.interval_minutes, 15) AS interval_minutes
           FROM stores s LEFT JOIN order_sync_cursors c ON c.store_id = s.id
           WHERE s.channel = 'shopify' ORDER BY s.id DESC"""
    )
    return page(views.orders_page(rows, orders.order_kpis(), stores, syncs,
                                  filter or "all", ok, err))


@app.get("/orders/{order_id}", response_class=HTMLResponse)
def order_detail(order_id: int, ok: str = "", err: str = ""):
    order = orders.get_order(order_id)
    if order is None:
        return page(views.layout("/orders", "Commande introuvable",
                                 '<div class="card">Cette commande n\'existe pas.</div>'))
    variants = db.query(
        """SELECT v.id, v.sku, v.price, p.title
           FROM product_variants v JOIN products p ON p.id = v.product_id
           ORDER BY p.title, v.id"""
    )
    variant_list = [
        {"id": v["id"],
         "label": f"{v['title'][:50]} · {v['sku'] or 'sans SKU'} · {v['price'] or 0:.2f} €"}
        for v in variants
    ]
    return page(views.order_detail_page(order, variant_list, ok, err))


@app.post("/orders/sync/{store_id}")
def orders_sync(store_id: int):
    try:
        report = orders.import_orders(store_id, full=False)
    except Exception as exc:
        log_error("orders", f"import commandes boutique #{store_id}: {exc}",
                  code="ORDER_SYNC")
        return redirect("/orders", err=f"Import impossible : {exc}")
    if not report.ok:
        return redirect("/orders", err="; ".join(report.messages[:3]) or "Import en échec.")
    return redirect(
        "/orders",
        ok=(f"{report.fetched} commande(s) lue(s), {report.created} nouvelle(s), "
            f"{report.updated} mise(s) à jour, {report.review} à vérifier."),
    )


@app.post("/orders/sync/{store_id}/full")
def orders_sync_full(store_id: int):
    try:
        report = orders.import_orders(store_id, full=True)
    except Exception as exc:
        log_error("orders", f"import historique boutique #{store_id}: {exc}",
                  code="ORDER_SYNC_FULL")
        return redirect("/orders", err=f"Import historique impossible : {exc}")
    if not report.ok:
        return redirect("/orders", err="; ".join(report.messages[:3]) or "Import en échec.")
    mode = {"all_orders": "historique étendu",
            "last_60_days": "60 derniers jours (read_all_orders absent)",
            "unknown": "profondeur inconnue"}.get(report.history_mode,
                                                   report.history_mode)
    warning = "" if report.history_mode == "all_orders" else " — import partiel"
    return redirect(
        "/orders",
        ok=(f"Historique ({mode}){warning} : {report.fetched} commande(s) lue(s), "
            f"{report.created} nouvelle(s), {report.updated} mise(s) à jour. "
            f"{report.history_note}").strip(),
    )


@app.post("/orders/{order_id}/prepare")
def orders_prepare(order_id: int):
    try:
        report = fulfillment.prepare_supplier_orders(order_id)
    except Exception as exc:
        return redirect(f"/orders/{order_id}", err=f"Préparation impossible : {exc}")
    if report.issues:
        return redirect(f"/orders/{order_id}",
                        err="À vérifier : " + " ; ".join(report.issues[:3]))
    return redirect(f"/orders/{order_id}",
                    ok=f"{report.prepared} commande(s) fournisseur préparée(s), "
                       f"en attente de validation humaine.")


@app.post("/order-items/{item_id}/map")
def order_item_map(item_id: int, variant_id: int = Form(...)):
    item = db.one("SELECT order_id FROM order_items WHERE id = ?", (item_id,))
    if item is None:
        return redirect("/orders", err="Article introuvable.")
    try:
        orders.map_item(item_id, variant_id)
    except Exception as exc:
        return redirect(f"/orders/{item['order_id']}", err=f"Association impossible : {exc}")
    return redirect(f"/orders/{item['order_id']}",
                    ok="Variante associée et commande recalculée.")


@app.post("/supplier-orders/{supplier_order_id}/validate")
def supplier_order_validate(supplier_order_id: int):
    so = db.one("SELECT * FROM supplier_orders WHERE id = ?", (supplier_order_id,))
    if so is None:
        return redirect("/orders", err="Commande fournisseur introuvable.")
    try:
        fulfillment.validate_supplier_order(supplier_order_id)
    except Exception as exc:
        return redirect(f"/orders/{so['order_id']}", err=f"Validation impossible : {exc}")
    return redirect(f"/orders/{so['order_id']}", ok="Commande fournisseur validée.")


@app.post("/supplier-orders/{supplier_order_id}/record")
def supplier_order_record(
    supplier_order_id: int,
    reference: str = Form(...),
    amount: str = Form(""),
    simulate: str = Form(""),
):
    so = db.one("SELECT * FROM supplier_orders WHERE id = ?", (supplier_order_id,))
    if so is None:
        return redirect("/orders", err="Commande fournisseur introuvable.")
    try:
        value = float(amount.replace(",", ".")) if amount.strip() else None
    except ValueError:
        return redirect(f"/orders/{so['order_id']}", err="Montant invalide.")
    try:
        result = fulfillment.record_supplier_order(
            supplier_order_id, reference, value, simulate=bool(simulate))
    except Exception as exc:
        return redirect(f"/orders/{so['order_id']}", err=f"Enregistrement impossible : {exc}")
    if result.get("simulated"):
        return redirect(f"/orders/{so['order_id']}",
                        ok="Simulation : aucune commande fournisseur marquée comme passée.")
    return redirect(f"/orders/{so['order_id']}",
                    ok=f"Commande fournisseur enregistrée (référence {reference}).")


@app.post("/supplier-orders/{supplier_order_id}/confirm")
def supplier_order_confirm(supplier_order_id: int):
    so = db.one("SELECT * FROM supplier_orders WHERE id = ?", (supplier_order_id,))
    if so is None:
        return redirect("/orders", err="Commande fournisseur introuvable.")
    try:
        fulfillment.confirm_supplier_order(supplier_order_id)
    except Exception as exc:
        return redirect(f"/orders/{so['order_id']}", err=f"Confirmation impossible : {exc}")
    return redirect(f"/orders/{so['order_id']}", ok="Commande fournisseur confirmée.")


@app.post("/supplier-orders/{supplier_order_id}/cancel")
def supplier_order_cancel(supplier_order_id: int):
    so = db.one("SELECT * FROM supplier_orders WHERE id = ?", (supplier_order_id,))
    if so is None:
        return redirect("/orders", err="Commande fournisseur introuvable.")
    try:
        fulfillment.cancel_supplier_order(supplier_order_id, "annulation manuelle")
    except Exception as exc:
        return redirect(f"/orders/{so['order_id']}", err=f"Annulation impossible : {exc}")
    return redirect(f"/orders/{so['order_id']}", ok="Commande fournisseur annulée.")


@app.post("/orders/{order_id}/tracking")
def orders_tracking(order_id: int, tracking_no: str = Form(...),
                    carrier: str = Form(""), location: str = Form("")):
    try:
        orders.record_tracking(order_id, tracking_no, carrier, location=location)
    except Exception as exc:
        return redirect(f"/orders/{order_id}", err=f"Suivi impossible : {exc}")
    return redirect(f"/orders/{order_id}", ok="Numéro de suivi enregistré.")


@app.post("/orders/{order_id}/cancel")
def orders_cancel(order_id: int):
    try:
        orders.mark_cancelled(order_id, "annulation manuelle")
    except Exception as exc:
        return redirect(f"/orders/{order_id}", err=f"Annulation impossible : {exc}")
    return redirect(f"/orders/{order_id}", ok="Commande annulée localement.")


@app.post("/orders/{order_id}/refund")
def orders_refund(order_id: int):
    try:
        orders.mark_refunded(order_id, None, "remboursement manuel")
    except Exception as exc:
        return redirect(f"/orders/{order_id}", err=f"Remboursement impossible : {exc}")
    return redirect(f"/orders/{order_id}", ok="Commande marquée comme remboursée.")


@app.post("/fulfillments/{fulfillment_id}/sync-shopify")
def fulfillment_sync_shopify(fulfillment_id: int):
    ful = db.one("SELECT order_id FROM fulfillments WHERE id = ?", (fulfillment_id,))
    if ful is None:
        return redirect("/orders", err="Expédition introuvable.")
    try:
        report = fulfillment.sync_tracking_to_shopify(fulfillment_id)
    except Exception as exc:
        return redirect(f"/orders/{ful['order_id']}",
                        err=f"Synchronisation impossible : {exc}")
    if not report.ok:
        return redirect(f"/orders/{ful['order_id']}", err=report.message)
    return redirect(f"/orders/{ful['order_id']}", ok=report.message)
