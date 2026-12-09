"""Orchestration du scoring : calcul, persistance, alertes, comparaison."""
from __future__ import annotations

from .. import notifications
from ..errors import log_error
from . import scoring, scoring_repository as repository
from . import scoring_rules as rules


def score_research(research_id: int, *, notify: bool = True) -> dict:
    gathered = repository.gather(research_id)
    version = gathered["version"]
    result = scoring.evaluate(
        gathered["data"], gathered["provenance"],
        weights=version.get("weights") or rules.WEIGHTS,
        engine_version=version.get("version") or rules.ENGINE_VERSION)
    observed = [row.get("observed_at")
                for rows in gathered["provenance"].values() for row in rows
                if row.get("observed_at")]
    result["observed_at"] = max(observed) if observed else None
    previous = repository.get_latest(research_id)
    change = scoring.explain_change(previous, result)
    saved = repository.save_score(research_id, result, change)
    result["change"] = change
    result["history_saved"] = saved.get("saved", False)
    result["score_id"] = (saved.get("score") or {}).get("id")
    result["research_id"] = research_id
    result["title"] = gathered["research"].get("title")
    result["source_name"] = gathered["research"].get("source_name")
    result["data"] = gathered["data"]

    if notify and saved.get("saved"):
        _alert(research_id, result, previous, gathered)
    return result


def _alert(research_id: int, result: dict, previous: dict | None,
           gathered: dict) -> None:
    title = gathered["research"].get("title") or f"recherche #{research_id}"
    old = previous.get("score") if previous else None
    new = result.get("score")
    delta = None if (old is None or new is None) else round(new - old, 2)
    if delta is not None and abs(delta) >= rules.ALERT_DELTA:
        severity = "info" if delta > 0 else "warning"
        direction = "gagne" if delta > 0 else "perd"
        notifications.notify(
            "research_score_changed", severity,
            "Score de recherche modifié",
            f"{title} {direction} {abs(delta):.1f} point(s) : "
            f"{old:.2f} → {new:.2f}.",
            entity_type="research", entity_id=research_id,
            dedup_key=f"score-change:{research_id}:{round(old, 1)}:{round(new, 1)}",
            group_key="research")
    if result.get("status") == "stale":
        notifications.notify(
            "research_score_stale", "warning",
            "Score de recherche obsolète",
            f"{title} : les données utilisées ont plus de 90 jours.",
            entity_type="research", entity_id=research_id,
            dedup_key=f"score-stale:{research_id}", group_key="research")
    if (previous is not None and previous.get("status") != "insufficient"
            and result.get("status") == "insufficient"):
        notifications.notify(
            "research_score_insufficient", "warning",
            "Score de recherche indisponible",
            f"{title} : couverture des données inférieure à 50 %.",
            entity_type="research", entity_id=research_id,
            dedup_key=f"score-insufficient:{research_id}", group_key="research")


def score_all(*, mode: str = "all", notify: bool = True) -> dict:
    if mode == "unscored":
        ids = repository.unscored_ids()
    elif mode == "stale":
        ids = [item["research_product_id"]
               for item in repository.latest_scores()
               if item.get("status") == "stale"]
    else:
        ids = repository.all_research_ids()
    report = {"total": len(ids), "scored": 0, "saved": 0, "errors": 0,
              "insufficient": 0, "stale": 0, "messages": []}
    for research_id in ids:
        try:
            result = score_research(research_id, notify=notify)
        except Exception as exc:
            report["errors"] += 1
            report["messages"].append(f"#{research_id}: {exc}")
            log_error("scoring", f"score recherche #{research_id}: {exc}",
                      code="RESEARCH_SCORE", context={"research_id": research_id})
            continue
        report["scored"] += 1
        if result.get("history_saved"):
            report["saved"] += 1
        if result.get("status") == "insufficient":
            report["insufficient"] += 1
        if result.get("status") == "stale":
            report["stale"] += 1
    return report


def detail(research_id: int) -> dict:
    latest = repository.get_latest(research_id)
    history = repository.history(research_id, limit=30)
    change = None
    if latest and len(history) >= 2:
        change = scoring.explain_change(history[1], latest)
    return {"latest": latest, "history": history, "change": change,
            "version": repository.version_info()}


def compare(research_ids: list[int]) -> list[dict]:
    return repository.compare(research_ids)


def find(*, q: str = "", min_score=None, max_score=None,
         min_confidence=None, stale: bool = False,
         insufficient: bool = False) -> list[dict]:
    return repository.list_scored(
        q=q, min_score=min_score, max_score=max_score,
        min_confidence=min_confidence, stale=stale,
        insufficient=insufficient)


def stats() -> dict:
    items = repository.latest_scores()
    scored = [i for i in items if i.get("score") is not None]
    return {
        "total": len(items),
        "scored": len(scored),
        "insufficient": len([i for i in items if i.get("status") == "insufficient"]),
        "stale": len([i for i in items if i.get("status") == "stale"]),
        "unscored": len(repository.unscored_ids()),
        "average": round(sum(i["score"] for i in scored) / len(scored), 2)
        if scored else None,
    }


def versions() -> list[dict]:
    return repository.list_versions()
