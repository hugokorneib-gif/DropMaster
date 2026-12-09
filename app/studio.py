"""AI Studio local. Ollama optionnel ; sinon génération déterministe honnête."""
from __future__ import annotations

import json
import os

from . import db

KINDS = {
    "product_writer": "Rédacteur de fiche",
    "seo": "Optimiseur SEO",
    "ads_copy": "Textes publicitaires",
    "tiktok_script": "Script TikTok",
    "translator": "Traducteur",
    "brand": "Générateur de marque",
}


def _ollama_url() -> str:
    return (os.environ.get("DROPMASTER_OLLAMA_URL") or "http://127.0.0.1:11434").rstrip("/")


def _local_template(kind: str, payload: dict) -> str:
    title = payload.get("title") or "Produit"
    cost = payload.get("cost")
    bullets = payload.get("features") or []
    lang = payload.get("language") or "fr"
    if kind == "product_writer":
        lines = [
            f"# {title}",
            "",
            f"{title} est décrit à partir des champs locaux fournis.",
        ]
        if cost is not None:
            lines.append(f"Coût d'achat connu : {cost}. Le prix de vente n'est pas inventé.")
        if bullets:
            lines.append("Caractéristiques :")
            lines.extend(f"- {item}" for item in bullets[:8])
        lines.append("Aucune promesse de ventes ou d'avis n'est ajoutée.")
        return "\n".join(lines)
    if kind == "seo":
        return (
            f"Titre SEO : {title[:60]}\n"
            f"Slug : {title.lower().replace(' ', '-')[:80]}\n"
            "Meta : description générée uniquement à partir du titre local. "
            "Aucun volume de recherche n'est inventé."
        )
    if kind == "ads_copy":
        return (
            f"Accroche : {title}\n"
            "Texte : description basée sur la fiche locale. "
            "Aucun chiffre d'engagement publicitaire n'est ajouté."
        )
    if kind == "tiktok_script":
        return (
            f"Hook (3s) : montre {title}.\n"
            "Corps : usage réel, preuve produit, appel à la boutique.\n"
            "Aucun script n'utilise de statistiques inventées."
        )
    if kind == "translator":
        return f"[{lang}] {title}\n{payload.get('text') or ''}"
    if kind == "brand":
        return f"Nom : {title}\nPromesse : qualité et transparence des coûts.\nTon : factuel."
    return f"Type {kind} : {title}"


def _try_ollama(prompt: str) -> tuple[str | None, str | None]:
    import httpx

    try:
        with httpx.Client(timeout=8) as client:
            response = client.post(
                _ollama_url() + "/api/generate",
                json={"model": os.environ.get("DROPMASTER_OLLAMA_MODEL") or "llama3.2",
                      "prompt": prompt, "stream": False},
            )
    except httpx.HTTPError as exc:
        return None, f"{type(exc).__name__}: {exc}"
    if response.status_code >= 400:
        return None, f"Ollama HTTP {response.status_code}"
    try:
        data = response.json()
    except ValueError as exc:
        return None, f"réponse Ollama invalide: {exc}"
    if not isinstance(data, dict):
        return None, "réponse Ollama invalide: objet JSON attendu"
    output = (data.get("response") or "").strip()
    if not output:
        return None, "Ollama a renvoyé une réponse vide"
    return output, None


def generate(kind: str, payload: dict) -> dict:
    if kind not in KINDS:
        raise ValueError("type de génération inconnu")
    template = _local_template(kind, payload)
    prompt = payload.get("prompt") or template
    remote, provider_error = (
        _try_ollama(prompt) if payload.get("use_ollama") else (None, None)
    )
    output = remote or template
    job_id = db.execute(
        """INSERT INTO ai_jobs(kind, prompt, input_json, output_text, provider,
                               state, is_simulated, error)
           VALUES (?,?,?,?,?,?,?,?)""",
        (kind, prompt[:2000], json.dumps(payload, ensure_ascii=False)[:4000],
         output, "ollama" if remote else "local_template", "done",
         0 if remote else 1, provider_error),
    )
    return {
        "id": job_id,
        "kind": kind,
        "output": output,
        "provider": "ollama" if remote else "local_template",
        "is_simulated": remote is None,
        "provider_error": provider_error,
    }


def list_jobs(limit: int = 50) -> list:
    return db.query("SELECT * FROM ai_jobs ORDER BY id DESC LIMIT ?", (limit,))
