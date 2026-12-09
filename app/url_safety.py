"""Lecture d'URL protégée contre le SSRF (Sprint 4.1).

Règles :
  - seuls ``http`` et ``https`` sont autorisés ;
  - aucun identifiant dans l'URL ;
  - résolution DNS avant chaque connexion, toutes les adresses doivent être
    publiques (ni privée, ni réservée, ni link-local, ni loopback, ni
    metadata cloud) ;
  - la connexion est **épinglée** sur l'adresse validée (protection contre le
    DNS rebinding), le nom d'hôte reste utilisé pour le TLS et l'en-tête Host ;
  - chaque redirection est revalidée avec les mêmes règles ;
  - taille et durée bornées.

Aucun contournement de protection de site n'est mis en place : la fonction ne
s'authentifie pas, ne résout pas de captcha et n'utilise pas de proxy.
"""
from __future__ import annotations

import gzip
import http.client
import ipaddress
import json
import re
import socket
import ssl
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse, urlunparse

MAX_URL_LENGTH = 2048
MAX_REDIRECTS = 5
DEFAULT_MAX_BYTES = 2_000_000
DEFAULT_TIMEOUT = 10.0
ALLOWED_SCHEMES = {"http", "https"}
ALLOWED_PORTS = {80, 443}

# Adresses de métadonnées cloud explicitement refusées, même si une librairie
# les considérerait comme publiques.
METADATA_IPS = {
    "169.254.169.254",   # AWS / GCP / Azure
    "169.254.170.2",     # AWS ECS
    "100.100.100.200",   # Alibaba Cloud
    "192.0.0.192",       # Oracle Cloud
    "fd00:ec2::254",     # AWS IPv6
}
BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa")
BLOCKED_HOSTS = {"localhost", "localhost.localdomain", "ip6-localhost",
                 "metadata", "metadata.google.internal", "instance-data"}

TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid", "dclid", "msclkid", "yclid", "igshid", "mc_cid",
    "mc_eid", "ref", "ref_src", "spm", "_ga",
}


class UnsafeURLError(ValueError):
    """URL refusée par la politique SSRF."""


class FetchError(RuntimeError):
    """Téléchargement impossible ou invalide."""


@dataclass
class FetchResult:
    url: str
    final_url: str
    status: int
    headers: dict
    body: bytes
    redirects: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        charset = "utf-8"
        ctype = self.headers.get("content-type", "")
        match = re.search(r"charset=([\w.-]+)", ctype, re.I)
        if match:
            charset = match.group(1)
        return self.body.decode(charset, errors="replace")

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").split(";")[0].strip().lower()


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------
def _hostname(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    return host


def is_public_ip(value: str) -> bool:
    """True seulement si l'adresse est globale et hors métadonnées connues."""
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if str(ip) in METADATA_IPS:
        return False
    if ip.is_private or ip.is_loopback or ip.is_link_local:
        return False
    if ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return False
    if getattr(ip, "is_site_local", False):
        return False
    return bool(ip.is_global)


def validate_url(url: str) -> str:
    """Valide la forme de l'URL. Renvoie l'URL nettoyée."""
    raw = (url or "").strip()
    if not raw:
        raise UnsafeURLError("URL vide")
    if len(raw) > MAX_URL_LENGTH:
        raise UnsafeURLError("URL trop longue")
    if any(ch in raw for ch in ("\x00", "\r", "\n", "\t")):
        raise UnsafeURLError("caractères de contrôle interdits dans l'URL")
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ALLOWED_SCHEMES:
        raise UnsafeURLError(f"protocole non autorisé : {scheme or '(absent)'}")
    if parsed.username or parsed.password:
        raise UnsafeURLError("identifiants intégrés à l'URL interdits")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise UnsafeURLError("hôte manquant")
    if host in BLOCKED_HOSTS or host.endswith(BLOCKED_HOST_SUFFIXES):
        raise UnsafeURLError("hôte local ou interne interdit")
    try:
        port = parsed.port
    except ValueError as exc:
        raise UnsafeURLError("port invalide") from exc
    if port is not None and port not in ALLOWED_PORTS:
        raise UnsafeURLError(f"port non autorisé : {port}")
    # IP littérale : validation immédiate, sans DNS.
    try:
        literal = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        literal = None
    if literal is not None and not is_public_ip(str(literal)):
        raise UnsafeURLError("adresse IP privée ou réservée interdite")
    return raw


def resolve_public_host(host: str, port: int, *, resolver=None) -> list[str]:
    """Résout et valide toutes les adresses. Refuse si une seule est interdite."""
    resolver = resolver or socket.getaddrinfo
    try:
        infos = resolver(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise FetchError(f"résolution DNS impossible pour {host}: {exc}") from exc
    addresses: list[str] = []
    for info in infos:
        sockaddr = info[4]
        address = str(sockaddr[0])
        if address not in addresses:
            addresses.append(address)
    if not addresses:
        raise FetchError(f"aucune adresse DNS pour {host}")
    unsafe = [a for a in addresses if not is_public_ip(a)]
    if unsafe:
        raise UnsafeURLError(
            f"{host} résout vers une adresse interdite : {', '.join(unsafe)}")
    return addresses


# --------------------------------------------------------------------------
# Connexion épinglée sur l'IP validée
# --------------------------------------------------------------------------
class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, ip: str, port: int, timeout: float):
        super().__init__(host, port, timeout=timeout)
        self._pin_ip = ip

    def connect(self):
        self.sock = socket.create_connection(
            (self._pin_ip, self.port), self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, ip: str, port: int, timeout: float):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._pin_ip = ip

    def connect(self):
        raw = socket.create_connection((self._pin_ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


def _open(url: str, ip: str, timeout: float, max_bytes: int):
    parsed = urlparse(url)
    host = parsed.hostname or ""
    https = parsed.scheme == "https"
    port = parsed.port or (443 if https else 80)
    cls = _PinnedHTTPSConnection if https else _PinnedHTTPConnection
    conn = cls(host, ip, port, timeout)
    path = urlunparse(("", "", parsed.path or "/", parsed.params,
                       parsed.query, ""))
    headers = {
        "Host": host,
        "User-Agent": "DropMaster/0.4 (+research; protection SSRF)",
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.8,*/*;q=0.5",
        "Accept-Encoding": "identity",
        "Connection": "close",
    }
    try:
        conn.request("GET", path, headers=headers)
        response = conn.getresponse()
        body = response.read(max_bytes + 1)
        if len(body) > max_bytes:
            raise FetchError(f"réponse trop volumineuse (>{max_bytes} octets)")
        result_headers = {k.lower(): v for k, v in response.getheaders()}
        if result_headers.get("content-encoding", "").lower() == "gzip":
            try:
                body = gzip.decompress(body)
            except OSError as exc:
                raise FetchError("contenu gzip invalide") from exc
            if len(body) > max_bytes:
                raise FetchError(f"réponse décompressée trop volumineuse (>{max_bytes} octets)")
        return response.status, result_headers, body
    finally:
        conn.close()


def fetch_url(url: str, *, max_bytes: int = DEFAULT_MAX_BYTES,
              timeout: float = DEFAULT_TIMEOUT,
              max_redirects: int = MAX_REDIRECTS,
              resolver=None, opener=None) -> FetchResult:
    """Télécharge une page en revalidant chaque étape. N'échoue jamais en silence."""
    opener = opener or _open
    current = validate_url(url)
    redirects: list[str] = []
    for _ in range(max_redirects + 1):
        parsed = urlparse(current)
        host = parsed.hostname or ""
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        addresses = resolve_public_host(host, port, resolver=resolver)
        status, headers, body = opener(current, addresses[0], timeout, max_bytes)
        if len(body) > max_bytes:
            raise FetchError(f"réponse trop volumineuse (>{max_bytes} octets)")
        if status in (301, 302, 303, 307, 308):
            location = headers.get("location")
            if not location:
                raise FetchError("redirection sans en-tête Location")
            target = urljoin(current, location)
            validate_url(target)
            redirects.append(target)
            current = target
            continue
        if status >= 400:
            raise FetchError(f"HTTP {status} pour {current}")
        return FetchResult(url=url, final_url=current, status=status,
                          headers=headers, body=body, redirects=redirects)
    raise FetchError("trop de redirections")


# --------------------------------------------------------------------------
# Extraction des métadonnées produit (uniquement ce qui est présent)
# --------------------------------------------------------------------------
class _ProductHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.in_title = False
        self.in_script = False
        self.in_style = False
        self.script_type = ""
        self.script_buffer: list[str] = []
        self.meta: dict[str, str] = {}
        self.canonical: str | None = None
        self.json_ld: list[str] = []
        self._capture_script = False

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        data = {k.lower(): (v or "") for k, v in attrs}
        if tag == "title":
            self.in_title = True
        elif tag == "meta":
            key = (data.get("property") or data.get("name") or "").strip().lower()
            value = data.get("content")
            if key and value and key not in self.meta:
                self.meta[key] = value.strip()
        elif tag == "link":
            rel = (data.get("rel") or "").lower()
            if "canonical" in rel and data.get("href"):
                self.canonical = data["href"].strip()
        elif tag == "script":
            self.script_type = (data.get("type") or "").lower()
            self._capture_script = "ld+json" in self.script_type
            self.script_buffer = []
        elif tag == "style":
            self.in_style = True

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "title":
            self.in_title = False
        elif tag == "script":
            if self._capture_script:
                text = "".join(self.script_buffer).strip()
                if text:
                    self.json_ld.append(text)
            self._capture_script = False
            self.script_buffer = []
        elif tag == "style":
            self.in_style = False

    def handle_data(self, data):
        if self.in_title:
            self.title_parts.append(data)
        if self._capture_script:
            self.script_buffer.append(data)


def _json_ld_product(blocks: list[str]) -> dict:
    found: dict = {}
    for block in blocks:
        try:
            payload = json.loads(block)
        except ValueError:
            continue
        candidates = payload if isinstance(payload, list) else [payload]
        for item in candidates:
            if not isinstance(item, dict):
                continue
            graph = item.get("@graph")
            if isinstance(graph, list):
                candidates.extend(graph)
            kind = str(item.get("@type") or "").lower()
            if "product" not in kind:
                continue
            if item.get("name") and "title" not in found:
                found["title"] = str(item["name"]).strip()
            if item.get("description") and "description" not in found:
                found["description"] = str(item["description"]).strip()
            if item.get("sku") and "external_id" not in found:
                found["external_id"] = str(item["sku"]).strip()
            image = item.get("image")
            if isinstance(image, list):
                image = image[0] if image else None
            if isinstance(image, dict):
                image = image.get("url")
            if image and "image_url" not in found:
                found["image_url"] = str(image).strip()
            offers = item.get("offers")
            if isinstance(offers, list):
                offers = offers[0] if offers else None
            if isinstance(offers, dict):
                price = offers.get("price") or offers.get("lowPrice")
                currency = offers.get("priceCurrency")
                if price is not None and "price" not in found:
                    found["price"] = str(price).strip()
                if currency and "currency" not in found:
                    found["currency"] = str(currency).strip().upper()
                availability = str(offers.get("availability") or "")
                if availability and "availability" not in found:
                    found["availability"] = availability.rsplit("/", 1)[-1]
    return found


_MONEY_RE = re.compile(r"[-+]?\d[\d\s.,]*")


def parse_money(value) -> float | None:
    """Convertit un montant texte en float, sans inventer de valeur."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    match = _MONEY_RE.search(text)
    if not match:
        return None
    cleaned = match.group(0).replace(" ", "").replace("\u00a0", "")
    # 1.234,56 -> 1234.56 ; 1,234.56 -> 1234.56 ; 12,34 -> 12.34
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        decimal = len(cleaned) - cleaned.rfind(",") - 1
        cleaned = cleaned.replace(",", "." if decimal <= 2 else "")
    try:
        return float(cleaned)
    except ValueError:
        return None


def extract_product(document: str, url: str) -> dict:
    """Extrait les champs produit réellement présents dans la page."""
    parser = _ProductHTMLParser()
    try:
        parser.feed(document)
    except Exception:
        pass
    meta = parser.meta
    fields: dict = {}

    def put(name, value, source):
        if value is None:
            return
        text = str(value).strip()
        if not text:
            return
        fields[name] = text
        origins.setdefault(name, source)

    origins: dict[str, str] = {}
    put("title", meta.get("og:title"), "og:title")
    put("title", meta.get("twitter:title"), "twitter:title")
    if "title" not in fields:
        put("title", " ".join("".join(parser.title_parts).split()), "html:title")
    put("description", meta.get("og:description"), "og:description")
    put("description", meta.get("description"), "meta:description")
    put("image_url", meta.get("og:image"), "og:image")
    put("image_url", meta.get("twitter:image"), "twitter:image")
    put("price", meta.get("product:price:amount"), "meta:price")
    put("price", meta.get("og:price:amount"), "og:price")
    put("currency", meta.get("product:price:currency"), "meta:currency")
    put("currency", meta.get("og:price:currency"), "og:currency")

    ld = _json_ld_product(parser.json_ld)
    for name in ("title", "description", "image_url", "external_id",
                 "price", "currency", "availability"):
        if name not in fields and ld.get(name):
            put(name, ld[name], "jsonld")

    if parser.canonical:
        fields["canonical_url"] = parser.canonical
        origins["canonical_url"] = "link:canonical"
    fields["_origins"] = origins
    fields["_present"] = sorted(k for k in fields if not k.startswith("_"))
    return fields


def decode_html(result: FetchResult) -> str:
    return result.text
