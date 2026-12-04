"""Administrative write fence for approved shop-floor control files."""

import base64
import os
from pathlib import Path
import subprocess


class ProtectionError(ValueError):
    code = "protected_profile_required"


def _powershell(script):
    import ctypes
    system = ctypes.create_unicode_buffer(512)
    if not 0 < ctypes.windll.kernel32.GetSystemDirectoryW(system, len(system)) < len(system):
        raise ProtectionError("protected_profile_required")
    runner = Path(system.value) / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    preamble = "$ErrorActionPreference='Stop'; Set-StrictMode -Version Latest; "
    encoded = base64.b64encode((preamble + script).encode("utf-16-le")).decode("ascii")
    try:
        result = subprocess.run([str(runner), "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                                capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ProtectionError("protected_profile_required") from exc
    if result.returncode != 0 or result.stdout.strip() != b"COUNT_PROFILE_OK":
        raise ProtectionError("protected_profile_required")


def require_protected_file(path, *, seal_approval=False):
    """Verify administrative ownership and write protection of a local file."""
    if os.name != "nt":
        return
    target = "'" + str(path).replace("'", "''") + "'"
    seal = """
    $receipt = Get-Acl -LiteralPath $path
    $receipt.SetOwner([Security.Principal.SecurityIdentifier]::new('S-1-5-32-544'))
    Set-Acl -LiteralPath $path -AclObject $receipt
    """ if seal_approval else ""
    _powershell(f"$path={target}; " + seal + r"""
    $sid = [Security.Principal.SecurityIdentifier]
    $trusted = @('S-1-5-32-544','S-1-5-18')
    $mutate = [Security.AccessControl.FileSystemRights]'Write,Delete,DeleteSubdirectoriesAndFiles,ChangePermissions,TakeOwnership'
    $replaceChild = [Security.AccessControl.FileSystemRights]'Delete,DeleteSubdirectoriesAndFiles,ChangePermissions,TakeOwnership'
    $ancestorTrusted = $trusted + @('S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464')
    function Check-Access($acl, $rights, $allowed) {
        $other = @($acl.GetAccessRules($true,$true,$sid) | Where-Object {
            $_.AccessControlType -eq 'Allow' -and $_.IdentityReference.Value -notin $allowed -and
            -not ($_.PropagationFlags -band [Security.AccessControl.PropagationFlags]::InheritOnly) -and
            ($_.FileSystemRights -band $rights)
        })
        if ($other.Count -ne 0) { throw 'Count approval path can be modified by other users.' }
    }
    $file = Get-Acl -LiteralPath $path
    $rootPath = Split-Path -Parent $path
    $root = Get-Acl -LiteralPath $rootPath
    if (-not $root.AreAccessRulesProtected -or
        $root.GetOwner($sid).Value -notin $trusted -or $file.GetOwner($sid).Value -notin $trusted) {
        throw 'Count approval path requires admin ownership and a protected root.'
    }
    Check-Access $root $mutate $trusted
    Check-Access $file $mutate $trusted
    for ($parent = [IO.DirectoryInfo]::new($rootPath).Parent; $null -ne $parent; $parent = $parent.Parent) {
        $acl = Get-Acl -LiteralPath $parent.FullName
        if ($acl.GetOwner($sid).Value -notin $ancestorTrusted) { throw 'Count installation parent is not protected.' }
        Check-Access $acl $replaceChild $ancestorTrusted
    }
    'COUNT_PROFILE_OK'
    """)

