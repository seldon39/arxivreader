"""Coque Mac : règle de validité des routes rouvertes (session), port du serveur et clés de texte des réparations
de l'interface."""

import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SWIFT = (ROOT / "macos" / "main.swift").read_text(encoding="utf8")
I18N = (ROOT / "static" / "js" / "i18n.js").read_text(encoding="utf8")


def route_pattern():
    found = re.search(r'static func validRoute.*?range\(of: "(.*?)", options', SWIFT, re.S)
    return re.compile(found.group(1).replace("\\\\", "\\"))


class Routes(unittest.TestCase):
    def test_app_routes_are_accepted(self):
        pattern = route_pattern()
        for route in ("#/", "#/paper/2401.01234", "#/paper/math%2FAP.0501?x=1&y=2", "#/feed"):
            self.assertTrue(pattern.match(route), route)

    def test_foreign_routes_are_refused(self):
        pattern = route_pattern()
        for route in ("", "http://example.com", "#paper", "#/a b", "#/<script>", "javascript:alert(1)"):
            self.assertFalse(pattern.match(route), route)

    def test_page_messages_use_the_same_rule(self):
        self.assertIn("AppDelegate.validRoute(route)", SWIFT)

    def test_no_session_in_test_runs(self):
        for variable in ("ARXIVREADER_START", "ARXIVREADER_SNAPSHOT", "ARXIVREADER_WINDOWSHOT", "ARXIVREADER_EVAL"):
            self.assertIn(f'"{variable}"', SWIFT[SWIFT.index("var sessionEnabled"):])


# freePort de la coque, essayé sur un port dont le serveur vient de fermer une connexion (TIME_WAIT), puis sur un port
# encore écouté
PORT_PROBE = """
func address(_ port: Int) -> sockaddr_in {
    var a = sockaddr_in()
    a.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
    a.sin_family = sa_family_t(AF_INET)
    a.sin_port = in_port_t(UInt16(port).bigEndian)
    a.sin_addr.s_addr = inet_addr("127.0.0.1")
    return a
}
func call(_ a: inout sockaddr_in, _ f: (UnsafeMutablePointer<sockaddr>, inout socklen_t) -> Int32) -> Int32 {
    var length = socklen_t(MemoryLayout<sockaddr_in>.size)
    return withUnsafeMutablePointer(to: &a) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { f($0, &length) } }
}
let server = socket(AF_INET, SOCK_STREAM, 0)
var here = address(0)
precondition(call(&here) { p, l in bind(server, p, l) } == 0 && listen(server, 1) == 0)
precondition(call(&here) { p, l in getsockname(server, p, &l) } == 0)
let port = Int(UInt16(bigEndian: here.sin_port))
print(Probe().freePort(preferred: port) != port)  // écouté : un autre port
let client = socket(AF_INET, SOCK_STREAM, 0)
precondition(call(&here) { p, l in connect(client, p, l) } == 0)
let accepted = accept(server, nil, nil)
precondition(accepted >= 0)
close(accepted)  // le serveur ferme le premier : la connexion reste en TIME_WAIT sur son port
var byte: UInt8 = 0
_ = read(client, &byte, 1)
close(client)
close(server)
usleep(200_000)
print(Probe().freePort(preferred: port) == port)
"""


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "swiftc (Mac) absent")
class FreePort(unittest.TestCase):
    def test_port_of_a_server_just_stopped_is_kept(self):
        function = re.search(r"^    func freePort\(.*?^    }$", SWIFT, re.S | re.M).group(0)
        with tempfile.TemporaryDirectory() as folder:
            source, program = pathlib.Path(folder, "probe.swift"), pathlib.Path(folder, "probe")
            source.write_text("import Foundation\nstruct Probe {\n" + function + "\n}\n" + PORT_PROBE,
                              encoding="utf-8", newline="\n")
            subprocess.run(["swiftc", "-o", str(program), str(source)], check=True, capture_output=True, timeout=300)
            done = subprocess.run([str(program)], check=True, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.stdout.split(), ["true", "true"])


class Keys(unittest.TestCase):
    def test_new_keys_in_both_languages(self):
        for key in ("settings.saveFailed", "onboarding.error.local", "texAnnot.button", "texAnnot.hint", "texAnnot.title",
                    "texAnnot.intro", "texAnnot.mode", "texAnnot.modeComments", "texAnnot.modeTodo", "texAnnot.modeTodoHint",
                    "texAnnot.wide", "texAnnot.wideHint", "texAnnot.endnotesOption", "texAnnot.endnotesHint",
                    "texAnnot.endnotes.one", "texAnnot.endnotes.other",
                    "texAnnot.loading", "texAnnot.none", "texAnnot.exact.one", "texAnnot.exact.other", "texAnnot.approx.one", "texAnnot.approx.other", "texAnnot.unplaced.one", "texAnnot.unplaced.other",
                    "texAnnot.header.one", "texAnnot.header.other", "texAnnot.project.one", "texAnnot.project.other", "texAnnot.cancel", "texAnnot.download"):
            self.assertEqual(len(re.findall(rf'"{re.escape(key)}":', I18N)), 2, key)


if __name__ == "__main__":
    unittest.main()
