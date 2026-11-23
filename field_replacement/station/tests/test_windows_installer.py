"""Verify the Windows deploy-script contracts without a machine installation."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

ROOT = Path(__file__).resolve().parents[2]
REPLACEMENT = ROOT / "windows" / "replacement-deploy.ps1"
STATION = ROOT / "station" / "windows" / "station-deploy.ps1"
POWERSHELL = shutil.which("powershell.exe") if os.name == "nt" else shutil.which("pwsh")


def vision_image_assignment(source):
    return re.search(
        r"(?m)^        \$visionImages = \$null\n"
        r"        if \(\$VisionImageDirectory\) \{ [^\n]+ \}", source
    ).group()


class WindowsInstallerTests(TestCase):
    def test_optional_image_path_is_explicit_null_before_serialization(self):
        source = REPLACEMENT.read_text(encoding="utf-8-sig")
        assignment = vision_image_assignment(source)
        self.assertIn("$visionImages = Get-LocalPath $VisionImageDirectory", assignment)
        self.assertIn("image_dir=$visionImages", source)
        self.assertLess(source.index(assignment), source.index("image_dir=$visionImages"))

    def test_read_and_write_share_unicode_shortcut_api(self):
        source = REPLACEMENT.read_text(encoding="utf-8-sig")
        self.assertNotIn("WScript.Shell", source)
        self.assertIn("interface IShellLinkW", source)
        self.assertIn("((IPersistFile)instance).Load(file, ReadOnly);", source)
        self.assertIn("((IPersistFile)instance).Save(file, true);", source)
        self.assertIn("Shortcut]::Matches($Path,(Join-Path $root $Launcher),$root)", source)
        self.assertIn("New-Shortcut $workbenchLinkStage $workbenchLauncher", source)

    def test_station_verify_calls_real_selftest_and_reports_the_browser(self):
        source = STATION.read_text(encoding="utf-8-sig")
        self.assertIn("Run-Python $shellCode @('-m','field_replacement.station','selftest')", source)
        self.assertIn("Run-Python $shellCode @('-m','field_replacement.station','browser-info')", source)
        self.assertIn("browser=$browser", source)
        self.assertNotIn("'field_replacement.station','--help'", source)

    @skipUnless(POWERSHELL, "PowerShell runtime required for JSON execution")
    def test_powershell_generates_null_and_configured_image_path(self):
        assignment = vision_image_assignment(REPLACEMENT.read_text(encoding="utf-8-sig"))
        command = r"""
$ErrorActionPreference = 'Stop'
function Get-LocalPath([string]$Path, [bool]$MustExist, [string]$Kind) { return $Path }
function Sample([string]$VisionImageDirectory) {
""" + assignment + """
    return @{ image_dir=$visionImages }
}
@((Sample ''),(Sample 'C:\\Synthetic\\Pictures')) | ConvertTo-Json -Compress
"""
        result = subprocess.run(
            [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True, text=True, check=True, timeout=30,
        )
        self.assertEqual(json.loads(result.stdout), [
            {"image_dir": None},
            {"image_dir": r"C:\Synthetic\Pictures"},
        ])

    @skipUnless(os.name == "nt" and POWERSHELL, "Windows Shell Link COM runtime required")
    def test_shortcut_unicode_filename_round_trip(self):
        source = REPLACEMENT.read_text(encoding="utf-8-sig")
        helper = source[source.index("function Initialize-UnicodeShortcut"):
                        source.index("function New-Shortcut")]
        command = r"""
$ErrorActionPreference = 'Stop'
""" + helper + r"""
Initialize-UnicodeShortcut
$root = $env:WJ_SHORTCUT_TEST_ROOT
$name = 'WJ ' + [char]0xBE44 + [char]0xC804 + ' ' + [char]0xB4F1 + [char]0xB85D + '.lnk'
$path = Join-Path $root $name
$target = Join-Path $root 'start.cmd'
[IO.File]::WriteAllText($target, '@echo off')
[WJ.FieldDeployment.Shortcut]::Save($path,$target,$root)
if (-not [WJ.FieldDeployment.Shortcut]::Matches($path,$target,$root)) { throw 'Shortcut mismatch' }
if ([WJ.FieldDeployment.Shortcut]::Matches($path,$target,(Split-Path -Parent $root))) {
    throw 'Accepted wrong working directory'
}
"""
        with TemporaryDirectory() as parent:
            folder = Path(parent) / "작업"
            folder.mkdir()
            subprocess.run(
                [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", command],
                env={**os.environ, "WJ_SHORTCUT_TEST_ROOT": str(folder)},
                capture_output=True, text=True, check=True, timeout=30,
            )
