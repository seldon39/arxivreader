"""Jeton de session de l'API, clés d'API dans le trousseau (simulé ici : jamais celui de l'utilisateur), restes de
l'ancienne connexion à Gemini."""

import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

from fastapi.testclient import TestClient

from app import db, keystore, main, providers
from tests import jsfunction


class Token(unittest.TestCase):
    def setUp(self):
        self.saved = (db.DB_PATH, db.LIBRARY)
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        db.DB_PATH, db.LIBRARY = self.tmp / "test.db", self.tmp
        db.init()
        patch = unittest.mock.patch.object(main, "TOKEN", "s3cret")
        patch.start()
        self.addCleanup(patch.stop)

    def tearDown(self):
        db.DB_PATH, db.LIBRARY = self.saved

    def test_api_needs_the_session_token(self):
        client = TestClient(main.app, base_url=f"http://{main.HOST}:{main.PORT}")
        self.assertEqual(client.get("/api/settings").status_code, 403)  # autre programme de l'ordinateur
        self.assertEqual(client.get("/").status_code, 200)  # page et fichiers statiques : rien de privé
        self.assertEqual(client.get("/?t=wrong", follow_redirects=False).status_code, 403)
        self.assertEqual(client.get("/?t=fauxé", follow_redirects=False).status_code, 403)  # non ASCII : refusé, pas d'erreur
        response = client.get("/?t=s3cret", follow_redirects=False)
        self.assertEqual((response.status_code, response.headers["location"]), (303, "/"))
        cookie = response.headers["set-cookie"].lower()
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=strict", cookie)
        self.assertEqual(client.get("/api/settings").status_code, 200)  # cookie gardé par le client, comme la page
        bare = TestClient(main.app, base_url=f"http://{main.HOST}:{main.PORT}")
        self.assertEqual(bare.get("/api/settings", headers={"X-ArXivReader-Token": "s3cret"}).status_code, 200)  # fenêtres
        self.assertEqual(bare.get("/api/settings", headers={"X-ArXivReader-Token": "nope"}).status_code, 403)

    def test_one_use_code_opens_the_page(self):
        client = TestClient(main.app, base_url=f"http://{main.HOST}:{main.PORT}")
        ask = lambda **headers: client.post("/api/launch-code", json={}, headers=headers)  # noqa: E731
        self.assertEqual(ask().status_code, 403)
        code = ask(**{"X-ArXivReader-Token": "s3cret"}).text
        self.assertNotIn("s3cret", code)
        first = client.get(f"/?c={code}", follow_redirects=False)
        self.assertEqual((first.status_code, first.headers["location"]), (303, "/"))
        self.assertEqual(client.get("/api/settings").status_code, 200)
        # déjà servi, inventé ou périmé : pas de cookie
        with unittest.mock.patch.object(main, "CODE_SECONDS", -1):
            expired = ask(**{"X-ArXivReader-Token": "s3cret"}).text
        for wrong in (code, "made-up", "", expired):
            other = TestClient(main.app, base_url=f"http://{main.HOST}:{main.PORT}")
            self.assertNotIn("set-cookie", other.get(f"/?c={wrong}", follow_redirects=False).headers, wrong)
            self.assertEqual(other.get("/api/settings").text, "Forbidden token")


# Faux programmes pour le script ./arxivreader : ils notent leurs arguments (ce que « ps » montrerait) et leur entrée
FAKE_PYTHON = """#!/bin/sh
case "$*" in
  *token_hex*) echo s3cretsession ;;
  *TOKEN_FILE*) echo "$FAKE_TOKEN_FILE" ;;
  *uvicorn*) sleep 2 ;;
esac
"""
FAKE_CURL = """#!/bin/sh
echo "curl $*" >> "$FAKE_LOG/argv"
case "$*" in
  *launch-code*) cat >> "$FAKE_LOG/stdin"; echo one-use-code ;;
  *) [ -n "$FAKE_RUNNING" ] || [ -e "$FAKE_LOG/probed" ] || { touch "$FAKE_LOG/probed"; exit 7; } ;;
esac
"""
FAKE_OPENER = """#!/bin/sh
echo "open $*" >> "$FAKE_LOG/argv"
"""


@unittest.skipIf(sys.platform == "win32" or not shutil.which("bash"), "script ./arxivreader : Mac et Linux")
class Launcher(unittest.TestCase):
    def launch(self, running):
        """Script lancé dans une copie, avec de faux curl, navigateur et Python : (arguments des programmes, entrées)."""
        root = pathlib.Path(__file__).resolve().parent.parent
        folder = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        for name in ("arxivreader", "requirements.lock"):
            shutil.copy(root / name, folder / name)
        programs = {"curl": FAKE_CURL, "open": FAKE_OPENER, "xdg-open": FAKE_OPENER}
        (folder / "bin").mkdir()
        (folder / ".venv" / "bin").mkdir(parents=True)
        for path, text in [(folder / "bin" / name, text) for name, text in programs.items()] + [(folder / ".venv/bin/python", FAKE_PYTHON)]:
            path.write_text(text, encoding="utf-8", newline="\n")
            path.chmod(0o755)
        (folder / ".venv" / ".requirements-hash").write_text(hashlib.sha1((folder / "requirements.lock").read_bytes()).hexdigest() + "\n",
                                                            encoding="utf-8", newline="\n")
        (folder / "server.token").write_text("s3cretsession", encoding="utf-8", newline="\n")
        env = {**os.environ, "PATH": f"{folder / 'bin'}{os.pathsep}{os.environ['PATH']}", "FAKE_LOG": str(folder),
               "FAKE_TOKEN_FILE": str(folder / "server.token"), "FAKE_RUNNING": "1" if running else ""}
        subprocess.run(["bash", str(folder / "arxivreader")], env=env, check=True, capture_output=True, timeout=30)
        deadline = time.monotonic() + 10  # navigateur lancé à part
        while time.monotonic() < deadline and "open " not in (folder / "argv").read_text(encoding="utf-8"):
            time.sleep(0.05)
        return (folder / "argv").read_text(encoding="utf-8"), (folder / "stdin").read_text(encoding="utf-8")

    def test_token_never_on_a_command_line(self):
        for running in (False, True):
            argv, stdin = self.launch(running)
            self.assertIn("open http://127.0.0.1:8710/?c=one-use-code", argv, running)
            self.assertNotIn("s3cretsession", argv, running)
            self.assertIn('header = "X-ArXivReader-Token: s3cretsession"', stdin, running)


@unittest.skipUnless(shutil.which("node"), "Node absent")
class ExpiredSession(unittest.TestCase):
    def test_refused_token_is_said_in_words(self):
        message = 'status => { globalThis.t = (key) => key; return failure(403, status).message; }'
        self.assertEqual(jsfunction.run("api.js", "failure", f'["Forbidden token", "Forbidden site"].map({message})'),
                         ["error.sessionExpired", "HTTP 403"])
        i18n = (pathlib.Path(__file__).resolve().parent.parent / "static/js/i18n.js").read_text(encoding="utf-8")
        self.assertEqual(i18n.count('"error.sessionExpired":'), 2)

    def node(self, code):
        # par l'entrée : Windows limite la longueur d'une ligne de commande
        done = subprocess.run(["node", "--input-type=module", "-"], input=code, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_every_request_says_it(self):
        """Question à l'assistant, thèmes et envoi d'un PDF : leurs requêtes ne passent pas par `request`."""
        text = (pathlib.Path(__file__).resolve().parent.parent / "static/js/api.js").read_text(encoding="utf-8")
        code = text.replace('import { t } from "./i18n.js";', "const t = (key) => key;")
        self.assertNotEqual(code, text)
        messages = self.node(code + """
globalThis.fetch = async () => new Response("Forbidden token", { status: 403, headers: { "Content-Type": "text/plain; charset=utf-8" } });
const messages = [];
for (const ask of [() => api.papers(), () => api.uploadPdf({ name: "a.pdf" }), () => api.relatedThemes("1", "m", "fr"),
                   () => streamAI("p", {}, () => {})]) await ask().catch((error) => messages.push(error.message));
console.log(JSON.stringify(messages));""")
        self.assertEqual(messages, ["error.sessionExpired"] * 4)

    def test_open_page_keeps_its_language(self):
        """Session expirée : langue du système à l'ouverture, mais une page ouverte garde celle choisie (sinon elle est
        redessinée au retour sur l'onglet, et l'article affiché est perdu)."""
        code = jsfunction.source_of("settings.js", "loadSettings").replace("export ", "")
        seen = self.node("""
let loaded = false, answer;
const settings = { language: "fr" }, systemLanguage = () => "en", applySettings = () => {};
const api = { settings: async () => { if (answer) return answer; throw Object.assign(new Error(), { status: 403 }); } };
""" + code + """
const seen = [];
for (answer of [null, { language: "fr" }, null]) { await loadSettings(); seen.push(settings.language); }
console.log(JSON.stringify(seen));""")
        self.assertEqual(seen, ["en", "fr", "fr"])


class Keychain(unittest.TestCase):
    def setUp(self):
        self.saved = (db.DB_PATH, db.LIBRARY)
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        db.DB_PATH, db.LIBRARY = self.tmp / "test.db", self.tmp
        self.store = {}
        self.refuse = False

        def put(key, value):
            if self.refuse:
                raise keystore.KeystoreError("locked")
            if value:
                self.store[key] = value
            else:
                self.store.pop(key, None)
        for patch in (unittest.mock.patch.object(keystore, "ENABLED", True),
                      unittest.mock.patch.object(keystore, "get", lambda key: self.store.get(key)),
                      unittest.mock.patch.object(keystore, "put", put),
                      unittest.mock.patch.object(db, "_cache", None)):
            patch.start()
            self.addCleanup(patch.stop)

    def tearDown(self):
        db.DB_PATH, db.LIBRARY = self.saved

    def stored_in_db(self):
        with db.connect() as connection:
            return {row["key"]: json.loads(row["value"]) for row in connection.execute("SELECT key, value FROM settings")}

    def test_keys_live_in_the_keychain(self):
        db.init()
        db.save_settings({"geminiApiKey": "AIza-key", "language": "fr"})
        self.assertEqual(self.store, {"geminiApiKey": "AIza-key"})
        self.assertEqual(self.stored_in_db(), {"language": "fr"})  # la base ne la garde pas
        self.assertEqual(db.get_settings()["geminiApiKey"], "AIza-key")
        db.save_settings({"geminiApiKey": ""})  # clé retirée
        self.assertEqual(self.store, {})
        self.assertNotIn("geminiApiKey", db.get_settings())

    def test_keys_of_an_older_version_are_moved(self):
        db.init()
        with db.connect() as connection:  # base d'une version précédente : clés en clair
            connection.executemany("INSERT INTO settings (key, value) VALUES (?, ?)",
                                   [("s2ApiKey", json.dumps("s2-key")), ("zoteroApiKey", json.dumps("")), ("theme", json.dumps("dark"))])
        db.init()
        self.assertEqual(self.store, {"s2ApiKey": "s2-key"})
        self.assertEqual(self.stored_in_db(), {"theme": "dark"})
        self.assertEqual(db.get_settings()["s2ApiKey"], "s2-key")

    def test_database_when_the_keychain_refuses(self):
        db.init()
        self.refuse = True
        db.save_settings({"zoteroApiKey": "zot-key"})
        self.assertEqual(self.stored_in_db(), {"zoteroApiKey": "zot-key"})  # rien de perdu
        self.assertEqual(db.get_settings()["zoteroApiKey"], "zot-key")
        self.refuse = False
        db.save_settings({"geminiApiKey": "old"})  # dans le trousseau (et en mémoire)
        self.refuse = True
        db.save_settings({"geminiApiKey": "new"})  # refusée par le trousseau : la nouvelle, de la base, sert
        self.assertEqual(db.get_settings()["geminiApiKey"], "new")
        self.refuse = False
        db.init()  # trousseau de nouveau disponible : les clés y passent au démarrage suivant
        self.assertEqual(self.store, {"zoteroApiKey": "zot-key", "geminiApiKey": "new"})
        self.assertEqual(self.stored_in_db(), {})

    @unittest.skipUnless(sys.platform == "win32", "gestionnaire d'identifiants de Windows")
    def test_windows_credential_manager(self):
        with unittest.mock.patch.object(keystore, "LIBRARY", self.tmp):  # entrée propre à ce dossier temporaire
            unittest.mock.patch.stopall()  # vrai gestionnaire, pas la simulation
            try:
                keystore.put("geminiApiKey", "test-value-é")
                self.assertEqual(keystore.get("geminiApiKey"), "test-value-é")
                keystore.put("geminiApiKey", "")
                self.assertIsNone(keystore.get("geminiApiKey"))
            finally:
                keystore.put("geminiApiKey", "")


class GeminiLeftovers(unittest.TestCase):
    def test_old_cli_files_are_removed(self):
        library = pathlib.Path(tempfile.mkdtemp())
        folder = library / "ai"
        (folder / "gemini").mkdir(parents=True)
        for name in ("setup-gemini.command", "gemini-settings.json", "gemini-system.md", "setup-codex.command"):
            (folder / name).write_text("x")
        with unittest.mock.patch.object(providers, "LIBRARY", library):
            providers.forget_gemini_cli()
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["setup-codex.command"])  # le reste est gardé
