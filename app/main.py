"""Serveur web local d'arXivReader (127.0.0.1 uniquement)."""

import asyncio
import base64
import contextlib
import hmac
import json
import logging
import mimetypes
import os
import re
import secrets
import signal
import logging
import threading
import time
import unicodedata
import zipfile
import zlib
from pathlib import Path
from contextlib import asynccontextmanager
from urllib.parse import quote, unquote
from datetime import date

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import (ai, aithemes, alerts, annotations, bibtex, bookjob, check, notesync, safety, citations, crossrefs, db, export, feed, feedprune, folders, fulltext, journals, latexml, library, localpdf, onboarding, profile, providers, related, relatedshare, texfile,
               relevance, search, texexport, updates, zotero)
from .arxiv import ArxivError, ArxivRateLimited, fetch_metadata, paper_key, parse_arxiv_id, strip_subject_class
from .config import HOST, PORT, STATIC, TOKEN, TOKEN_FILE
from .sanitize import clean_stored

# Types des fichiers servis fixés ici : sous Windows, le registre en donne parfois d'autres (.js en
# text/plain), et le navigateur refuse alors de charger les modules de la page
for _type, _extensions in {"text/javascript": (".js", ".mjs"), "text/css": (".css",), "image/svg+xml": (".svg",),
                           "application/json": (".json", ".map"), "font/woff2": (".woff2",), "font/woff": (".woff",), "font/otf": (".otf",),
                           "application/wasm": (".wasm",)}.items():
    for _extension in _extensions:
        mimetypes.add_type(_type, _extension)

ALLOWED_HOSTS = {f"{HOST}:{PORT}", f"localhost:{PORT}"}
ALLOWED_ORIGINS = {f"http://{h}" for h in ALLOWED_HOSTS}
TOKEN_COOKIE = "arxivreader"
CODE_SECONDS = 30  # le temps qu'un navigateur démarre
_codes = {}  # code à usage unique (« /?c= », lanceur ./arxivreader) : fin de validité
PAPER_ID = re.compile(r"[A-Za-z0-9.\-_]+")          # comparés en entier (fullmatch)
ASSET_NAME = re.compile(r"[0-9a-f]{16}(\.[a-z]+)?")

PDF_CSP = "default-src 'self'; frame-ancestors 'self'"
# lecteur PDF (pdf.js, dans un cadre de la page du lecteur) : WebAssembly pour certaines images, polices
# et images construites en mémoire, travailleur pour l'analyse du PDF ; rien hors de 127.0.0.1
PDFJS = "/static/vendor/pdfjs/"
PDFJS_CSP = (
    "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self' data: blob:; connect-src 'self'; worker-src 'self' blob:; "
    "object-src 'none'; base-uri 'none'; frame-ancestors 'self'; form-action 'none'"
)
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; "
    "base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
)


def select_default_assistant():
    """Au lancement : l'assistant par défaut, s'il y en a un, redevient celui utilisé."""
    settings = db.get_settings()
    default = settings.get("aiDefault")
    if default in providers.PROVIDERS and default != settings.get("aiProvider"):
        db.save_settings({"aiProvider": default})


@asynccontextmanager
async def lifespan(_app):
    db.init()
    library.recover_interrupted()
    select_default_assistant()
    _write_token()
    providers.forget_gemini_cli()
    ai.stop_running()
    library.clean_cache()
    texfile.resume()
    # fenêtre du Terminal fermée (./arxivreader) : même arrêt que Ctrl+C, sinon TeX et LaTeXML continueraient
    if hasattr(signal, "SIGHUP") and threading.current_thread() is threading.main_thread() \
            and signal.getsignal(signal.SIGHUP) == signal.SIG_DFL:  # ignoré (nohup) : laissé ignoré
        signal.signal(signal.SIGHUP, lambda *_: os.kill(os.getpid(), signal.SIGTERM))
    # copie du jour, hors de la boucle d'événements (ARXIVREADER_NO_SNAPSHOT=1 pour la couper ; la version d'essai,
    # lancée avec ARXIVREADER_NO_ALERTS, garde la sienne : sa bibliothèque est à part)
    # puis l'élagage du feed, dans le même fil et après la copie : les deux sur la base en même temps se disputeraient
    # son verrou (la copie le garde pendant toute la lecture), et jamais sur la boucle d'événements
    threading.Thread(target=_startup_maintenance, daemon=True).start()
    threading.Thread(target=localpdf.redetect_all, daemon=True).start()  # PDF importés : titre et auteurs relus
    # vérification périodique des auteurs suivis (ARXIVREADER_NO_ALERTS=1 pour la couper, par ex. en test)
    alerts.stop.clear()
    task = None if os.environ.get("ARXIVREADER_NO_ALERTS") else asyncio.create_task(alerts.loop())
    # synchronisation avec Zotero (coupée aussi par ARXIVREADER_NO_ALERTS : jamais pendant les essais)
    zotero.stop.clear()
    syncing = None if os.environ.get("ARXIVREADER_NO_ALERTS") else asyncio.create_task(zotero.loop())
    if os.environ.get("ARXIVREADER_WATCH_PARENT"):
        threading.Thread(target=_watch_parent, args=(os.getppid(),), daemon=True).start()
    yield
    texfile.stop_all()  # TeX et LaTeXML en cours (dans leur propre groupe : ils survivraient au serveur)
    await bookjob.stop_all()  # livre : relectures, résumés des chapitres en cours arrêtés (chapitres finis gardés)
    if syncing:
        zotero.stop.set()  # la synchronisation en cours s'arrête à l'étape suivante
        try:
            await asyncio.wait_for(syncing, 5)
        except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
            pass
    if task:
        alerts.stop.set()  # la vérification en cours s'arrête à l'auteur suivant
        task.cancel()
        try:
            await asyncio.wait_for(task, 5)
        except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
            pass
    if TOKEN:
        TOKEN_FILE.unlink(missing_ok=True)


def _startup_maintenance():
    """Copie du jour (sauf ARXIVREADER_NO_SNAPSHOT), puis élagage du feed : l'élagage se fait même sans copie."""
    if not os.environ.get("ARXIVREADER_NO_SNAPSHOT"):
        _daily_snapshot()
    try:
        feedprune.prune()  # feed et vecteurs anciens (hors ceux gardés) : la base ne grossit plus sans fin
    except Exception:
        logging.getLogger(__name__).warning("élagage du feed impossible", exc_info=True)


def _daily_snapshot():
    try:
        safety.snapshot(db.DB_PATH)
    except Exception as error:  # la copie ne doit jamais gêner l'application
        logging.getLogger("arxivreader").warning("copie quotidienne impossible : %s", error)


def _write_token():
    """Jeton de la session dans la bibliothèque, lisible par l'utilisateur seul : un lanceur qui trouve le serveur déjà
    lancé ouvre la page avec lui."""
    if not TOKEN:
        return
    TOKEN_FILE.unlink(missing_ok=True)
    with os.fdopen(os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as handle:
        handle.write(TOKEN)


def _watch_parent(parent):
    """Application Mac fermée sans avoir pu arrêter le serveur (plantage, arrêt forcé) : il s'arrête aussi."""
    while os.getppid() == parent:
        time.sleep(2)
    os.kill(os.getpid(), signal.SIGTERM)


app = FastAPI(title="arXivReader", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


@app.middleware("http")
async def local_only(request: Request, call_next):
    # Refuse les noms d'hôte étrangers (attaque par « DNS rebinding ») et les requêtes
    # d'écriture venant d'autres sites.
    if request.headers.get("host", "").lower() not in ALLOWED_HOSTS:
        return PlainTextResponse("Forbidden host", status_code=403)
    # Jeton de la session (config.TOKEN) : la fenêtre ouvre « /?t=<jeton> », qui le dépose dans un cookie que seule la
    # page envoie ; l'API le demande ensuite (ou l'en-tête X-ArXivReader-Token, pour les fenêtres elles-mêmes). Un autre
    # programme de l'ordinateur (autre compte, application confinée) n'atteint ni la bibliothèque ni les clés
    if TOKEN:
        given = request.query_params.get("t") if request.url.path == "/" else None
        if given is not None:
            if not _same_token(given):
                return PlainTextResponse("Forbidden token", status_code=403)
            return _with_cookie()
        code = request.query_params.get("c") if request.url.path == "/" else None
        if code is not None:  # code périmé ou déjà servi : la page sans cookie (elle dit que la session a expiré)
            return _with_cookie() if _codes.pop(code, 0) > time.monotonic() else RedirectResponse("/", status_code=303)
        if request.url.path.startswith("/api/"):
            sent = request.cookies.get(TOKEN_COOKIE) or request.headers.get("x-arxivreader-token") or ""
            if not _same_token(sent):
                return PlainTextResponse("Forbidden token", status_code=403)
    # Une page d'un autre site ne peut pas non plus déclencher l'API (même en GET : <img src=…>) ;
    # les navigateurs récents indiquent l'origine de la requête dans Sec-Fetch-Site.
    if request.url.path.startswith("/api/") and request.headers.get("sec-fetch-site") not in (None, "same-origin", "none"):
        return PlainTextResponse("Forbidden site", status_code=403)
    if request.method not in ("GET", "HEAD"):
        origin = request.headers.get("origin")
        if origin is not None and origin not in ALLOWED_ORIGINS:
            return PlainTextResponse("Forbidden origin", status_code=403)
        content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
        # seule exception au JSON : l'envoi d'un PDF de l'ordinateur, sur sa seule adresse
        pdf_upload = request.method == "POST" and request.url.path == "/api/papers/pdf" and content_type == "application/pdf"
        if request.method != "DELETE" and content_type != "application/json" and not pdf_upload:
            return PlainTextResponse("JSON expected", status_code=415)
    response = await call_next(request)
    # le PDF d'un article s'affiche dans un cadre de la page du lecteur (même origine)
    path = request.url.path
    response.headers["Content-Security-Policy"] = PDF_CSP if path.endswith("/pdf") else PDFJS_CSP if path.startswith(PDFJS) else CSP
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


def _with_cookie():
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(TOKEN_COOKIE, TOKEN, httponly=True, samesite="strict", path="/")
    return response


def _same_token(given):
    """Comparaison en temps constant ; en octets : un texte non ASCII (jeton faux) est refusé, pas une erreur."""
    return hmac.compare_digest(given.encode("utf-8", "replace"), TOKEN.encode())


def _failed(error):
    """Service extérieur en échec (arXiv, Semantic Scholar…) : 502, avec le type de l'erreur. Connexion impossible
    ou sans réponse (pas de réseau, adresse introuvable, délai dépassé : Mac qui sort de veille, Wi-Fi qui se reconnecte) : code « offline », que la
    page traduit en clair (et le feed réessaie de lui-même)."""
    if isinstance(error, ArxivRateLimited):  # l'API d'arXiv refuse les requêtes : la page le dit en clair
        return JSONResponse({"code": "arxiv-rate-limited", "error": str(error)}, status_code=502)
    if isinstance(error, (httpx.ConnectError, httpx.TimeoutException)):
        return JSONResponse({"code": "offline", "error": f"{type(error).__name__}: {error}"}, status_code=502)
    return JSONResponse({"error": f"{type(error).__name__}: {error}"}, status_code=502)


def _s2_key(settings=None):
    """Clé Semantic Scholar de l'utilisateur (réglages déjà lus, sinon lus ici), ou None."""
    return (db.get_settings() if settings is None else settings).get("s2ApiKey") or None


def checked_paper(paper_id):
    if not PAPER_ID.fullmatch(paper_id):
        raise HTTPException(400, "Bad paper id")
    paper = db.get_paper(paper_id)
    if paper is None:
        raise HTTPException(404, "Unknown paper")
    return paper


class RelatedRequest(BaseModel):
    query: str
    refresh: bool = False
    kept: bool = False  # seulement un graphe gardé : aucune construction lancée (marques remises à jour)


class ImportRequest(BaseModel):
    query: str
    library: bool = True  # False : « Lire » depuis le feed, sans ajouter à la bibliothèque
    # ce que la page sait déjà de l'article (feed, recherche) : inscrit tout de suite, sans attendre arXiv
    title: str | None = None
    authors: list[str] = []
    abstract: str | None = None
    categories: list[str] = []
    primary_category: str | None = None
    published: str | None = None
    doi: str | None = None
    journal_ref: str | None = None


class LibraryRequest(BaseModel):
    in_library: bool


class PositionRequest(BaseModel):
    anchor: str


class AnnotationRequest(BaseModel):
    kind: str
    target: dict | None = None
    color: str | None = None
    quote: str | None = None
    note: str | None = None
    state: str | None = None
    author: str | None = None  # « claude » : proposée par Claude, acceptée par vous
    image: str | None = None  # zone du PDF : son image (PNG en base64), pour l'onglet Notes
    uid: str | None = None  # annotation remise par « Annuler » : son identité et sa date
    created_at: str | None = None


class SetupRequest(BaseModel):
    provider: str
    step: str  # login (connexion) ou missing (installation)


class LogoutRequest(BaseModel):
    provider: str  # claude, codex


class AppliedRequest(BaseModel):
    applied: bool


class AnnotationUpdate(BaseModel):
    quote: str | None = None  # nom d'un marque-page
    pdf: dict | None = None  # nouvelle place d'un passage surligné du PDF (document recompilé)
    version: int | None = None  # marque-page vérifié sur cette version de l'article
    color: str | None = None
    note: str | None = None
    state: str | None = None
    clear_state: bool = False


class ProofChoice(BaseModel):
    mode: str
    ref: str | None = None
    start: str | None = None
    end: str | None = None


class AIRequest(BaseModel):
    task: str
    target: str | None = None
    quote: str | None = None
    question: str | None = None
    parent_id: int | None = None
    image: str | None = None  # zone du PDF (PNG en base64) : tâches « zone » et « transcribe »
    page: int | None = None  # page de la zone, sinon page du PDF qu'on lit (livre trop long : fenêtre autour d'elle)
    pages: list[dict] = []  # PDF sans texte : [{"page", "image" (JPEG en base64)}] autour de la question
    second: str | None = None  # relecture croisée : l'autre assistant (claude, codex, gemini, local)
    chapter: str | None = None  # résumé ou relecture d'un seul chapitre (livre) ou d'une seule section (article)
    check: int | None = None  # vérifier cette relecture (simple ou croisée) : le même assistant tente de réfuter chaque point grave (ai.verify_review)


class BookRequest(BaseModel):
    task: str  # summary, review
    second: str | None = None  # relecture croisée de chaque chapitre, avec cet assistant
    fresh: bool = False  # refaire aussi les chapitres déjà faits


class BookStopRequest(BaseModel):
    task: str


class FindArxivRequest(BaseModel):
    key: str
    query: str  # lien ou identifiant arXiv collé


class RefreshRequest(BaseModel):
    view: str


class StatusRequest(BaseModel):
    key: str
    status: str | None = None


class LookupRequest(BaseModel):
    text: str


class ProfileItem(BaseModel):
    kind: str
    label: str
    ref: str | None = None
    authors: list[str] | None = None
    year: str | None = None
    text: str | None = None
    only: list[str] | None = None      # auteur suivi : règle contre ses homonymes (retrait annulé)
    excluded: list[str] | None = None


class ResolveRequest(BaseModel):
    kind: str
    query: str


class PrefillRequest(BaseModel):
    owner: str


class OnboardingFind(BaseModel):
    name: str = ""
    identifier: str = ""


class OnboardingPaper(BaseModel):
    arxivId: str
    title: str
    authors: list[str] = []
    year: str | None = None
    categories: list[str] = []
    primary: str | None = None
    abstract: str = ""


class OnboardingSuggest(BaseModel):
    owner: str = ""
    papers: list[OnboardingPaper]


class OnboardingApply(BaseModel):
    owner: str = ""
    papers: list[OnboardingPaper] = []
    categories: list[str] = []
    authors: list[str] = []
    importMine: bool = False


@app.post("/api/launch-code")
async def launch_code():
    """Code à usage unique, demandé avec le jeton, pour ouvrir la page : le jeton lui-même ne passe jamais en argument
    d'un programme, que les autres comptes lisent avec « ps »."""
    now = time.monotonic()
    for old in [code for code, end in _codes.items() if end <= now]:
        del _codes[old]
    code = secrets.token_urlsafe(24)
    _codes[code] = now + CODE_SECONDS
    return PlainTextResponse(code)


@app.get("/api/papers")
def papers():
    # avec, pour chaque article, où en est la lecture (notes, énoncés compris, réponses de Claude)
    notes, answers = annotations.stats(), ai.counts()
    empty = {"highlights": 0, "notes": 0, "done": 0}
    papers = [{**paper, "reading": {**notes.get(paper["id"], empty), "answers": answers.get(paper["id"], 0)}}
              for paper in db.list_papers()]
    # revue de chaque article (arXiv, sinon Semantic Scholar) ; celles qui manquent sont demandées en arrière-plan
    key = lambda paper: relevance.s2_key(paper["arxiv_id"])  # noqa: E731
    journals.annotate(papers, key)
    # (aussi pour un article dont arXiv ne donne qu'un DOI : Semantic Scholar en connaît souvent la revue)
    journals.fetch_later([key(p) for p in papers if not (p.get("journal_ref") or "").strip()], _s2_key())
    return papers



@app.get("/api/papers/relevance")
async def papers_relevance():
    """Pertinence de chaque article de la bibliothèque pour le profil (tri des dossiers)."""
    return await run_in_threadpool(relevance.library_relevance, _s2_key())


@app.get("/api/library/backups")
def library_backups():
    """Dernière copie quotidienne de la base, dossier des copies, récupération éventuelle au démarrage."""
    return safety.status(db.DB_PATH)


@app.get("/api/library/search")
async def library_search(q: str = ""):
    """Recherche dans le texte et les notes des articles de la bibliothèque."""
    return await run_in_threadpool(fulltext.search, q[:300])


async def _import(body):
    """Article inscrit tout de suite, importé en arrière-plan (jamais une longue requête : WebKit pourrait
    l'abandonner) ; le lecteur attend la fin de l'import par demandes successives."""
    known = {"title": (body.title or "").strip()[:1000], "authors": [a[:200] for a in body.authors[:500]], "abstract": (body.abstract or "")[:20000],
             "categories": body.categories[:20], "primary_category": body.primary_category, "published": (body.published or "")[:40],
             "doi": body.doi, "journal_ref": body.journal_ref}
    try:
        return await run_in_threadpool(library.quick_add, body.query, known, body.library)
    except ArxivRateLimited as error:
        return _failed(error)
    except ArxivError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    except Exception as error:  # réseau, page inattendue…
        return _failed(error)


@app.post("/api/papers")
async def add_paper(body: ImportRequest):
    answer = await _import(body)
    if body.library:
        zotero.touch()  # ajouté à la bibliothèque : Zotero sous peu (« Lire » seul : rien)
    return answer


class QuickAddRequest(BaseModel):
    query: str
    title: str | None = None
    authors: list[str] = []
    abstract: str | None = None
    categories: list[str] = []
    primary_category: str | None = None
    published: str | None = None
    doi: str | None = None
    journal_ref: str | None = None


@app.post("/api/papers/quick")
async def quick_add(body: QuickAddRequest):
    """Signet : ajouté à la bibliothèque tout de suite (import en arrière-plan)."""
    known = {"title": (body.title or "").strip()[:1000], "authors": [a[:200] for a in body.authors[:500]], "abstract": (body.abstract or "")[:20000],
             "categories": body.categories[:20], "primary_category": body.primary_category, "published": (body.published or "")[:40],
             "doi": body.doi, "journal_ref": body.journal_ref}
    try:
        paper = await run_in_threadpool(library.quick_add, body.query, known)
    except ArxivRateLimited as error:
        return _failed(error)
    except ArxivError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    except Exception as error:
        return _failed(error)
    zotero.touch()
    return paper


@app.get("/api/papers/{paper_id}")
def paper(paper_id: str):
    checked_paper(paper_id)
    try:
        paper = library.ensure_ready(paper_id, timeout=45)  # ajouté d'un clic, import pas fini : attendu (45 s au plus par demande)
    except Exception as error:
        raise HTTPException(502, f"Import impossible : {error}")
    if paper is None:  # version archivée dont le téléchargement a échoué
        raise HTTPException(404, "Unknown paper")
    db.update_paper(paper_id, opened_at=feed.now())
    if library.missing_assets(paper_id):  # figures manquantes : redemandées en arrière-plan
        threading.Thread(target=library.repair_assets, args=(paper_id,), daemon=True).start()
    # sans texte pour l'assistant (PDF scanné) : la page joint les pages autour de la question
    paper = {**paper, "noText": ai.without_text(paper)}
    if paper.get("archived_of"):  # version archivée : le lecteur indique la dernière version installée
        paper["mainVersion"] = library.main_of(paper)["version"]
    if paper.get("source") in latexml.SOURCES:  # version HTML expérimentale (LaTeXML), si elle est faite et à jour
        paper["html"] = latexml.state(paper)
        if paper["html"] == "ready" and (structure := latexml.structure(paper_id)):
            return {"paper": paper, "structure": _html_structure(paper_id, structure)}
    return {"paper": paper, "structure": library.load_structure(paper_id)}


@app.get("/api/papers/{paper_id}/text")
def paper_share_text(paper_id: str):
    """Texte de l'article pour le bouton « Envoyer à… » de l'onglet IA (copié dans le presse-papiers)."""
    paper = checked_paper(paper_id)
    return {"text": ai.share_text(paper, db.get_settings().get("language", "fr"))}


@app.get("/api/papers/{paper_id}/content")
def content(paper_id: str):
    checked_paper(paper_id)
    library.ensure_ready(paper_id, timeout=45)
    path = library.paper_dir(paper_id) / "content.html"
    if not path.exists():
        path = latexml.html_dir(paper_id) / "content.html"  # version faite par LaTeXML
    if not path.exists():
        raise HTTPException(404, "No HTML version")
    stored = path.read_text(encoding="utf-8")
    cleaned = clean_stored(stored)
    if cleaned is not stored:  # page enregistrée avant le nettoyage : réécrite une fois, lue ensuite sans analyse
        library.write_atomic_bytes(path, cleaned.encode("utf-8"))
    return PlainTextResponse(cleaned)


@app.get("/api/papers/{paper_id}/figures")
def figures(paper_id: str):
    """Figures manquantes et réparation en cours (le lecteur recharge l'article quand elle est finie)."""
    checked_paper(paper_id)
    return {"missing": len(library.missing_assets(paper_id)), "repairing": library.repairing(paper_id)}


@app.get("/api/papers/{paper_id}/assets/{name}")
def asset(paper_id: str, name: str):
    checked_paper(paper_id)
    if not ASSET_NAME.fullmatch(name):
        raise HTTPException(400, "Bad asset name")
    path = library.paper_dir(paper_id) / "assets" / name
    if not path.exists():
        path = latexml.html_dir(paper_id) / "assets" / name  # images de la version faite par LaTeXML
    if not path.exists():
        raise HTTPException(404, "Missing asset")
    return FileResponse(path)


# ---------- Dossiers de la bibliothèque ----------

class FolderRequest(BaseModel):
    name: str
    papers: list[str] = []


class RenameRequest(BaseModel):
    name: str


def checked_folder(folder_id):
    folder = folders.get(folder_id)
    if folder is None:
        raise HTTPException(404, "Unknown folder")
    return folder


@app.get("/api/folders")
def list_folders():
    return folders.list_folders()


@app.post("/api/folders")
def create_folder(body: FolderRequest):
    for paper_id in body.papers:
        checked_paper(paper_id)
    try:
        created = folders.create(body.name, body.papers)
        zotero.touch()
        return created
    except folders.FolderExists as error:
        raise HTTPException(409, str(error))
    except folders.FolderError as error:
        raise HTTPException(400, str(error))


@app.put("/api/folders/{folder_id}")
def rename_folder(folder_id: int, body: RenameRequest):
    checked_folder(folder_id)
    try:
        renamed = folders.rename(folder_id, body.name)
        zotero.touch()
        return renamed
    except folders.FolderExists as error:
        raise HTTPException(409, str(error))
    except folders.FolderError as error:
        raise HTTPException(400, str(error))


@app.delete("/api/folders/{folder_id}")
def delete_folder(folder_id: int):
    checked_folder(folder_id)
    zotero.touch()
    return folders.delete(folder_id)


@app.put("/api/folders/{folder_id}/papers/{paper_id}")
def add_to_folder(folder_id: int, paper_id: str):
    checked_folder(folder_id)
    checked_paper(paper_id)
    zotero.touch()
    return folders.set_member(folder_id, paper_id, True)


@app.delete("/api/folders/{folder_id}/papers/{paper_id}")
def remove_from_folder(folder_id: int, paper_id: str):
    checked_folder(folder_id)
    checked_paper(paper_id)
    zotero.touch()
    return folders.set_member(folder_id, paper_id, False)


@app.put("/api/papers/{paper_id}/library")
def set_library(paper_id: str, body: LibraryRequest):
    checked_paper(paper_id)
    zotero.touch()
    return library.set_in_library(paper_id, body.in_library)


@app.get("/api/papers/{paper_id}/pdf")
def paper_pdf(paper_id: str):
    """PDF de l'article (affiché dans le lecteur) ; téléchargé depuis arXiv la première fois."""
    paper = checked_paper(paper_id)
    try:
        path = library.ensure_pdf(paper)
    except (httpx.HTTPError, ArxivError) as error:  # hors ligne, arXiv en panne : pas un 500 muet
        return _failed(error)
    if path is None:
        raise HTTPException(404, "No PDF")
    return FileResponse(path, media_type="application/pdf")


@app.get("/api/papers/{paper_id}/pages")
def paper_pages(paper_id: str):
    """Endroit du PDF de chaque énoncé et section : {"pages": {id: page}, "tops": {id: hauteur}}."""
    paper = checked_paper(paper_id)
    try:
        pages = library.pdf_pages(paper)
    except (httpx.HTTPError, ArxivError) as error:
        return _failed(error)
    if pages is None:
        raise HTTPException(404, "No PDF")
    return pages


@app.get("/api/papers/{paper_id}/crosslinks")
def crosslinks(paper_id: str):
    """Références de la bibliographie qui sont des articles lus ici (avec leurs énoncés)."""
    checked_paper(paper_id)
    return crossrefs.links(paper_id)


@app.get("/api/papers/{paper_id}/statements/{node_id}")
def statement(paper_id: str, node_id: str):
    paper = checked_paper(paper_id)
    found = crossrefs.statement(paper_id, node_id[:200])
    if found is None:
        raise HTTPException(404, "Unknown statement")
    return {**found, "paper": paper_id, "title": paper["title"]}


@app.get("/api/papers/{paper_id}/annotations")
def list_annotations(paper_id: str):
    checked_paper(paper_id)
    return annotations.list_for(paper_id)


def _same_version(paper_id: str, version: int | None = Header(None, alias="X-ArXivReader-Version")):
    """Écriture d'un lecteur resté ouvert sur une version remplacée depuis (mise à jour dans un autre onglet) : refusée,
    elle irait sur le nouveau texte. (Une note modifiée par son identifiant a suivi son texte : pas de vérification.)"""
    paper = db.get_paper(paper_id)
    if version is not None and paper and paper["version"] != version:
        raise HTTPException(409, "stale_version")


READER_WRITE = [Depends(_same_version)]
log = logging.getLogger(__name__)
PARTIAL_EVERY = 3.0  # secondes entre deux écritures de la réponse reçue (échange en cours)


@app.post("/api/papers/{paper_id}/annotations", dependencies=READER_WRITE)
def add_annotation(paper_id: str, body: AnnotationRequest):
    checked_paper(paper_id)
    try:
        return annotations.create(paper_id, body.kind, body.target, body.color, (body.quote or "")[:5000] or None,
                                  (body.note or "")[:100000] if body.note is not None else None, body.state, body.author,
                                  annotations.png_bytes(body.image), body.uid, body.created_at)
    except ValueError:
        raise HTTPException(400, "Bad annotation")


@app.get("/api/annotations/{annotation_id}/image")
def annotation_image(annotation_id: int):
    """Image d'une zone du PDF (vignette de l'onglet Notes)."""
    item = annotations.get(annotation_id)
    if not item or not annotations.zone_of(item["target"]) or not annotations.image_path(item).exists():
        raise HTTPException(404, "No image")
    return FileResponse(annotations.image_path(item), media_type="image/png", headers={"Cache-Control": "no-store"})


@app.put("/api/annotations/{annotation_id}")
def edit_annotation(annotation_id: int, body: AnnotationUpdate):
    if not annotations.get(annotation_id):
        raise HTTPException(404, "Unknown annotation")
    try:
        return annotations.update(annotation_id, body.color, body.note[:100000] if body.note is not None else None,
                                  body.state, clear_state=body.clear_state,
                                  quote=body.quote[:300] if body.quote is not None else None, version=body.version,
                                  span=body.pdf)
    except ValueError:
        raise HTTPException(400, "Bad annotation")


@app.delete("/api/annotations/{annotation_id}")
def remove_annotation(annotation_id: int):
    annotations.delete(annotation_id)
    return {"ok": True}


@app.put("/api/papers/{paper_id}/proofs/{node_id}", dependencies=READER_WRITE)
def set_proof_location(paper_id: str, node_id: str, body: ProofChoice):
    """Emplacement de la preuve d'un énoncé, indiqué à la main ; renvoie la structure mise à jour."""
    structure = _checked_node(paper_id, node_id)
    ids = [body.ref, body.start, body.end]
    if any(i is not None and not PAPER_ID.fullmatch(i) for i in ids):
        raise HTTPException(400, "Bad element id")
    try:
        annotations.set_proof(paper_id, node_id, body.mode, body.ref, body.start, body.end)
    except ValueError:
        raise HTTPException(400, "Bad proof location")
    return _reanalyze(paper_id, structure)


@app.delete("/api/papers/{paper_id}/proofs/{node_id}", dependencies=READER_WRITE)
def clear_proof_location(paper_id: str, node_id: str):
    structure = _checked_node(paper_id, node_id)
    annotations.clear_proof(paper_id, node_id)
    return _reanalyze(paper_id, structure)


def _html_structure(paper_id, structure):
    """Structure de la page HTML : sections différentes de celles que le serveur connaît, pas de choix qu'il refuserait."""
    known = (library.load_structure(paper_id) or {}).get("sections", [])
    if [s["id"] for s in structure.get("sections", [])] != [s["id"] for s in known]:
        structure["sections"] = []
    return structure


def _html_ready(paper):
    return paper.get("source") in latexml.SOURCES and latexml.state(paper) == "ready"


def _reanalyze(paper_id, structure):
    """Version HTML de LaTeXML affichée : sa structure, refaite sur sa page ; sinon celle de l'article."""
    if _html_ready(checked_paper(paper_id)):
        return _html_structure(paper_id, latexml.reanalyze(paper_id))
    return library.reanalyze(paper_id, structure)


def _checked_node(paper_id, node_id):
    paper = checked_paper(paper_id)
    structure = latexml.structure(paper_id) if _html_ready(paper) else library.load_structure(paper_id)
    if not structure or not any(n["id"] == node_id for n in structure["nodes"]):
        raise HTTPException(404, "Unknown statement")
    return structure


@app.get("/api/ai/status")
async def ai_status(provider: str | None = None):
    """État de l'assistant utilisé, ou de `provider` (réglages : l'assistant qu'on y configure)."""
    if provider is not None and provider not in providers.PROVIDERS:
        raise HTTPException(400, "Unknown assistant")
    return await run_in_threadpool(ai.status, db.get_settings(), provider)


@app.get("/api/ai/running")
async def ai_running():
    """Travaux en cours (réponses de l'assistant, relectures du livre, constructions de liens) : la coque Mac
    prévient avant de quitter. Un travail du livre compte pour un, pas pour chacun de ses chapitres."""
    in_jobs = set()
    jobs = 0
    for job in bookjob.jobs.values():
        if job.running:
            jobs += 1
            in_jobs |= job.open
    answers = [i for i in await run_in_threadpool(ai.running_ids) if i not in in_jobs]
    with related._jobs_lock:
        building = sum(1 for job in related._jobs.values() if job.state == "building")
    return {"answers": len(answers), "jobs": jobs, "related": building, "count": len(answers) + jobs + building}


@app.get("/api/ai/partners")
async def ai_partners():
    """Autres assistants prêts, pour la relecture croisée (aucun : elle n'est pas proposée)."""
    return await run_in_threadpool(ai.partners, db.get_settings())


@app.get("/api/ai/profile")
def ai_profile():
    """Ce que l'IA reçoit du profil avec chaque demande (aperçu dans les réglages)."""
    return {"text": ai.reader_profile()}


@app.post("/api/ai/setup")
def ai_setup(body: SetupRequest):
    """Installation ou connexion de l'assistant : commande prévue d'avance, lancée dans le Terminal."""
    try:
        providers.open_setup(body.provider, body.step, ai.cli_path())
    except ValueError:
        raise HTTPException(400, "Unknown setup step")
    except OSError as error:
        return JSONResponse({"error": str(error)}, status_code=500)
    return {"ok": True}


@app.post("/api/ai/logout")
async def ai_logout(body: LogoutRequest):
    """Déconnexion de Claude ou de Codex (réglages) ; changer de compte : /api/ai/setup, étape « switch »."""
    try:
        await run_in_threadpool(ai.logout, body.provider)
    except ValueError:
        raise HTTPException(400, "Unknown assistant")
    except ai.AIError as error:
        return _failed(error)
    return {"ok": True}


@app.get("/api/papers/{paper_id}/ai")
def list_ai(paper_id: str):
    checked_paper(paper_id)
    return ai.list_for(paper_id)


@app.get("/api/papers/{paper_id}/ai/book")
async def book_jobs(paper_id: str):
    """Livre : état de la relecture et du résumé de tous les chapitres (en cours, ou fini depuis peu ; sinon null).
    async : lu dans la boucle, comme les tâches le modifient (jamais au milieu d'un changement d'état)."""
    checked_paper(paper_id)
    return {task: bookjob.state(paper_id, task) for task in ("summary", "review")}


@app.post("/api/papers/{paper_id}/ai/book", dependencies=READER_WRITE)
async def start_book_job(paper_id: str, body: BookRequest):
    """Livre ou article : relecture ou résumé de tous les chapitres (sections) en parallèle, puis synthèse ; tâche de
    fond (bookjob)."""
    paper = checked_paper(paper_id)
    structure = await run_in_threadpool(library.load_structure, paper_id) or {}
    settings = db.get_settings()
    model = ai.current_model(settings)
    if body.task not in ("summary", "review"):
        return JSONResponse({"error": "Unknown task"}, status_code=400)
    if len(ai.parts_of(structure)) < 2:
        return JSONResponse({"error": "Nothing to split"}, status_code=400)
    second = None
    if body.second is not None:
        if body.task != "review" or body.second not in providers.PROVIDERS or body.second == providers.provider_of(model):
            return JSONResponse({"error": "Bad cross-review"}, status_code=400)
        second = ai.model_of(body.second, settings)
    try:
        job = bookjob.start(paper, structure, body.task, model, second, settings.get("language", "fr"), body.fresh)
    except ai.AIError as error:
        return JSONResponse({"error": str(error)}, status_code=409)
    return job.state()


@app.post("/api/papers/{paper_id}/ai/book/stop")
async def stop_book_job(paper_id: str, body: BookStopRequest):
    checked_paper(paper_id)
    return await bookjob.stop(paper_id, body.task)


@app.post("/api/papers/{paper_id}/ai", dependencies=READER_WRITE)
async def ask_ai(paper_id: str, body: AIRequest):
    """Réponse de Claude en direct : une ligne JSON par morceau de texte, puis l'échange enregistré."""
    paper = checked_paper(paper_id)
    structure = await run_in_threadpool(library.load_structure, paper_id) or {}  # ré-analyse éventuelle hors de la boucle
    settings = db.get_settings()
    parent = ai.get(body.parent_id) if body.parent_id else None
    if parent and parent["paper_id"] != paper_id:
        parent = None
    quote = (body.quote or "")[:20000] or None
    question = (body.question or "")[:20000] or None
    target = (body.target or "")[:200] or None
    try:
        image = annotations.png_bytes(body.image)
    except ValueError:
        return JSONResponse({"error": "Bad image"}, status_code=400)
    zone = {"page": max(1, body.page or 1)} if image else None
    try:
        pages = ai.context_pages(body.pages, body.page) if body.task != "transcribe" else []
    except ValueError:
        return JSONResponse({"error": "Bad page image"}, status_code=400)
    try:
        model = ai.current_model(settings)
        cross = body.second is not None
        checked = None  # relecture à vérifier
        if body.check is not None:
            checked = ai.get(body.check)
            if (body.task != "review" or cross or body.chapter or body.parent_id or not checked or checked["paper_id"] != paper_id
                    or checked["task"] != "review" or checked["parent_id"] is not None or checked["status"] != "done"
                    or not (checked["answer"] or "").strip()):
                raise ai.AIError("Bad review to check")
            if checked["target"] == ai.BOOK and structure.get("chapters"):  # synthèse d'un livre : faite d'après les chapitres
                raise ai.AIError("Check the review of each chapter instead")
            target = checked["target"]  # rangée à la même place que la relecture vérifiée
            body.chapter = target if target in {c["id"] for c in ai.parts_of(structure)} else None
        chapter = body.chapter or None
        if chapter and (body.task not in ("summary", "review") or chapter not in {c["id"] for c in ai.parts_of(structure)}):
            raise ai.AIError("Unknown chapter")
        if chapter:
            target = chapter  # gardé avec l'échange : le document de ce chapitre
        if cross and (body.task != "review" or body.second not in providers.PROVIDERS or body.second == providers.provider_of(model)):
            raise ai.AIError("Bad cross-review")
        if image and not ai.reads_images(model):
            raise ai.AIError("This assistant cannot read images")
        if not ai.reads_images(model) and not (cross or checked):
            pages = []  # sans images : la question part sans les pages (comme avant)
        if checked:  # deux demandes : réfutation des points graves, puis relecture finale (ai.verify_review)
            checker, effort = await run_in_threadpool(ai.verifier, model, settings)
            events = ai.verify_review(paper, structure, checked, model, checker, settings.get("language", "fr"), pages,
                                      chapter, effort=effort)
        elif cross:  # quatre demandes, préparées au fil de la relecture (ai.cross_review)
            events = ai.cross_review(paper, structure, model, ai.model_of(body.second, settings), settings.get("language", "fr"),
                                     pages, chapter)
        else:
            # mémoire de la conversation : les échanges précédents du fil (Questions, ou ce résumé, cette relecture)
            history = await run_in_threadpool(ai.thread_history, paper_id, parent, body.task)
            seen, flags = {}, {}
            system, prompt = await run_in_threadpool(ai.build_prompt, paper, structure, body.task, target, quote, question,
                                                     parent, settings.get("language", "fr"), ai.paper_limit(model), zone,
                                                     [number for number, _ in pages], max(1, body.page) if body.page else None,
                                                     chapter=chapter, history=history, coverage=seen)

            async def single():
                if seen:
                    yield {"coverage": seen}
                async for text in ai.stream_answer(system, prompt, model, image, [data for _, data in pages], flags):
                    yield {"delta": text}
                if flags.get("cut"):
                    yield {"cut": True}
                if flags.get("lowered"):
                    yield {"lowered": flags["lowered"]}
            events = single()
    except ai.AIError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    exchange = ai.create(paper_id, body.task, target, quote, question, parent["id"] if parent else None, model, image)

    async def lines():
        answer, steps, coverage, cut, lowered = [], [], None, False, None
        status = "stopped"  # si la page interrompt la réponse
        saved = time.monotonic()
        try:
            yield json.dumps({"exchange": exchange}) + "\n"
            async with contextlib.aclosing(events) as stream:
                async for event in stream:
                    if "delta" in event:
                        answer.append(event["delta"])
                    if "step" in event:
                        steps.append(event["step"])
                    coverage = event.get("coverage") or coverage
                    cut = cut or bool(event.get("cut"))
                    lowered = event.get("lowered") or lowered
                    if time.monotonic() - saved >= PARTIAL_EVERY:  # un plantage ou une fenêtre fermée garde ce qui est reçu
                        saved = time.monotonic()
                        try:  # simple point de reprise : un verrou SQLite ne doit pas faire perdre la réponse
                            await run_in_threadpool(ai.save_partial, exchange["id"], "".join(answer), steps, coverage)
                        except Exception:  # noqa: BLE001
                            log.warning("ai partial save failed", exc_info=True)
                    yield json.dumps(event) + "\n"
            status = "done"
        except ai.AIError as error:
            status = "error"
            yield json.dumps({"error": str(error), "code": error.code}) + "\n"
        except Exception as error:  # noqa: BLE001 — sinon l'échec serait enregistré comme un arrêt demandé par la page
            log.exception("ai exchange")
            status = "error"
            yield json.dumps({"error": str(error) or type(error).__name__, "code": "other"}) + "\n"
        finally:
            final = ai.finish(exchange["id"], "".join(answer), status, steps, card=bool(chapter) and body.task == "review" and not cut,
                              coverage=coverage, cut=cut, lowered=lowered)
        yield json.dumps({"done": True, "exchange": final}) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})


@app.get("/api/ai/{exchange_id}/export")
def export_ai(exchange_id: int):
    exchange = ai.get(exchange_id)
    if not exchange:
        raise HTTPException(404, "Unknown exchange")
    paper = checked_paper(exchange["paper_id"])
    structure = library.load_structure(paper["id"]) or {}
    return {"text": ai.export_text(exchange, paper, structure, db.get_settings().get("language", "fr"))}


@app.put("/api/ai/{exchange_id}/applied")
def set_applied(exchange_id: int, body: AppliedRequest):
    if not ai.get(exchange_id):
        raise HTTPException(404, "Unknown exchange")
    return ai.set_applied(exchange_id, body.applied)


@app.get("/api/ai/{exchange_id}/image")
def ai_image(exchange_id: int):
    """Image de la zone du PDF sur laquelle portait une question."""
    exchange = ai.get(exchange_id)
    if not exchange or not ai.image_path(exchange).exists():
        raise HTTPException(404, "No image")
    return FileResponse(ai.image_path(exchange), media_type="image/png", headers={"Cache-Control": "no-store"})


@app.delete("/api/ai/{exchange_id}")
def remove_ai(exchange_id: int):
    ai.delete(exchange_id)
    return {"ok": True}


@app.put("/api/papers/{paper_id}/position", dependencies=READER_WRITE)
def save_position(paper_id: str, body: PositionRequest):
    checked_paper(paper_id)
    db.update_paper(paper_id, position=body.anchor[:200])
    return {"ok": True}


@app.post("/api/papers/pdf")
async def import_local_pdf(request: Request):
    """PDF de l'ordinateur (corps : le fichier, en application/pdf ; nom dans l'en-tête X-Filename) : article de la
    bibliothèque. Sa version arXiv est cherchée ensuite (GET …/arxiv-match), pour répondre tout de suite.
    Choisi dans la fenêtre de l'application (Mac, Windows) : son chemin (?path=…) au lieu du fichier."""
    check = request.query_params.get("check") == "1"  # PDF d'arXiv : la page propose d'abord la version arXiv
    if request.query_params.get("path"):
        path = Path(request.query_params["path"]).expanduser()
        try:
            if path.suffix.lower() != ".pdf" or path.stat().st_size > localpdf.MAX_BYTES:
                raise HTTPException(400, "PDF: not a PDF, or too large")
            data, filename = path.read_bytes(), path.name
        except OSError:
            raise HTTPException(400, "PDF: file not found")
    else:
        if int(request.headers.get("content-length") or 0) > localpdf.MAX_BYTES:
            raise HTTPException(413, "PDF too large")
        chunks, size = [], 0
        async for chunk in request.stream():  # taille comptée en lisant (un envoi « chunked » n'annonce pas sa longueur)
            size += len(chunk)
            if size > localpdf.MAX_BYTES:
                raise HTTPException(413, "PDF too large")
            chunks.append(chunk)
        filename = unquote(request.headers.get("x-filename", ""))[:300]
        data = b"".join(chunks)
    known = db.get_paper(localpdf.paper_id(data)) is not None
    try:
        found = await run_in_threadpool(localpdf.import_pdf, data, filename, check)
    except localpdf.PdfError as error:
        raise HTTPException(400, f"PDF: {error}")
    if "arxivId" in found:
        return {"paper": None, "arxiv": found}
    return {"paper": found, "created": not known}  # nouveau : la page fait vérifier titre et auteurs


class TexImport(BaseModel):
    path: str
    pdf: str | None = None


@app.post("/api/papers/tex")
async def import_tex_file(body: TexImport):
    """Fichier principal d'un document TeX de l'ordinateur (chemin choisi dans la fenêtre de l'application) : compilé
    en arrière-plan, puis article de la bibliothèque. Renvoie {"job"} ; la page suit GET /api/tex/job/<job>, dont le
    résultat est {"paper", "report"} (paper None sans PDF : le bilan dit pourquoi)."""
    try:
        pid = texfile.paper_id(texfile.main_file(body.path))
    except (texfile.TexError, OSError) as error:
        raise HTTPException(400, f"TeX: {error}")
    _started(texfile.start(pid, texfile.import_tex, body.path, body.pdf))
    return {"job": pid}


def _started(started):
    if not started:  # une autre compilation de ce document est en cours : celle-ci n'est pas faite
        raise HTTPException(409, "A compilation of this document is already running: try again when it ends")


def _tex_paper(paper_id, compiling=False):
    if not texfile.is_tex_file(checked_paper(paper_id)):
        raise HTTPException(400, "Not a TeX file")
    if compiling and texfile.job(latexml.job_id(paper_id)).get("running"):  # LaTeXML lit le .bbl de la compilation
        raise HTTPException(409, "The HTML version is being made: try again when it ends")


@app.post("/api/papers/{paper_id}/recompile")
def recompile_tex(paper_id: str):
    """Source relue et recompilée en arrière-plan (fichier TeX de l'ordinateur) : {"job"}, comme l'import."""
    _tex_paper(paper_id, compiling=True)
    try:
        texfile.check_recompile(paper_id)
    except texfile.TexError as error:
        raise HTTPException(400, f"TeX: {error}")
    _started(texfile.start(paper_id, texfile.recompile, paper_id))
    return {"job": paper_id}


class BibChoice(BaseModel):
    name: str
    path: str


@app.post("/api/papers/{paper_id}/bib")
def choose_bib(paper_id: str, body: BibChoice):
    """.bib introuvable choisi à la main : retenu, puis recompilation en arrière-plan ({"job"}, comme l'import)."""
    _tex_paper(paper_id, compiling=True)
    try:
        texfile.check_bib(body.path)
    except texfile.TexError as error:
        raise HTTPException(400, f"TeX: {error}")
    _started(texfile.start(paper_id, texfile.choose_bib, paper_id, body.name[:300], body.path))
    return {"job": paper_id}


@app.get("/api/papers/{paper_id}/texfile")
def tex_report(paper_id: str):
    """Bilan de la dernière compilation d'un fichier TeX (vérifications du lecteur)."""
    _tex_paper(paper_id)
    return {"report": texfile.report(paper_id)}


@app.get("/api/tex/job/{job_id}")
def tex_job(job_id: str):
    """Compilation en cours ou finie : {"running"}, puis {"result": {"paper", "report"}} ou {"error"}."""
    if not PAPER_ID.fullmatch(job_id):
        raise HTTPException(400, "Bad job id")
    return texfile.job(job_id)


@app.get("/api/tex/tools")
def tex_tools():
    return {"tools": {**texfile.tools(), "latexmlc": latexml.find()}}


@app.get("/api/papers/{paper_id}/html")
def html_status(paper_id: str):
    """Version HTML expérimentale (LaTeXML) : {"state": none|running|ready|stale|failed, "installed", "error"}."""
    paper = checked_paper(paper_id)
    if paper.get("source") not in latexml.SOURCES:
        raise HTTPException(400, "No TeX source")
    return latexml.status(paper)


@app.post("/api/papers/{paper_id}/html")
def make_html(paper_id: str):
    """Conversion par LaTeXML en arrière-plan : {"job"} (la page suit GET /api/tex/job/<job>)."""
    paper = checked_paper(paper_id)
    if paper.get("source") not in latexml.SOURCES:
        raise HTTPException(400, "No TeX source")
    if not latexml.find():
        raise HTTPException(400, "LaTeXML is not installed")
    if texfile.job(paper_id).get("running"):  # recompilation en cours : la version HTML serait aussitôt périmée
        raise HTTPException(409, "A compilation of this document is already running: try again when it ends")
    job = latexml.job_id(paper_id)
    _started(texfile.start(job, latexml.convert, paper_id))
    return {"job": job}


@app.get("/api/papers/{paper_id}/arxiv-match")
def pdf_arxiv_match(paper_id: str):
    """Version arXiv d'un PDF importé ({"arxiv": {...}} ou {"arxiv": None}) : la page la propose."""
    paper = checked_paper(paper_id)
    if not localpdf.is_local(paper):
        return {"arxiv": None}
    try:
        return {"arxiv": localpdf.arxiv_match(paper, _s2_key())}
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return {"arxiv": None}  # réseau, Semantic Scholar : rien à proposer


class ReferenceLookup(BaseModel):
    text: str = ""
    title: str = ""
    doi: str = ""


@app.post("/api/references/arxiv")
def reference_arxiv(body: ReferenceLookup):
    """Référence de la bibliographie d'un article : sa version arXiv (Semantic Scholar), pour la page Recherche
    (« Chercher sur arXiv ») ; sans réseau ou sans résultat, titre et premier auteur devinés."""
    text, title, doi = body.text[:2000], body.title[:500], body.doi.strip()[:200]
    try:
        return localpdf.reference_arxiv(text, title, doi, _s2_key())
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):  # réponse d'une autre forme
        return {"arxivId": None, "title": (title or localpdf.guess_title(text))[:300], "author": localpdf.first_author(text)[:100]}


@app.post("/api/references/zbmath")
def reference_zbmath(body: ReferenceLookup):
    """Référence de la bibliographie d'un article dans zbMATH (lien « zbMATH », demandé au survol) : la page du
    document s'il est trouvé sûrement, sinon la recherche de zbMATH déjà remplie ; sans réseau, cette recherche."""
    text, title = body.text[:2000], body.title[:500]
    try:
        return localpdf.reference_zbmath(text, title)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return {"zbl": None, "url": localpdf.zbmath_search(text, title)}


class PaperMeta(BaseModel):
    title: str
    authors: list[str] = []


@app.put("/api/papers/{paper_id}/meta")
def paper_meta(paper_id: str, body: PaperMeta):
    """Titre et auteurs d'un PDF importé (lus dans le fichier, parfois mal : corrigés à la main)."""
    checked_paper(paper_id)
    try:
        return localpdf.update_meta(paper_id, body.title, body.authors)
    except localpdf.PdfError as error:
        raise HTTPException(400, str(error))


@app.post("/api/papers/{paper_id}/refresh")
def refresh(paper_id: str):
    """Mise à jour (dernière version d'arXiv) en arrière-plan ; la page suit GET …/importing jusqu'à la fin."""
    paper = checked_paper(paper_id)
    if not paper.get("arxiv_id"):
        raise HTTPException(400, "Imported PDF or TeX file: nothing to update from arXiv")
    if paper.get("archived_of"):
        raise HTTPException(400, "Archived version: nothing to update")
    library.update_in_background(paper_id)  # un article seulement lu le reste (place gardée)
    return {"started": True}


def _arxiv_paper(paper_id):
    paper = checked_paper(paper_id)
    if not paper.get("arxiv_id"):
        raise HTTPException(400, "Imported PDF or TeX file: no arXiv versions")
    return paper


@app.get("/api/papers/{paper_id}/versions")
def paper_versions(paper_id: str):
    """Versions de l'article (dernière version sur arXiv : une requête, gardée une heure) ; hors ligne, celles d'ici."""
    return library.versions_of(_arxiv_paper(paper_id))


@app.post("/api/papers/{paper_id}/versions/{version}")
def open_paper_version(paper_id: str, version: int):
    """Version à lire : tout de suite si elle est ici, sinon mise à jour ou téléchargement en arrière-plan."""
    paper = _arxiv_paper(paper_id)
    if version < 1:
        raise HTTPException(400, "Bad version")
    try:
        return library.open_version(paper, version)
    except ValueError as error:
        raise HTTPException(400, str(error))
    except ArxivError as error:  # dernière version inconnue (arXiv injoignable, ou l'API et l'OAI-PMH refusent)
        return JSONResponse({"code": "offline", "error": str(error)}, status_code=502)


@app.get("/api/papers/{paper_id}/importing")
def paper_importing(paper_id: str):
    checked_paper(paper_id)
    return {"running": library.importing(paper_id)}


@app.delete("/api/papers/{paper_id}")
def remove(paper_id: str):
    zotero.touch()  # effacé : retiré des collections Zotero au prochain passage
    checked_paper(paper_id)
    library.remove_paper(paper_id)
    return {"ok": True}


@app.get("/api/feed")
async def feed_items(view: str = "arxiv", day: str | None = None):
    settings = db.get_settings()
    days = feed.known_days()
    if view == "arxiv" and day:
        try:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                raise ValueError(day)
            date.fromisoformat(day)
        except ValueError:
            raise HTTPException(400, "Bad day")
        # jour pas encore chargé, ou chargé sans les nouvelles versions alors que l'OAI-PMH peut les donner
        stale = day in (settings.get("feed.partialDays") or []) and feed.oai_available(day)
        if day not in days and day > max(days, default="") and day <= feed.now()[:10]:
            # jour plus récent que tout ce qui est en base : sans doute celui du flux RSS (rapide), d'abord
            try:
                await run_in_threadpool(feed.refresh_arxiv, settings.get("feedCategories") or None, _s2_key(settings))
                days = feed.known_days()
            except Exception:
                pass  # flux indisponible : par l'OAI-PMH ou l'API ci-dessous
        if (day not in days or stale) and day <= feed.now()[:10]:
            try:
                await run_in_threadpool(feed.fetch_day, day, settings.get("feedCategories") or None,
                                        _s2_key(settings))
            except httpx.TimeoutException:
                return JSONResponse({"error": "arxiv-timeout"}, status_code=504)
            except Exception as error:
                return _failed(error)
            days = feed.known_days()
    latest = max((d for d, n in days.items() if n), default=None)
    settings = db.get_settings()
    return {
        "day": day or latest,
        # jour lu par l'API de recherche d'arXiv : sans les nouvelles versions
        "partial": (day or latest) in (settings.get("feed.partialDays") or []),
        "latestDay": latest,
        "days": days,
        "items": await run_in_threadpool(feed.list_items, view, ["new", "cross", "replace", "replace-cross"], day),
        "refreshed": {"arxiv": settings.get("feed.arxivRefreshed"), "recommended": settings.get("feed.s2Refreshed")},
        "seeds": settings.get("feed.s2Seeds"),
        "categories": settings.get("feedCategories") or feed.FEED_CATEGORIES,
    }


@app.get("/api/feed/new-versions")
def feed_new_versions(force: bool = False):
    return {"items": library.new_versions(force)}


@app.post("/api/feed/refresh")
async def feed_refresh(body: RefreshRequest):
    settings = db.get_settings()
    try:
        if body.view == "recommended":
            count = await run_in_threadpool(feed.refresh_recommendations, _s2_key(settings))
        else:
            count = await run_in_threadpool(feed.refresh_arxiv, settings.get("feedCategories") or None,
                                            _s2_key(settings))
            # citations de vos articles (une fois par jour au plus), en arrière-plan : le feed n'attend pas
            threading.Thread(target=_quietly, args=(citations.check, _s2_key(settings)), daemon=True).start()
    except feed.FeedError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    except httpx.TimeoutException:
        return JSONResponse({"error": "arxiv-timeout"}, status_code=504)
    except Exception as error:  # réseau
        return _failed(error)
    return {"count": count}


def _quietly(function, *args):
    try:
        function(*args)
    except Exception as error:  # tâche de fond : un échec se rattrape au prochain passage, mais reste dans server.log
        log.warning("tâche de fond %s impossible : %s", getattr(function, "__name__", function), error)


class SearchTerm(BaseModel):
    field: str = "all"
    value: str = ""
    op: str = "and"


class SearchRequest(BaseModel):
    terms: list[SearchTerm] = []
    categories: list[str] = []
    cross: bool = True
    dates: dict = {}
    sort: str = "relevance"
    page: int = 0


def _related_view(view):
    """État d'une construction pour la page ; graphe fini : marqué (articles de la bibliothèque)."""
    if view.get("graph"):
        view = {**view, "graph": related.annotate(view["graph"])}
    return view


@app.post("/api/related")
async def related_papers(body: RelatedRequest):
    """Papiers liés à un article arXiv (onglet « Papiers liés »), d'après Semantic Scholar : le graphe gardé, ou une
    construction lancée en arrière-plan, que la page suit (/api/related/status) et peut annuler (/api/related/cancel).
    Aucune requête n'attend la construction (elle peut durer plusieurs minutes sans clé d'API)."""
    try:
        arxiv_id, _ = parse_arxiv_id(body.query[:500])
    except ArxivError:
        return JSONResponse({"error": "bad-id", "code": "bad-id"}, status_code=400)
    view = await run_in_threadpool(related.start, arxiv_id, _s2_key(), body.refresh, body.kept)
    return await run_in_threadpool(_related_view, view)


@app.get("/api/related/status")
async def related_status(id: str):
    return await run_in_threadpool(_related_view, related.status(id[:100]))


class RelatedThemes(BaseModel):
    arxivId: str
    model: str
    language: str = "fr"  # langue des noms de thèmes (fr, en)


def _valid_model(model):
    """Modèle demandé par la page : un nom de modèle Claude, codex, gemini ou local:<nom> (comme ceux que l'enregistrent les échanges)."""
    return providers.valid_model_name(model) or (isinstance(model, str) and model.startswith("local:") and 6 < len(model) <= 200)


@app.post("/api/related/themes")
async def related_themes(request: Request, body: RelatedThemes):
    """Thèmes du graphe choisis et nommés par l'assistant IA, à la demande de la page (une seule requête à l'assistant,
    qui peut durer plusieurs minutes : rien n'est bloqué pendant ce temps, et une page qui renonce l'abandonne).
    Réponse en NDJSON : une ligne vide toutes les THEMES_KEEPALIVE secondes (WebKit abandonne une requête restée
    environ une minute sans rien recevoir, MAINTENANCE §9), puis une ligne {"graph"} (avec « aiThemes ») ou
    {"error", "code"}. Les refus immédiats (assistant inconnu, graphe absent) restent des réponses JSON ordinaires."""
    if not _valid_model(body.model):
        return JSONResponse({"error": "Unknown assistant"}, status_code=400)
    arxiv_id = related.normalize(body.arxivId[:100])
    graph = await run_in_threadpool(related.kept, arxiv_id)
    if graph is None:
        return JSONResponse({"error": "No kept graph", "code": "no-graph"}, status_code=404)
    graph = await run_in_threadpool(related.annotate, graph)  # thèmes automatiques : indice donné à l'assistant
    language = body.language if body.language in aithemes.LANGUAGES else db.get_settings().get("language", "fr")
    current = lambda: run_in_threadpool(lambda: (related.kept(arxiv_id) or {}).get("builtAt"))  # noqa: E731

    async def lines():
        # page partie (bouton « Annuler », onglet fermé) : Starlette annule ce générateur, et `finally` arrête la demande
        work = asyncio.ensure_future(aithemes.generate(arxiv_id, graph, body.model, language, current=current))
        try:
            while not (await asyncio.wait({work}, timeout=THEMES_KEEPALIVE))[0]:
                yield "\n"
            try:
                done = work.result()
            except ai.AIError as error:
                yield json.dumps({"error": str(error), "code": error.code}) + "\n"
                return
            except Exception as error:  # noqa: BLE001
                log.exception("ai themes")
                yield json.dumps({"error": str(error) or type(error).__name__, "code": "other"}) + "\n"
                return
            if done is None:
                yield json.dumps({"error": "Cancelled", "code": "cancelled"}) + "\n"
                return
            yield json.dumps({"graph": await run_in_threadpool(related.annotate, graph)}) + "\n"
        finally:
            work.cancel()

    return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})


THEMES_KEEPALIVE = 10  # secondes entre deux lignes vides de /api/related/themes


class RelatedCancel(BaseModel):
    id: str


@app.post("/api/related/cancel")
def related_cancel(body: RelatedCancel):
    return related.cancel(body.id[:100])


@app.get("/api/related/share")
async def related_share(id: str, source: str = "ai", language: str = "", pinned: str = ""):
    """Graphe gardé mis en Markdown pour une conversation avec une IA (bouton « Copier pour une IA ») : thèmes tels que la
    page les montre (`source` : ai ou auto), articles, et une sélection avec résumés (relatedshare.py). Rien n'est envoyé
    à une IA : la page copie le texte, l'utilisateur le colle où il veut. Résumés demandés à arXiv et Semantic Scholar ;
    fiches contrôlées sur OpenAlex (crosscheck.py). `pinned` : articles épinglés par le lecteur (identifiants séparés par
    des virgules), toujours dans la sélection."""
    graph = await run_in_threadpool(related.kept, related.normalize(id[:100]))
    if graph is None:
        return JSONResponse({"error": "No kept graph", "code": "no-graph"}, status_code=404)
    graph = await run_in_threadpool(related.annotate, graph)
    settings = db.get_settings()
    language = language if language in relatedshare.TEXT else settings.get("language", "fr")
    pins = [p for p in pinned[:20000].split(",") if p and len(p) <= 100][:200]
    return await run_in_threadpool(relatedshare.markdown, graph, "auto" if source == "auto" else "ai", language, _s2_key(settings), pins)


@app.post("/api/search")
async def search_arxiv(body: SearchRequest):
    """Recherche dans tout arXiv (pas seulement la bibliothèque) : résultats présentés comme le feed."""
    try:
        return await run_in_threadpool(search.search, [t.model_dump() for t in body.terms[:10]], body.categories[:20],
                                       body.cross, body.dates, body.sort, body.page, _s2_key())
    except search.SearchError as error:
        raise HTTPException(400, str(error))
    except Exception as error:  # réseau, arXiv indisponible
        return _failed(error)


@app.put("/api/feed/status")
def feed_status(body: StatusRequest):
    feed.set_status(body.key[:100], body.status)
    return {"ok": True}


@app.post("/api/feed/arxiv")
async def find_arxiv(body: FindArxivRequest):
    """Version arXiv d'une recommandation qui n'en a pas, d'après le lien donné."""
    item = feed.get_item(body.key[:100])
    if item is None or not item["key"].startswith("s2:"):
        raise HTTPException(404, "Unknown recommendation")
    try:
        arxiv_id, _ = parse_arxiv_id(body.query[:500])
        meta = await run_in_threadpool(fetch_metadata, arxiv_id)  # l'article existe bien
    except ArxivRateLimited as error:
        return _failed(error)
    except ArxivError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    except Exception as error:  # réseau
        return _failed(error)
    feed.link_arxiv(item["key"], arxiv_id)
    return {"arxiv_id": arxiv_id, "title": meta.title}  # titre montré pour vérifier qu'on a relié le bon article


@app.get("/api/alerts")
def get_alerts():
    return {"unseen": alerts.unseen()}


class SeenRequest(BaseModel):
    keys: list[str]


@app.get("/api/check")
def check_report():
    """Dernier rapport de la vérification des services (tâche hebdomadaire ou ./arxivreader check), en texte à copier ;
    page #/check, ouverte d'un clic sur sa notification."""
    try:
        report = json.loads(check.REPORT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        report = None
    if not isinstance(report, dict):
        return {"checkedAt": None, "text": ""}
    return {"checkedAt": report.get("checkedAt"), "text": check.text(report)}


@app.get("/api/updates")
def get_updates():
    return updates.state()


@app.post("/api/updates/check")
def check_updates():
    return updates.state(force=True)


class DismissRequest(BaseModel):
    version: str


@app.post("/api/updates/dismiss")
def dismiss_update(body: DismissRequest):
    if not updates.parse(body.version):
        raise HTTPException(400, "Bad version")
    updates.dismiss(body.version)
    return updates.state()


@app.post("/api/alerts/seen")
def alerts_seen(body: SeenRequest):
    alerts.mark_seen([key[:100] for key in body.keys[:500]])
    return {"unseen": alerts.unseen()}


@app.post("/api/lookup")
async def lookup(body: LookupRequest):
    try:
        return await run_in_threadpool(feed.lookup_ids, body.text[:2_000_000])
    except Exception as error:
        return _failed(error)


@app.get("/api/profile")
def get_profile():
    positives, *_ = relevance.profile_documents()
    return {"items": profile.list_items(), "owner": db.get_settings().get("profileOwner", ""),
            "references": sum(1 for d in positives if d.get("reference"))}


@app.post("/api/profile/items")
async def add_profile_item(body: ProfileItem):
    ref = (body.ref or "")[:200] or None
    try:
        profile.add_item(body.kind, body.label[:400], ref, body.authors, body.year, (body.text or "")[:20000] or None,
                         only=(body.only or [])[:40], excluded=(body.excluded or [])[:500])
    except ValueError:
        raise HTTPException(400, "Bad profile item")
    key = relevance.s2_key(None, ref) if ref else None
    if key:  # vecteur de sens tout de suite, pour que le tri en tienne compte
        try:
            await run_in_threadpool(relevance.fetch_embeddings, [key], _s2_key())
        except Exception:
            pass
    return await run_in_threadpool(get_profile)


@app.delete("/api/profile/items/{item_id}")
def remove_profile_item(item_id: int):
    profile.remove_item(item_id)
    alerts.forget_unfollowed()  # auteur retiré : ses articles quittent aussitôt la section « auteurs suivis »
    return get_profile()


class AuthorRule(BaseModel):
    only: list[str] | None = None  # catégories où suivre l'auteur ([] : toutes)
    exclude: str | None = None     # article écarté : « pas cette personne »


@app.put("/api/profile/items/{item_id}/rule")
def author_rule(item_id: int, body: AuthorRule):
    """Homonymes d'un auteur suivi : catégories gardées, article écarté."""
    try:
        profile.set_author_rule(item_id, body.only, (body.exclude or "")[:100] or None)
    except ValueError:
        raise HTTPException(400, "Bad rule")
    return get_profile()


@app.get("/api/profile/items/{item_id}/categories")
def author_categories(item_id: int, paper: str | None = None):
    """Catégories de ses articles gardés, et celles de l'article qu'on écarte (fenêtre « pas cette personne »)."""
    try:
        return profile.author_categories(item_id, (paper or "")[:100] or None)
    except ValueError:
        raise HTTPException(404, "Unknown followed author")


@app.post("/api/profile/resolve")
async def resolve_profile_item(body: ResolveRequest):
    try:
        return await run_in_threadpool(profile.resolve, body.kind, body.query[:500], _s2_key())
    except Exception as error:
        return _failed(error)


@app.post("/api/profile/prefill")
async def prefill_profile(body: PrefillRequest):
    db.save_settings({"profileOwner": body.owner.strip()[:200]})
    try:
        await run_in_threadpool(profile.prefill, body.owner.strip(), _s2_key())
    except Exception as error:
        return _failed(error)
    return get_profile()


# ---- Assistant de premier lancement ----

def _onboarding_error(error):
    if isinstance(error, onboarding.OnboardingError):
        return JSONResponse({"code": error.code, "error": error.code}, status_code=400)
    return JSONResponse({"code": "network", "error": f"{type(error).__name__}"}, status_code=502)


@app.post("/api/onboarding/find")
async def onboarding_find(body: OnboardingFind):
    try:
        return await run_in_threadpool(onboarding.find, body.name[:200], body.identifier[:300])
    except (onboarding.OnboardingError, httpx.HTTPError) as error:
        return _onboarding_error(error)


@app.post("/api/onboarding/suggest")
async def onboarding_suggest(body: OnboardingSuggest):
    papers = [{**p.model_dump(), "authors": p.authors[:2000]} for p in body.papers[:200]]
    return await run_in_threadpool(onboarding.suggest, papers, body.owner[:200], _s2_key())


@app.post("/api/onboarding/apply")
def onboarding_apply(body: OnboardingApply):
    categories = [c for c in body.categories[:12] if re.fullmatch(r"[a-z-]+(\.[A-Za-z-]+)?", c)]
    authors = [" ".join(a.split())[:200] for a in body.authors[:50] if a.strip()]
    papers = [p.model_dump() for p in body.papers[:200] if parse_ok(p.arxivId)]
    return onboarding.apply(body.owner.strip()[:200], papers, categories, authors, body.importMine)


def parse_ok(arxiv_id):
    try:
        parse_arxiv_id(arxiv_id)
        return True
    except ArxivError:
        return False


# ---- Export des notes (Markdown) ----

def _download(content, name, media_type):
    return Response(content, media_type=media_type,
                    headers={"Content-Disposition": f"attachment; filename=\"notes.{name.rsplit('.', 1)[-1]}\"; filename*=UTF-8''{quote(name)}"})


@app.get("/api/papers/{paper_id}/notes")
@app.get("/api/papers/{paper_id}/notes.md")  # ancienne adresse
def paper_notes(paper_id: str, lang: str = "fr"):
    """Notes de l'article : Markdown, ou archive .zip quand des zones du PDF ont leur image (export.paper_export)."""
    checked_paper(paper_id)
    return _download(*export.paper_export(paper_id, lang))


# ---- Copie annotée de la source TeX (texexport.py) ----

def _tex_annotated_args(paper_id, mode, lang, layout, endnotes):
    _tex_paper(paper_id)
    if not texexport.check(mode, lang, layout, endnotes):
        raise HTTPException(400, texexport.params_error(lang))


@app.get("/api/papers/{paper_id}/tex-annotated/summary")
def tex_annotated_summary(paper_id: str, mode: str = "comments", lang: str = "fr", layout: str = "wide",
                          endnotes: str = "1"):
    """Ce que contiendra la copie annotée (mode comments|todo ; mise en page des notes en marge wide|keep ; notes
    longues renvoyées en fin de document endnotes=1|0) : {total, exact, approx, unplaced, header, byKind, synctex,
    files, size, folder, warnings, todoMacro, mode, layout, endnotes} ; 400 avec un message dans la langue demandée
    sinon. Rien n'est écrit."""
    _tex_annotated_args(paper_id, mode, lang, layout, endnotes)
    try:
        return texexport.summary(paper_id, mode, lang, layout, endnotes == "1")
    except texexport.ExportError as error:
        raise HTTPException(400, str(error))


@app.get("/api/papers/{paper_id}/tex-annotated")
def tex_annotated(paper_id: str, mode: str = "comments", lang: str = "fr", layout: str = "wide", endnotes: str = "1"):
    """Copie du dossier du projet TeX avec les notes insérées, en .zip (fichier temporaire supprimé après l'envoi)."""
    _tex_annotated_args(paper_id, mode, lang, layout, endnotes)
    try:
        path, name = texexport.build_zip(paper_id, mode, lang, layout, endnotes == "1")
    except texexport.ExportError as error:
        raise HTTPException(400, str(error))
    try:
        fallback = "".join(c for c in unicodedata.normalize("NFKD", name) if 32 <= ord(c) < 127 and c not in "\"\\") or "annotated.zip"
        return _TemporaryFileResponse(path, media_type="application/zip",
                                      headers={"Content-Disposition": f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(name)}"})
    except BaseException:
        _unlink(path)
        raise


class _TemporaryFileResponse(FileResponse):
    """Fichier temporaire envoyé puis supprimé dans tous les cas : envoi fini, interrompu (téléchargement annulé) ou en
    erreur — une tâche d'arrière-plan ne s'exécute pas quand l'envoi échoue."""

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            _unlink(self.path)


def _unlink(path):
    try:
        os.unlink(path)
    except OSError:
        pass


# ---------- BibTeX (construit hors ligne, d'après ce qui est enregistré ; voir bibtex.py) ----------

def _bibtex_s2(paper):
    """Revue et DOI que Semantic Scholar a déjà donnés pour cet article (aucune requête ici)."""
    if not paper.get("arxiv_id"):
        return None
    key = relevance.s2_key(strip_subject_class(paper["arxiv_id"]))  # la clé de Semantic Scholar n'a pas la classe (math/0211159)
    return journals.known([key]).get(key)


def _bibtex_of(papers):
    # une seule lecture de la table des revues pour tout l'export
    keys = {p["id"]: relevance.s2_key(strip_subject_class(p["arxiv_id"])) for p in papers if p.get("arxiv_id")}
    found = journals.known(list(keys.values())) if keys else {}
    return bibtex.export(papers, lambda p: found.get(keys.get(p["id"])))


def _bibtex_papers(ids):
    """Articles enregistrés d'une liste d'identifiants (arXiv ou de la bibliothèque) ; (articles, nombre d'inconnus)."""
    papers, missing = [], 0
    for item in ids[:500]:
        item = item.strip()
        paper = db.get_paper(paper_key(item)) if PAPER_ID.fullmatch(paper_key(item)) else None
        if paper is None:
            missing += 1
        else:
            papers.append(paper)
    return papers, missing


def _bibtex_file(text, name):
    name = re.sub(r"[\\/:*?\"<>|\x00-\x1f]", " ", name)
    name = " ".join(name.split())[:80] or "references"
    return Response(text, media_type="application/x-bibtex; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=\"references.bib\"; filename*=UTF-8''{quote(name)}.bib"})


@app.get("/api/papers/{paper_id}/bibtex")
def paper_bibtex(paper_id: str):
    paper = checked_paper(paper_id)
    return {"bibtex": bibtex.entry(paper, _bibtex_s2(paper))}


@app.get("/api/bibtex")
@app.get("/api/bibtex.bib")
def selection_bibtex(request: Request, ids: str = ""):
    """BibTeX de plusieurs articles (ids séparés par des virgules) : JSON pour copier, fichier .bib à l'adresse .bib."""
    papers, missing = _bibtex_papers([i for i in ids.split(",") if i.strip()])
    if not papers:
        raise HTTPException(404, "Unknown paper")
    text = _bibtex_of(papers)
    if request.url.path.endswith(".bib"):
        return _bibtex_file(text, "arXivReader")
    return {"bibtex": text, "count": len(papers), "missing": missing}


@app.get("/api/library/bibtex")
@app.get("/api/library.bib")
def library_bibtex(request: Request):
    """BibTeX de toute la bibliothèque (menu Fichier de l'application Mac) : JSON pour le nombre, fichier à l'adresse .bib."""
    papers = db.list_papers()
    if not papers:
        raise HTTPException(404, "Empty library")
    text = _bibtex_of(papers)
    if request.url.path.endswith(".bib"):
        return _bibtex_file(text, "arXivReader library")
    return {"bibtex": text, "count": len(papers), "missing": 0}


@app.get("/api/folders/{folder_id}/bibtex")
@app.get("/api/folders/{folder_id}.bib")
def folder_bibtex(folder_id: int, request: Request):
    folder = checked_folder(folder_id)
    papers = [p for p in (db.get_paper(i) for i in folder["papers"]) if p]
    if not papers:
        raise HTTPException(404, "Empty folder")
    text = _bibtex_of(papers)
    if request.url.path.endswith(".bib"):
        return _bibtex_file(text, folder["name"])
    return {"bibtex": text, "count": len(papers), "missing": len(folder["papers"]) - len(papers)}


@app.get("/api/notes")
def notes_count():
    return {"papers": export.annotated_count(), "library": len(db.list_papers())}


@app.get("/api/notes.zip")
def all_notes(lang: str = "fr"):
    return _download(export.library_zip(lang), "arXivReader notes.zip", "application/zip")


class NotesFile(BaseModel):
    name: str
    data: str  # contenu en base64 (Markdown, ou archive .zip de l'export complet)


class NotesImport(BaseModel):
    files: list[NotesFile]
    accept: list[str] = []  # empreintes d'appareils que l'utilisateur vient d'accepter


def _notes_call(body, action):
    try:
        files = [{"name": f.name[:300], "data": base64.b64decode(f.data, validate=True)} for f in body.files[:500]]
        return action(files, set(body.accept[:50]))
    except (ValueError, notesync.ImportError_, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError) as error:
        raise HTTPException(400, f"Notes: {type(error).__name__}: {error}")  # archive abîmée, chiffrée…


@app.post("/api/notes/import")
def import_notes(body: NotesImport):
    """Notes exportées par arXivReader (signées) : recréées ici ; articles absents importés d'arXiv. Appareil inconnu :
    bilan avec `untrusted`, rien d'importé tant que l'utilisateur ne l'a pas accepté."""
    return _notes_call(body, notesync.import_files)


@app.post("/api/notes/import-preview")
def import_notes_preview(body: NotesImport):
    """Ce que l'import remplacerait parmi les notes écrites ici (rien n'est écrit ni téléchargé)."""
    return _notes_call(body, notesync.preview_files)


@app.get("/api/notes/device")
def notes_device():
    """Empreinte de la clé qui signe les notes exportées ici (pour la reconnaître sur un autre ordinateur), et dossier
    d'export choisi (vide : téléchargement)."""
    return {"fingerprint": notesync.own_fingerprint(), "folder": db.get_settings().get("notesFolder") or ""}


class NotesFolder(BaseModel):
    path: str = ""  # vide : retour au téléchargement


@app.put("/api/notes/folder")
def set_notes_folder(body: NotesFolder):
    """Dossier où l'export écrit « arXivReader notes.zip » (par ex. un dossier synchronisé : iCloud Drive, Dropbox)."""
    path = body.path.strip()
    if path:
        folder = Path(path).expanduser()
        if not folder.is_absolute() or not folder.is_dir() or not os.access(folder, os.W_OK):
            raise HTTPException(400, "Folder not found or not writable")
        path = str(folder.resolve())
    db.save_settings({"notesFolder": path})
    return {"folder": path}


@app.post("/api/notes/export-folder")
def export_notes_to_folder(lang: str = "fr"):
    folder = db.get_settings().get("notesFolder") or ""
    if not folder or not Path(folder).is_dir():
        raise HTTPException(400, "No export folder")
    target = Path(folder) / "arXivReader notes.zip"
    try:
        library.write_atomic_bytes(target, export.library_zip(lang))  # remplacé : un seul fichier à synchroniser
    except OSError as error:  # fichier tenu par le service de synchronisation, dossier devenu inaccessible…
        raise HTTPException(400, f"{type(error).__name__}: {error}")
    return {"path": str(target)}


@app.get("/api/zotero")
def zotero_status():
    return zotero.status()


@app.post("/api/zotero/sync")
async def zotero_sync():
    """Synchronisation demandée (bouton des réglages) ; l'erreur est aussi gardée pour l'état affiché."""
    key = db.get_settings().get("zoteroApiKey")
    if not key:
        return JSONResponse({"code": "no-key", "error": "Pas de clé Zotero"}, status_code=400)
    try:
        report = await run_in_threadpool(zotero.sync, key)
    except Exception as error:  # cause gardée (code traduit par la page) et renvoyée
        code, message = zotero.describe(error)
        if code != "busy":
            zotero.record_error(code, message)
        return JSONResponse({"code": code, "error": message}, status_code=409 if code == "busy" else 502)
    return {**zotero.status(), "report": report}


@app.get("/api/settings")
def settings():
    return db.get_settings()


@app.put("/api/settings")
def update_settings(values: dict):
    allowed = {"language", "theme", "fontSize", "readingWidth", "proofsCollapsed", "tocOpen", "panelOpen", "panelWidth", "tocWidth", "paperFont", "marginMarks", "mathRenderer",
               "feedCategories", "feedTypes", "s2ApiKey", "feedSort", "feedSortS2", "aiModel", "notifyFollowed",
               "aiProvider", "aiLocalUrl", "aiLocalModel", "checkUpdates", "aiFontSize", "notifyCitations", "readerView",
               "citingCollapsed", "followedCollapsed", "geminiApiKey", "aiGeminiModel", "profileOpen",
               "aiClaudeEffort", "aiCodexModel", "aiCodexEffort", "aiGeminiEffort", "zoteroApiKey", "zoteroAutoSync", "onboarded", "aiProfile",
               "aiReviewMode", "aiSecond", "aiVerifyModel", "aiVerifyEffort", "aiDefault", "feedNewVersions", "newVersionsCollapsed"}
    values = {k: v for k, v in values.items() if k in allowed}
    if not all(_valid_setting(k, v) for k, v in values.items()):
        raise HTTPException(400, "Bad setting")
    categories = values.get("feedCategories")
    if categories is not None and not (isinstance(categories, list) and all(
            isinstance(c, str) and re.fullmatch(r"[a-z-]+(\.[A-Za-z-]+)?", c) for c in categories)):
        raise HTTPException(400, "Bad categories")
    db.save_settings(values)
    return db.get_settings()


SETTING_CHOICES = {
    "language": {"fr", "en"}, "theme": {"auto", "light", "dark"}, "readingWidth": {"narrow", "normal", "wide", "xwide", "full"},
    "paperFont": {"auto", "charter", "lm"}, "mathRenderer": {"mathjax", "native"},
    "aiProvider": set(providers.PROVIDERS), "readerView": {"html", "pdf"},
    "feedSort": {"relevance", "arxiv"}, "feedSortS2": {"relevance", "s2"},
    "aiReviewMode": {"single", "cross"}, "aiSecond": set(providers.PROVIDERS),  # relecture : simple ou croisée, et avec qui
    "aiDefault": {"", *providers.PROVIDERS},  # assistant sélectionné au lancement (vide : le dernier choisi)
}
BOOLEAN_SETTINGS = {"proofsCollapsed", "tocOpen", "panelOpen", "marginMarks", "notifyFollowed", "checkUpdates", "notifyCitations",
                    "citingCollapsed", "followedCollapsed", "zoteroAutoSync", "onboarded", "feedNewVersions", "newVersionsCollapsed"}


def _valid_setting(key, value):
    if key in SETTING_CHOICES:
        return isinstance(value, str) and value in SETTING_CHOICES[key]
    if key in BOOLEAN_SETTINGS:
        return isinstance(value, bool)
    if key == "aiFontSize":
        return isinstance(value, int) and 11 <= value <= 26
    if key == "fontSize":
        return isinstance(value, int) and 10 <= value <= 32
    if key in ("panelWidth", "tocWidth"):
        return value is None or (isinstance(value, (int, float)) and 100 <= value <= 2000)
    if key == "aiLocalUrl":
        return isinstance(value, str) and (value == "" or providers.valid_local_url(value))
    if key == "aiProfile":  # texte libre « mon profil » joint aux demandes à l'IA (ai.reader_profile)
        return isinstance(value, str) and len(value) <= ai.PROFILE_TEXT
    if key == "aiLocalModel":
        return isinstance(value, str) and len(value) <= 200 and value.isprintable()
    if key == "geminiApiKey":
        return value == "" or providers.valid_gemini_key(value)
    if key == "zoteroApiKey":
        return isinstance(value, str) and (value == "" or re.fullmatch(r"[A-Za-z0-9]{16,64}", value) is not None)
    if key in ("aiGeminiModel", "aiCodexModel", "aiModel", "aiVerifyModel"):
        return providers.valid_model_name(value) and value not in ("codex", "gemini")
    if key in ("aiClaudeEffort", "aiCodexEffort", "aiGeminiEffort", "aiVerifyEffort"):
        return isinstance(value, str) and providers.valid_effort(value)
    if key == "s2ApiKey":
        return isinstance(value, str) and len(value) <= 200 and value.isascii() and value.isprintable()
    if key == "profileOpen":  # rubriques dépliées de l'onglet Profil
        return isinstance(value, list) and all(v in ("mine", "references", "author", "keyword") for v in value)
    if key == "feedTypes":
        return isinstance(value, list) and all(v in ("new", "cross", "replace", "replace-cross") for v in value)
    return True  # feedCategories : vérifié à part


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")


