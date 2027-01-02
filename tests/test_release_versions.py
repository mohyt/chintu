"""The one version in VERSION, spelt the way each package format wants it, and the installer's choices."""

import os
import pty
import re
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / "VERSION").read_text().strip()
PYPROJECTS = ("packages/agent-adapters", "services/gateway", "services/ataria", "apps/desktop")


def pep440(version):
    return re.sub(r"-rc([0-9]+)$", r"rc\1", version)


def sh(script):
    """Run bash with install.sh's functions loaded (main is not run)."""
    result = subprocess.run(["bash", "-c", f"set -euo pipefail; CHINTU_INSTALL_SOURCED=1 . ./install.sh; {script}"],
                            cwd=ROOT, capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise AssertionError(result.stderr)
    return result.stdout.strip()


class VersionTests(unittest.TestCase):
    def test_version_file_is_a_release_or_a_candidate(self):
        self.assertRegex(VERSION, r"^[0-9]+\.[0-9]+\.[0-9]+(-rc[0-9]+)?$")

    def test_python_packages_match(self):
        for project in PYPROJECTS:
            with self.subTest(project=project):
                data = tomllib.loads((ROOT / project / "pyproject.toml").read_text())
                self.assertEqual(data["project"]["version"], pep440(VERSION))
        for module in ("apps/desktop/src/chintu_desktop/__init__.py", "services/ataria/src/chintu_ataria/__init__.py"):
            with self.subTest(module=module):
                found = re.search(r'__version__ = "([^"]+)"', (ROOT / module).read_text()).group(1)
                self.assertEqual(found, VERSION, "__version__ uses the VERSION spelling (shown to people)")

    def test_shipped_pins_match_the_gateway(self):
        """Dependabot edits only pyproject.toml; the packages and the tests must use the same versions."""
        wanted = tomllib.loads((ROOT / "services/gateway/pyproject.toml").read_text())["project"]["dependencies"]
        for name, version in (item.split("==") for item in wanted if "==" in item):
            for file in ("requirements-dev.lock", "packaging/requirements-runtime.txt", "packaging/debian/requirements-linux.txt"):
                with self.subTest(file=file, package=name):
                    self.assertRegex((ROOT / file).read_text(), rf"(?m)^{name}=={re.escape(version)}(\s|$)")

    def test_release_notes_exist(self):
        self.assertTrue((ROOT / "docs" / "releases" / f"v{VERSION}.md").is_file())

    def test_debian_spelling_sorts_candidates_first(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("build_deb", ROOT / "scripts/package/build-deb.py")
        build_deb = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build_deb)
        self.assertEqual(build_deb.debian_version("0.7.0-rc1"), "0.7.0~rc1")
        self.assertEqual(build_deb.pep440("0.7.0-rc12"), "0.7.0rc12")
        self.assertEqual(build_deb.debian_version("0.7.0"), "0.7.0")
        try:
            older = subprocess.run(["dpkg", "--compare-versions", "0.7.0~rc1", "lt", "0.7.0"]).returncode == 0
            newer = subprocess.run(["dpkg", "--compare-versions", "0.7.0~rc1", "gt", "0.6.90"]).returncode == 0
        except FileNotFoundError:
            self.skipTest("dpkg is not available")
        self.assertTrue(older and newer)


class InstallerTests(unittest.TestCase):
    def test_vercmp(self):
        cases = [("0.6.0", "0.7.0-rc1", "-1"), ("0.7.0-rc1", "0.7.0", "-1"), ("0.7.0", "0.7.0-rc2", "1"),
                 ("0.7.0-rc2", "0.7.0-rc10", "-1"), ("0.7.0-rc1", "0.7.0-rc1", "0"), ("0.10.0", "0.9.9", "1"),
                 ("0.6.90", "0.7.0-rc1", "-1")]
        for a, b, expected in cases:
            with self.subTest(a=a, b=b):
                self.assertEqual(sh(f"vercmp {a} {b}"), expected)

    def test_options(self):
        self.assertEqual(sh("parse_args --pre --force --no-ataria --version 0.7.0-rc1; "
                            "echo $CHINTU_PRE $CHINTU_FORCE $CHINTU_ATARIA $CHINTU_VERSION"), "1 1 0 0.7.0-rc1")
        self.assertEqual(sh("parse_args --file=/x/chintu-desktop_0.7.0-rc1_amd64.deb --ataria; "
                            "echo $CHINTU_PACKAGE $CHINTU_ATARIA"), "/x/chintu-desktop_0.7.0-rc1_amd64.deb 1")
        with self.assertRaises(AssertionError):
            sh("parse_args --bogus")

    def test_private_repository_uses_the_github_cli_sign_in(self):
        gh = ("T=$(mktemp -d); printf '#!/bin/sh\\n%s\\n' > $T/gh; chmod +x $T/gh; PATH=$T:$PATH; ")
        self.assertEqual(sh("unset GITHUB_TOKEN; " + gh % "echo from-gh" + "github_sign_in; echo $GITHUB_TOKEN; "
                            "bash -c 'echo \"child:${GITHUB_TOKEN:-}\"'"), "from-gh\nchild:")
        self.assertEqual(sh("GITHUB_TOKEN=mine; " + gh % "echo from-gh" + "github_sign_in; echo $GITHUB_TOKEN"), "mine")
        # Signed out, or no gh at all: carry on without a token, as for a public repository.
        self.assertEqual(sh("unset GITHUB_TOKEN; " + gh % "exit 1" + "github_sign_in; echo [$GITHUB_TOKEN]"), "[]")
        self.assertEqual(sh("unset GITHUB_TOKEN; PATH=/nonexistent; github_sign_in; echo [${GITHUB_TOKEN:-}]"), "[]")

    def test_asset_names_and_local_files(self):
        self.assertEqual(sh("OS=Linux ARCH=amd64; asset_name 0.7.0-rc1"), "chintu-desktop_0.7.0-rc1_amd64.deb")
        self.assertEqual(sh("OS=Darwin ARCH=arm64; asset_name 0.7.0-rc1"), "Chintu-0.7.0-rc1-arm64.dmg")
        version = sh("OS=Linux ARCH=amd64; WORK=$(mktemp -d); f=$WORK/in/chintu-desktop_0.7.0-rc1_amd64.deb; "
                     "mkdir -p $WORK/in; : > $f; CHINTU_PACKAGE=$f; package_from_file 2>/dev/null; echo $VERSION $TAG")
        self.assertEqual(version, "0.7.0-rc1 v0.7.0-rc1")
        with self.assertRaises(AssertionError):
            sh("OS=Linux ARCH=amd64; WORK=$(mktemp -d); f=$WORK/other.deb; : > $f; CHINTU_PACKAGE=$f; package_from_file")

    def ask(self, answer, connected=False):
        """Run setup_ataria on a terminal of its own. Returns (was the question asked, output)."""
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home / "cli").write_text('#!/bin/sh\necho "CALLED $*"\n')
            (home / "cli").chmod(0o755)
            if connected:
                (home / "secrets").mkdir()
                (home / "secrets" / "ataria-remote.json").write_text("{}")
            pid, terminal = pty.fork()
            if pid == 0:
                os.chdir(ROOT)
                for name in ("CHINTU_ATARIA", "CHINTU_ATARIA_PROFILE", "CHINTU_ATARIA_RUNTIME"):
                    os.environ.pop(name, None)
                os.environ["CHINTU_INSTALL_SOURCED"] = "1"
                os.execvp("bash", ["bash", "-c", f". ./install.sh; APP_BIN={home}/cli; FOLDER={home}; setup_ataria"])
            output, asked = b"", False
            while True:
                try:
                    chunk = os.read(terminal, 4096)
                except OSError:     # Linux reports the closed terminal this way
                    break
                if not chunk:
                    break
                output += chunk
                if b"[3]: " in output and not asked:
                    asked = True
                    os.write(terminal, answer.encode() + b"\n")
            os.close(terminal)
            self.assertEqual(os.waitpid(pid, 0)[1], 0)
            return asked, output.decode()

    def test_asks_which_computer_runs_ataria(self):
        self.assertIn("CALLED ataria init", self.ask("1")[1])
        elsewhere = self.ask("2")[1]
        self.assertIn("ataria connect -", elsewhere)
        self.assertNotIn("CALLED", elsewhere)
        self.assertNotIn("CALLED", self.ask("")[1])
        # Already connected to the one that runs it: not asked again.
        asked, output = self.ask("1", connected=True)
        self.assertFalse(asked)
        self.assertNotIn("CALLED", output)

    def test_first_install_asks_for_the_folder_and_uses_the_answer(self):
        # The fake `setup` records a folder, as the real one does, and the installer then looks there.
        # The last line reports FOLDER; `: < /dev/tty` fails without a terminal, so this needs one.
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home / "cli").write_text('#!/bin/sh\n[ "$2" = --help ] && exit 0\nmkdir -p "$HOME/.config/chintu"\n'
                                      'echo "$HOME/my chintu" > "$HOME/.config/chintu/home"\necho ASKED\n')
            (home / "cli").chmod(0o755)
            script = ("CHINTU_INSTALL_SOURCED=1 . ./install.sh; APP_BIN=$HOME/cli; DEFAULT_FOLDER=$HOME/default; "
                      "FOLDER=$DEFAULT_FOLDER; setup_chintu; echo \"FOLDER=$FOLDER.\"")

            def run(**extra):
                pid, terminal = pty.fork()
                if pid == 0:
                    os.chdir(ROOT)
                    for name in ("CHINTU_HOME", "CHINTU_SETUP"):
                        os.environ.pop(name, None)
                    os.environ.update(HOME=folder, **extra)
                    os.execvp("bash", ["bash", "-c", script])
                output = b""
                while True:
                    try:
                        chunk = os.read(terminal, 4096)
                    except OSError:
                        break
                    if not chunk:
                        break
                    output += chunk
                os.close(terminal)
                self.assertEqual(os.waitpid(pid, 0)[1], 0)
                return output.decode()

            skipped = run(CHINTU_SETUP="0")
            self.assertNotIn("ASKED", skipped)
            self.assertIn("FOLDER=%s/default." % folder, skipped)
            asked = run(CHINTU_HOME=folder + "/from-shell")
            self.assertIn("ASKED", asked)
            self.assertIn("FOLDER=%s/my chintu." % folder, asked)
            # Configured now: an upgrade finds the recorded folder and asks nothing.
            (home / "my chintu" / "config").mkdir(parents=True)
            (home / "my chintu" / "config" / "chintu.json").write_text("{}")
            again = run()
            self.assertNotIn("ASKED", again)
            self.assertIn("FOLDER=%s/my chintu." % folder, again)

    def test_without_a_desktop_chintu_can_run_as_a_service(self):
        # Stand-ins for the programs the installer calls; each records its arguments.
        script = ("T=$(mktemp -d); for name in cli systemctl loginctl sudo; do "
                  "printf '#!/bin/sh\\necho \"%s $*\" >> %s/calls\\n' $name $T > $T/$name; chmod +x $T/$name; done; "
                  "PATH=$T:$PATH; APP_BIN=$T/cli; ")
        out = sh(script + "CHINTU_BACKGROUND=1; start_background; cat $T/calls")
        self.assertIn("cli install-service --tailscale-serve", out)
        self.assertIn("sudo loginctl enable-linger " + __import__("getpass").getuser(), out)
        self.assertIn("chintu-desktop pair", out)
        out = sh(script + "CHINTU_BACKGROUND=0; start_background; [ -f $T/calls ] && cat $T/calls || echo none")
        self.assertIn("install-service --tailscale-serve", out)      # the hint
        self.assertTrue(out.endswith("none"))
        self.assertEqual(sh("parse_args --background; echo $CHINTU_BACKGROUND"), "1")
        self.assertEqual(sh("parse_args --no-background; echo $CHINTU_BACKGROUND"), "0")

    def test_the_tray_waits_for_the_gateway_of_the_service(self):
        # The gateway answers on the third look; only then may the tray start.
        script = ("T=$(mktemp -d); OS=Linux; DISPLAY=:9; CHINTU_NO_START=0; say() { :; }; sleep() { :; }; "
                  "background_service() { return 0; }; systemctl() { echo service >> $T/calls; }; "
                  "systemd-run() { echo tray >> $T/calls; }; "
                  "chintu-desktop() { echo look >> $T/calls; "
                  "[ $(grep -c look $T/calls) -lt 3 ] && echo '{\"daemon_running\": false}' || echo '{\"daemon_running\": true}'; }; ")
        self.assertEqual(sh(script + "start_tray; cat $T/calls").split(), ["service", "look", "look", "look", "tray"])

    def test_leaving_setup_stops_the_install(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "cli").write_text('#!/bin/sh\n[ "$2" = --help ] && exit 0\nexit 3\n')
            (Path(folder) / "cli").chmod(0o755)
            pid, terminal = pty.fork()
            if pid == 0:
                os.chdir(ROOT)
                os.environ.update(HOME=folder, CHINTU_INSTALL_SOURCED="1")
                os.environ.pop("CHINTU_HOME", None)
                os.execvp("bash", ["bash", "-c", f". ./install.sh; APP_BIN={folder}/cli; FOLDER={folder}/x; setup_chintu; echo WENT ON"])
            output = b""
            while True:
                try:
                    chunk = os.read(terminal, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                output += chunk
            os.close(terminal)
            self.assertNotEqual(os.waitpid(pid, 0)[1], 0)
            self.assertNotIn(b"WENT ON", output)
            self.assertIn(b"nothing was set up", output)

    def test_an_existing_or_given_profile_means_no_questions(self):
        # A fake chintu-desktop records what the installer asked it to do.
        script = ("T=$(mktemp -d); APP_BIN=$T/cli; printf '#!/bin/sh\\necho \"$*\" >> %s/calls\\n' $T > $APP_BIN; "
                  "chmod +x $APP_BIN; FOLDER=$T/home; ")
        # Given a profile elsewhere: copied into place (private), then only checked.
        out = sh(script + "echo '{}' > $T/mine.json; CHINTU_ATARIA_PROFILE=$T/mine.json; setup_ataria > /dev/null; "
                 "(stat -c %a $T/home/config/ataria.json 2>/dev/null || stat -f %Lp $T/home/config/ataria.json); cat $T/calls")
        self.assertEqual(out.splitlines(), ["600", "ataria doctor"])
        # A profile already in place: checked, never asked about, even with --ataria.
        out = sh(script + "mkdir -p $T/home; echo '{}' > $T/home/ataria.json; CHINTU_ATARIA=1; setup_ataria > /dev/null; cat $T/calls")
        self.assertEqual(out, "ataria doctor")
        # Nobody asked and no terminal to ask on (`subprocess` gives none): the hint, not an error.
        out = sh(script + "unset CHINTU_ATARIA; setup_ataria; [ -f $T/calls ] && cat $T/calls || echo none")
        self.assertTrue(out.endswith("none"), out)
        # No profile and no terminal: no questions either, just the hint.
        out = sh(script + "CHINTU_ATARIA=0; setup_ataria; [ -f $T/calls ] && cat $T/calls || echo none")
        self.assertIn("chintu-desktop ataria init", out)
        self.assertTrue(out.endswith("none"))
        with self.assertRaises(AssertionError):
            sh(script + "CHINTU_ATARIA_PROFILE=$T/missing.json; setup_ataria")

    def test_dashboard_only_computer_asks_nothing(self):
        self.assertEqual(sh("parse_args --no-ataria-runtime; echo $CHINTU_ATARIA_RUNTIME"), "0")
        script = ("T=$(mktemp -d); APP_BIN=$T/cli; printf '#!/bin/sh\\necho \"$*\" >> %s/calls\\n' $T > $APP_BIN; "
                  "chmod +x $APP_BIN; FOLDER=$T/home; CHINTU_ATARIA_RUNTIME=0; ")
        out = sh(script + "CHINTU_ATARIA=1; setup_ataria; [ -f $T/calls ] && cat $T/calls || echo none")
        self.assertIn("/cli ataria connect -", out)
        self.assertTrue(out.endswith("none"))
        out = sh(script + "mkdir -p $T/home; echo '{}' > $T/home/ataria-remote.json; setup_ataria")
        self.assertIn("Open Ataria dashboard", out)
        with self.assertRaises(AssertionError):
            sh(script + "echo '{}' > $T/mine.json; CHINTU_ATARIA_PROFILE=$T/mine.json; setup_ataria")


if __name__ == "__main__":
    unittest.main()
