"""Version Windows : programmes lancés sans fenêtre de console (sauf l'invite de commandes de connexion)."""

import ctypes
import importlib.metadata
import importlib.util
import pathlib
import re
import subprocess
import unittest
from unittest import mock

LAUNCHER = pathlib.Path(__file__).resolve().parent.parent / "windows" / "launcher.py"


class Consoles(unittest.TestCase):
    def test_programs_start_without_a_console(self):
        spec = importlib.util.spec_from_file_location("launcher", LAUNCHER)
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        calls = []
        with mock.patch.object(subprocess.Popen, "__init__", lambda self, *args, creationflags=0, **kwargs: calls.append(creationflags)):
            launcher.hide_consoles()
            subprocess.Popen(["claude", "auth", "status"])
            subprocess.Popen(["cmd.exe", "/k", "setup.cmd"], creationflags=0x10)  # CREATE_NEW_CONSOLE : reste visible
        self.assertEqual(calls, [0x08000000, 0x10])


class SmokeTest(unittest.TestCase):
    def test_uninstaller_is_checked_against_the_real_library(self):
        script = (LAUNCHER.parent / "smoke.ps1").read_text(encoding="utf-8")
        marker = '$marker = "$env:LOCALAPPDATA\\arXivReader\\'  # bibliothèque par défaut (launcher.library_folder)
        self.assertIn(marker, script)
        self.assertLess(script.index("if ($env:CI) {"), script.index(marker))  # jamais écrit chez un utilisateur
        self.assertLess(script.index("Set-Content $marker"), script.index('"arXivReader-setup.exe") -ArgumentList'))
        self.assertLess(script.index('"$installed\\unins000.exe"'), script.index("-not (Test-Path $marker)"))


class Pins(unittest.TestCase):
    def test_windows_only_dependencies_are_pinned(self):
        """requirements.lock est fait sur un Mac : ce que les paquets demandent sous Windows seulement doit être figé à part."""
        root = LAUNCHER.parent.parent
        lines = [line for path in (root / "requirements.lock", LAUNCHER.parent / "build-requirements.txt")
                 for line in path.read_text(encoding="utf-8").splitlines() if "==" in line]
        name = lambda text: re.split(r"[^A-Za-z0-9._-]", text)[0].lower().replace("_", "-")  # noqa: E731
        pinned = {name(line) for line in lines}
        on_windows = re.compile(r"""(sys_platform|platform_system)\s*==\s*["'](win32|Windows)["']|os_name\s*==\s*["']nt["']""")
        missing = set()
        for package in pinned:
            try:
                needed = importlib.metadata.requires(package) or []
            except importlib.metadata.PackageNotFoundError:  # outil de construction absent hors de Windows
                continue
            missing |= {name(need) for need in needed
                        if "extra ==" not in need and on_windows.search(need.partition(";")[2]) and name(need) not in pinned}
        self.assertEqual(missing, set())


class SingleInstance(unittest.TestCase):
    def launcher(self):
        spec = importlib.util.spec_from_file_location("launcher", LAUNCHER)
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        return launcher

    def test_already_exists_is_read_through_the_thread_error_of_ctypes(self):
        launcher = self.launcher()
        fake = mock.Mock()
        fake.CreateMutexW.return_value = 1
        for code, expected in ((183, False), (0, True)):
            with mock.patch.object(ctypes, "WinDLL", create=True, return_value=fake) as windll, \
                    mock.patch.object(ctypes, "get_last_error", create=True, return_value=code):
                self.assertIs(launcher.single_instance(pathlib.Path("/tmp/x")), expected)
            windll.assert_called_once_with("kernel32", use_last_error=True)
        fake.GetLastError.assert_not_called()
