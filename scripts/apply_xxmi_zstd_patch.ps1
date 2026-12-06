[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$XxmiPath
)

$ErrorActionPreference = "Stop"

$ExpectedRepository = "https://github.com/SpectrumQT/XXMI-Libs-Package"
$ExpectedCommit = "78849a075731366c6e302353adff16bfcf23cf74"
$RepositoryRoot = (Resolve-Path -LiteralPath $XxmiPath).Path

function Invoke-GitText {
    param([string[]]$Arguments)
    $result = & git -C $RepositoryRoot @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "git $($Arguments -join ' ') failed."
    }
    return ($result | Out-String).Trim()
}

function Normalize-Newlines {
    param([string]$Text)
    $lf = ([char]10).ToString()
    return [regex]::Replace($Text, "\r\n?", $lf)
}

function Replace-ExactlyOnce {
    param(
        [string]$Text,
        [string]$Old,
        [string]$New,
        [string]$Description
    )

    $first = $Text.IndexOf($Old, [System.StringComparison]::Ordinal)
    if ($first -lt 0) {
        throw "Expected source block was not found: $Description"
    }
    $second = $Text.IndexOf($Old, $first + $Old.Length, [System.StringComparison]::Ordinal)
    if ($second -ge 0) {
        throw "Source block is ambiguous (found more than once): $Description"
    }
    return $Text.Substring(0, $first) + $New + $Text.Substring($first + $Old.Length)
}

function Write-Preserving-Newlines {
    param([string]$Path, [string]$OriginalText, [string]$UpdatedText)
    $crlf = ([char]13).ToString() + ([char]10).ToString()
    $lf = ([char]10).ToString()
    $crlfCount = ([regex]::Matches($OriginalText, "\r\n")).Count
    $lfCount = ([regex]::Matches($OriginalText, "(?<!\r)\n")).Count
    $newline = if ($crlfCount -gt $lfCount) { $crlf } else { $lf }
    [System.IO.File]::WriteAllText(
        $Path,
        $UpdatedText.Replace($lf, $newline),
        [System.Text.UTF8Encoding]::new($false)
    )
}

$origin = Invoke-GitText -Arguments @("remote", "get-url", "origin")
$normalizedOrigin = $origin.TrimEnd("/")
if ($normalizedOrigin.EndsWith(".git", [System.StringComparison]::OrdinalIgnoreCase)) {
    $normalizedOrigin = $normalizedOrigin.Substring(0, $normalizedOrigin.Length - 4)
}
if ($normalizedOrigin -ne $ExpectedRepository) {
    throw "Unexpected XXMI repository origin '$origin'. Expected '$ExpectedRepository'."
}

$actualCommit = Invoke-GitText -Arguments @("rev-parse", "HEAD")
if ($actualCommit -ne $ExpectedCommit) {
    throw "Unsupported XXMI source revision '$actualCommit'. This patch is pinned to '$ExpectedCommit'."
}

$cppPath = Join-Path $RepositoryRoot "DirectX11\CommandList.cpp"
$manifestPath = Join-Path $RepositoryRoot "vcpkg.json"
$projectPath = Join-Path $RepositoryRoot "DirectX11\DirectX11.vcxproj"
$restoreScriptPath = Join-Path $RepositoryRoot "tools\restore-deps.ps1"
$helperSourcePath = Join-Path $PSScriptRoot "..\runtime\xxmi-v1.4.4\ZstdResourceLoader.h"
$helperDestinationPath = Join-Path $RepositoryRoot "DirectX11\ZstdResourceLoader.h"

foreach ($requiredPath in @($cppPath, $manifestPath, $projectPath, $restoreScriptPath, $helperSourcePath)) {
    if (!(Test-Path -LiteralPath $requiredPath -PathType Leaf)) {
        throw "Required patch file not found: $requiredPath"
    }
}

$cppOriginal = [System.IO.File]::ReadAllText($cppPath)
$cpp = $cppOriginal
$lineEndingMatch = [regex]::Match($cppOriginal, "\r\n|\n")
if (!$lineEndingMatch.Success) {
    throw "Could not determine the source line-ending style."
}
$cppEol = $lineEndingMatch.Value
$lf = ([char]10).ToString()

if ($cpp.Contains('#include "ZstdResourceLoader.h"')) {
    throw "The XXMI source already appears to be patched. Start from a clean checkout."
}

# Patch only the intended slices of CommandList.cpp. Do not normalize and
# rewrite the entire upstream file: it contains mixed line endings.
$newInclude = '#include <D3DCompiler.h>' + $cppEol + '#include "ZstdResourceLoader.h"'
$cpp = Replace-ExactlyOnce -Text $cpp -Old '#include <D3DCompiler.h>' -New $newInclude -Description "CommandList.cpp Zstandard include"

$bufferStartMarker = "void CustomResource::LoadBufferFromFile(ID3D11Device *mOrigDevice1)"
$bufferEndMarker = "bool CustomResource::HasPNGsRGBChunk"
$bufferStart = $cpp.IndexOf($bufferStartMarker, [System.StringComparison]::Ordinal)
$bufferEnd = if ($bufferStart -ge 0) {
    $cpp.IndexOf($bufferEndMarker, $bufferStart, [System.StringComparison]::Ordinal)
} else {
    -1
}
if ($bufferStart -lt 0 -or $bufferEnd -lt 0) {
    throw "Could not locate the expected buffer-loading function."
}
if ($cpp.IndexOf($bufferStartMarker, $bufferStart + $bufferStartMarker.Length, [System.StringComparison]::Ordinal) -ge 0) {
    throw "The buffer-loading function marker is ambiguous."
}

$bufferReplacement = @'
void CustomResource::LoadBufferFromFile(ID3D11Device *mOrigDevice1)
{
    if (ZstdResourceLoader::EndsWithI(filename, L".zst")) {
        std::vector<std::uint8_t> restored;
        std::wstring error;
        if (!ZstdResourceLoader::ReadAndDecompressFile(filename, restored, error)) {
            LogOverlayW(LOG_WARNING, L"Failed to decompress custom buffer resource %ls: %ls\n", filename.c_str(), error.c_str());
            return;
        }

        if (restored.empty() || restored.size() > static_cast<size_t>(MAXDWORD)) {
            LogOverlayW(LOG_WARNING, L"Restored custom buffer resource has an unsupported size: %ls\n", filename.c_str());
            return;
        }

        DWORD size = static_cast<DWORD>(restored.size());
        void *buf = malloc(size); // SubstantiateBuffer may realloc this memory.
        if (!buf) {
            LogOverlayW(LOG_DIRE, L"Out of memory restoring %ls\n", filename.c_str());
            return;
        }

        std::memcpy(buf, restored.data(), restored.size());
        SubstantiateBuffer(mOrigDevice1, &buf, size);
        buf_size = (UINT)size;
        free(buf);
        return;
    }

    DWORD size, read_size;
    void *buf = NULL;
    HANDLE f;

    f = CreateFile(filename.c_str(), GENERIC_READ, FILE_SHARE_READ, 0, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (f == INVALID_HANDLE_VALUE) {
        LogOverlayW(LOG_WARNING, L"Failed to load custom buffer resource %ls: %d\n", filename.c_str(), GetLastError());
        return;
    }

    size = GetFileSize(f, 0);
    buf = malloc(size); // malloc to allow realloc to resize it if the user overrode the size
    if (!buf) {
        LogOverlayW(LOG_DIRE, L"Out of memory loading %ls\n", filename.c_str());
        goto out_close;
    }

    if (!ReadFile(f, buf, size, &read_size, 0) || size != read_size) {
        LogOverlayW(LOG_WARNING, L"Error reading custom buffer from file %ls\n", filename.c_str());
        goto out_delete;
    }

    SubstantiateBuffer(mOrigDevice1, &buf, size);
    buf_size = (UINT)size;

    // TODO: Research for possible usefulness of RAM caching of loaded files.
    //if(G->track_region_hashes)
    //  InitializeHandleInfo(buf, buf_size);

out_delete:
    //if (!G->track_region_hashes)
    free(buf);
out_close:
    CloseHandle(f);
}
'@
$bufferReplacement = $bufferReplacement.TrimEnd().Replace($lf, $cppEol)
$cpp = $cpp.Substring(0, $bufferStart) + $bufferReplacement + $cppEol + $cppEol + $cpp.Substring($bufferEnd)

$loadStart = $cpp.IndexOf("void CustomResource::LoadFromFile(ID3D11Device *mOrigDevice1)", [System.StringComparison]::Ordinal)
$tab = ([char]9).ToString()
$extensionLine = $tab + 'ext = filename.substr(filename.rfind(L"."));'
$extensionStart = if ($loadStart -ge 0) {
    $cpp.IndexOf($extensionLine, $loadStart, [System.StringComparison]::Ordinal)
} else {
    -1
}
$successMarker = $cppEol + $tab + "if (SUCCEEDED(hr)) {"
$successStart = if ($extensionStart -ge 0) {
    $cpp.IndexOf($successMarker, $extensionStart, [System.StringComparison]::Ordinal)
} else {
    -1
}
if ($loadStart -lt 0 -or $extensionStart -lt 0 -or $successStart -lt 0) {
    throw "Could not locate the expected texture-loading block."
}

$textureReplacement = @'
    if (ZstdResourceLoader::EndsWithI(filename, L".dds.zst")) {
        std::vector<std::uint8_t> ddsBytes;
        std::wstring error;
        if (!ZstdResourceLoader::ReadAndDecompressFile(filename, ddsBytes, error)) {
            LogOverlayW(LOG_WARNING, L"Failed to decompress custom DDS resource %ls: %ls\n", filename.c_str(), error.c_str());
            return;
        }

        LogInfoW(L"Loading custom resource %s as Zstandard DDS, bind_flags=0x%03x\n", filename.c_str(), bind_flags);
        hr = DirectX::CreateDDSTextureFromMemoryEx(
            mOrigDevice1,
            ddsBytes.data(),
            ddsBytes.size(),
            0,
            D3D11_USAGE_DEFAULT,
            bind_flags,
            0,
            misc_flags,
            GetDDSFlags(),
            &resource,
            NULL,
            NULL);
    } else {
        ext = filename.substr(filename.rfind(L"."));
        if (!_wcsicmp(ext.c_str(), L".dds")) {
            LogInfoW(L"Loading custom resource %s as DDS, bind_flags=0x%03x\n", filename.c_str(), bind_flags);
            hr = DirectX::CreateDDSTextureFromFileEx(mOrigDevice1,
                    filename.c_str(), 0,
                    D3D11_USAGE_DEFAULT, bind_flags, 0, misc_flags,
                    GetDDSFlags(), &resource, NULL, NULL);
        } else {
            LogInfoW(L"Loading custom resource %s as WIC, bind_flags=0x%03x\n", filename.c_str(), bind_flags);
            hr = DirectX::CreateWICTextureFromFileEx(mOrigDevice1,
                    filename.c_str(), 0,
                    D3D11_USAGE_DEFAULT, bind_flags, 0, misc_flags,
                    GetWICFlags(filename), &resource, NULL);
        }
    }
'@
$textureReplacement = $textureReplacement.TrimEnd().Replace($lf, $cppEol)
$cpp = $cpp.Substring(0, $extensionStart) + $textureReplacement + $cpp.Substring($successStart)


$manifestOriginal = [System.IO.File]::ReadAllText($manifestPath)
$manifest = Normalize-Newlines -Text $manifestOriginal
if ($manifest -notmatch '"zstd"\s*,?') {
    $dependencyAnchor = '"directxtex",' + ([char]10).ToString() + '        "minhook",'
    $dependencyReplacement = '"directxtex",' + ([char]10).ToString() + '        "zstd",' + ([char]10).ToString() + '        "minhook",'
    $manifest = Replace-ExactlyOnce -Text $manifest -Old $dependencyAnchor -New $dependencyReplacement -Description "vcpkg Zstandard dependency"
}

$restoreOriginal = [System.IO.File]::ReadAllText($restoreScriptPath)
$restore = Normalize-Newlines -Text $restoreOriginal
if ($restore -notmatch 'x64-windows-static\\lib\\zstd\.lib') {
    $releaseLibraryAnchor = '    "x64-windows-static\lib\DirectXTex.lib",' + ([char]10).ToString() + '    "x64-windows-static\lib\minhook.x64.lib",'
    $releaseLibraryReplacement = '    "x64-windows-static\lib\DirectXTex.lib",' + ([char]10).ToString() + '    "x64-windows-static\lib\zstd.lib",' + ([char]10).ToString() + '    "x64-windows-static\lib\minhook.x64.lib",'
    $restore = Replace-ExactlyOnce -Text $restore -Old $releaseLibraryAnchor -New $releaseLibraryReplacement -Description "vcpkg Release zstd library check"

    $debugLibraryAnchor = '    "x64-windows-static\debug\lib\DirectXTex.lib",' + ([char]10).ToString() + '    "x64-windows-static\debug\lib\minhook.x64d.lib",'
    $debugLibraryReplacement = '    "x64-windows-static\debug\lib\DirectXTex.lib",' + ([char]10).ToString() + '    "x64-windows-static\debug\lib\zstd.lib",' + ([char]10).ToString() + '    "x64-windows-static\debug\lib\minhook.x64d.lib",'
    $restore = Replace-ExactlyOnce -Text $restore -Old $debugLibraryAnchor -New $debugLibraryReplacement -Description "vcpkg Debug zstd library check"
}

$projectOriginal = [System.IO.File]::ReadAllText($projectPath)
$project = Normalize-Newlines -Text $projectOriginal
if ($project -notmatch 'zstd\.lib;') {
    $directXtkLine = 'DirectXTK.lib;'
    $occurrences = ([regex]::Matches($project, [regex]::Escape($directXtkLine))).Count
    if ($occurrences -ne 3) {
        throw "Expected three DirectXTK link entries (Debug, Release, Zip Release), found $occurrences."
    }
    $project = $project.Replace($directXtkLine, $directXtkLine + ([char]10).ToString() + '        zstd.lib;')
}

[System.IO.File]::WriteAllText($cppPath, $cpp, [System.Text.UTF8Encoding]::new($false))
Write-Preserving-Newlines -Path $manifestPath -OriginalText $manifestOriginal -UpdatedText $manifest
Write-Preserving-Newlines -Path $projectPath -OriginalText $projectOriginal -UpdatedText $project
Write-Preserving-Newlines -Path $restoreScriptPath -OriginalText $restoreOriginal -UpdatedText $restore
Copy-Item -LiteralPath $helperSourcePath -Destination $helperDestinationPath -Force

$numstat = & git -C $RepositoryRoot diff --ignore-space-at-eol --numstat -- "DirectX11/CommandList.cpp"
if ($LASTEXITCODE -ne 0 -or !$numstat) {
    throw "Could not verify the patched CommandList.cpp diff."
}
$crlf = ([char]13).ToString() + ([char]10).ToString()
$lf = ([char]10).ToString()
$originalCrlf = ([regex]::Matches($cppOriginal, "\r\n")).Count
$originalLfOnly = ([regex]::Matches($cppOriginal, "(?<!\r)\n")).Count
$updatedCrlf = ([regex]::Matches($cpp, "\r\n")).Count
$updatedLfOnly = ([regex]::Matches($cpp, "(?<!\r)\n")).Count
$autocrlf = & git -C $RepositoryRoot config --get core.autocrlf
Write-Host "CommandList.cpp numstat: $numstat"
Write-Host "Line endings original CRLF=$originalCrlf LF=$originalLfOnly; updated CRLF=$updatedCrlf LF=$updatedLfOnly; core.autocrlf=$autocrlf"
$counts = ($numstat -split "\s+")
if ($counts.Count -lt 2 -or [int]$counts[0] + [int]$counts[1] -gt 500) {
    throw "The patch changed too many CommandList.cpp lines. Check line endings and source revision."
}

# The pinned upstream CommandList.cpp already contains legacy trailing spaces.
# Validate only the replacement blocks authored by this patch, then run Git's
# whitespace check on the smaller metadata/project files we changed.
if ($bufferReplacement -match '(?m)[ \t]+

Write-Host "Applied the Zstandard resource-loader patch to XXMI source revision $ExpectedCommit."
Write-Host "Added .dds.zst texture loading and .zst custom-buffer loading."
Write-Host "Added the pinned vcpkg zstd dependency and zstd.lib link entry."
Write-Host "The original .dds/.buf/.ib/.vb loading paths remain unchanged."
 -or $textureReplacement -match '(?m)[ \t]+

Write-Host "Applied the Zstandard resource-loader patch to XXMI source revision $ExpectedCommit."
Write-Host "Added .dds.zst texture loading and .zst custom-buffer loading."
Write-Host "Added the pinned vcpkg zstd dependency and zstd.lib link entry."
Write-Host "The original .dds/.buf/.ib/.vb loading paths remain unchanged."
) {
    throw "The new Zstandard C++ code contains trailing whitespace."
}

& git -C $RepositoryRoot diff --check -- "vcpkg.json" "DirectX11/DirectX11.vcxproj" "tools/restore-deps.ps1"
if ($LASTEXITCODE -ne 0) {
    throw "git diff --check found whitespace errors in the dependency/project changes."
}

Write-Host "Applied the Zstandard resource-loader patch to XXMI source revision $ExpectedCommit."
Write-Host "Added .dds.zst texture loading and .zst custom-buffer loading."
Write-Host "Added the pinned vcpkg zstd dependency and zstd.lib link entry."
Write-Host "The original .dds/.buf/.ib/.vb loading paths remain unchanged."
