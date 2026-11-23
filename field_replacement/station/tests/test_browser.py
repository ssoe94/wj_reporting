"""Synthetic browser and fallback checks for the Windows field entry points."""

from base64 import b64encode
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from field_replacement import browser
from field_replacement.station.__main__ import main
from field_replacement.station.processes import Supervisor


ROOT = Path(__file__).resolve().parents[2]
SCREENS = (
    ("station/web/index.html", "station/web/station.js"),
    ("vision_universal/web/index.html", "vision_universal/web/app.js"),
    ("vision_universal/web/interview.html", "vision_universal/web/interview.js"),
)
NODE = shutil.which("node")


def inline_guard(name):
    return re.search(r"<script>([\s\S]*?)</script>", (ROOT / name).read_text()).group(1)


class BrowserTests(TestCase):
    def test_browser_priority_and_supported_version(self):
        with TemporaryDirectory() as directory:
            paths = {name: Path(directory, name) for name in ("msedge.exe", "chrome.exe")}
            for path in paths.values():
                path.touch()
            editions = {str(paths["msedge.exe"]): "158.0.0.1", str(paths["chrome.exe"]): "109.0.0.1"}
            with (patch.object(browser.os, "name", "nt"),
                  patch.object(browser, "_candidates", side_effect=lambda name, _: [paths[name]]),
                  patch.object(browser, "_file_version", side_effect=editions.get)):
                self.assertEqual(browser.find_browser().name, "edge")
                editions[str(paths["msedge.exe"])] = "108.0.0.1"
                self.assertEqual(browser.find_browser().name, "chrome")
                editions[str(paths["chrome.exe"])] = None
                self.assertEqual(browser.find_browser(), browser.Browser())

    def test_loopback_app_profile_and_tk_fallback(self):
        expected_url = "http://127.0.0.1:8767/"
        with (patch.object(browser.os, "name", "nt"),
              patch.object(browser.subprocess, "Popen") as launch,
              patch.object(browser, "_show_address") as dialog):
            for name, executable in (("edge", "msedge.exe"), ("chrome", "chrome.exe")):
                with self.subTest(name=name):
                    path = rf"C:\Program Files\Synthetic\{executable}"
                    chosen = browser.Browser(name, path, "158.0.0.1")
                    browser.open_local_screen(8767, r"C:\WJ\station-data\browser-profile", chosen)
                    launch.assert_called_with(
                        [path, "--app=" + expected_url, r"--user-data-dir=C:\WJ\station-data\browser-profile",
                         "--no-first-run", "--no-default-browser-check"], stdin=subprocess.DEVNULL,
                    )
                    dialog.assert_not_called()
            launch.reset_mock()
            browser.open_local_screen(8767, "isolated-profile", browser.Browser())
            dialog.assert_called_once_with(expected_url)
            launch.assert_not_called()

    def test_guard_runs_before_each_primary_script_and_matches_csp_hash(self):
        for html, script in SCREENS:
            with self.subTest(html=html):
                guard = inline_guard(html)
                digest = b64encode(sha256(guard.encode()).digest()).decode()
                source = (ROOT / html).read_text()
                self.assertEqual(browser.GUARD_CSP, "sha256-" + digest)
                self.assertLess(source.index(guard), source.index('src="/assets/'))
                self.assertTrue((ROOT / script).read_text().rstrip().endswith("window.wjBrowserReady = true;"))

    @skipUnless(NODE, "Node is required to execute the static browser guard")
    def test_guard_replaces_legacy_or_unloaded_body_only(self):
        for html, _ in SCREENS:
            with self.subTest(html=html):
                subprocess.run([NODE, "-e", """
                    const fs = require('node:fs');
                    const vm = require('node:vm');
                    const assert = require('node:assert/strict');
                    const source = fs.readFileSync(0, 'utf8');
                    for (const [compatible, loaded] of [[false, false], [true, false], [true, true]]) {
                      const timers = [];
                      const window = {setTimeout: (f, t) => timers.push([f, t])};
                      if (compatible) { window.fetch = () => {}; window.Promise = Promise; }
                      const document = {readyState: 'loading', body: {innerHTML: 'original'}};
                      vm.runInNewContext(source, {window, document});
                      const [check, delay] = timers.shift();
                      assert.equal(delay, compatible ? 4000 : 0);
                      check();
                      assert.equal(document.body.innerHTML, 'original');
                      assert.equal(timers.length, 1);
                      document.readyState = 'complete';
                      if (loaded) window.wjBrowserReady = true;
                      timers.shift()[0]();
                      assert.equal(document.body.innerHTML === 'original', loaded);
                      if (!loaded) assert.match(document.body.innerHTML, /请使用 Edge 或 Chrome 打开/);
                    }
                """], input=inline_guard(html), text=True, check=True, timeout=10)

    def test_station_vision_start_uses_the_bundled_browser_launcher(self):
        root = Path("/synthetic")
        module = {"root": root / "code", "data": root / "vision-data"}
        arguments = Supervisor(root, {}).command("vision", module)
        self.assertIn("field_replacement.vision_universal.field_launcher", arguments)
        self.assertIn("--managed-setup", arguments)
        self.assertNotIn("--no-browser", arguments)

    def test_selftest_is_explicit(self):
        message = StringIO()
        with redirect_stdout(message):
            self.assertEqual(main(["selftest"]), 0)
        self.assertEqual(message.getvalue(), "STATION SELFTEST OK\n")
