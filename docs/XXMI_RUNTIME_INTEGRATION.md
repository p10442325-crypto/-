# XXMI / 3DMigoto Zstandard runtime patch

## Scope

This patch adds **lossless Zstandard file loading** to a private/local checkout of the shared XXMI-Libs-Package. It does not change the contents of DDS textures or model buffers: the original bytes are restored in memory before the existing resource-creation functions receive them.

The intended targets are the GIMI (Genshin Impact), SRMI (Honkai: Star Rail), and ZZMI (Zenless Zone Zero) Model Importers managed by XXMI Launcher. This prototype modifies the shared XXMI DLL layer rather than maintaining three separate decompression implementations. It does not replace game-specific importer configuration or ShaderFixes. A common DLL patch is the correct shared-layer approach. A user-reported manual smoke test confirmed that the custom DLL applied, the game launched, and runtime-candidate compressed resources displayed normally in the user's XXMI test environment. Keep the exact game/importer/Launcher versions in a per-game test matrix before making broad compatibility claims.

The patch is pinned to the XXMI-Libs-Package v1.4.4 source revision:

- Repository: https://github.com/SpectrumQT/XXMI-Libs-Package
- Commit: 78849a075731366c6e302353adff16bfcf23cf74
- License: upstream GPL-3.0 (see the upstream LICENSE.GPL.txt)

The patch script does not push changes to the upstream project. It changes only the local checkout supplied with -XxmiPath.

## Build identity and candidate compatibility check

The Windows runtime workflow writes `runtime-build-manifest.json` beside the built `d3d11.dll`. It records the exact upstream repository/commit, patch identifier (`xxmi-zstd-resource-loader-v1`), Release/x64 configuration, optimizer commit, intended importer family, supported compressed suffixes, and the DLL's SHA-256. The workflow verifies the checked-out upstream commit before writing this metadata.

Runtime candidate folders carry the same runtime contract in `runtime-manifest.json`. After extracting the DLL build artifact, compare it with a candidate before using that candidate:

    py -3.11 scripts/verify_xxmi_runtime.py .\MyMod_runtime_candidate .\XXMI-Zstandard-DLL-Release-x64

The check fails closed if the upstream commit, patch identifier, architecture, or build configuration differs, or if the DLL's SHA-256 no longer matches its build manifest. It is a read-only compatibility check: it does not install, replace, or activate the DLL and does not alter XXMI Launcher settings. Keep the official DLL backup and use an isolated test profile for any manual runtime deployment.

## Read-only inspection of the installed DLL

Use this only when you need to determine whether a Launcher update or repair changed the DLL you previously tested. Select the exact DLL path yourself; the tool does not search XXMI installation folders or infer an active instance.

Save a known-good hash snapshot to a separate location:

    py -3.11 scripts/inspect_xxmi_runtime.py "D:\XXMI\selected-instance\d3d11.dll" --save-baseline "D:\RuntimeSnapshots\xxmi-known-good.json"

Compare it later:

    py -3.11 scripts/inspect_xxmi_runtime.py "D:\XXMI\selected-instance\d3d11.dll" --baseline "D:\RuntimeSnapshots\xxmi-known-good.json"

Optionally verify against the build artifact manifest:

    py -3.11 scripts/inspect_xxmi_runtime.py "D:\XXMI\selected-instance\d3d11.dll" --manifest "D:\Temp\XXMI-Zstandard-DLL-Release-x64\runtime-build-manifest.json"

The inspector reports the file SHA-256, PE architecture, baseline hash comparison, and (when requested) the manifest filename/hash check. A changed baseline means only that the file bytes differ; it does not prove why they changed or that a rebuild is required. The baseline JSON is written only to the explicit destination and existing files are never overwritten. This tool never installs, replaces, patches, activates, or modifies the selected DLL.


## Shared runtime scope

XXMI Launcher manages GIMI, SRMI, and ZZMI as separate Model Importers. Their game-specific configuration and mod contents remain separate, while `XXMI-Libs-Package` supplies the common XXMI DLL layer. The prototype adds decompression at that shared resource-loading layer.

The current XXMI Launcher source declares `XXMI` as a package dependency for GIMI, SRMI, and ZZMI importer packages. See the [GIMI package](https://github.com/SpectrumQT/XXMI-Launcher/blob/main/src/xxmi_launcher/core/packages/model_importers/gimi_package.py), [SRMI package](https://github.com/SpectrumQT/XXMI-Launcher/blob/main/src/xxmi_launcher/core/packages/model_importers/srmi_package.py), [ZZMI package](https://github.com/SpectrumQT/XXMI-Launcher/blob/main/src/xxmi_launcher/core/packages/model_importers/zzmi_package.py), and the shared [XXMI Migoto package manager](https://github.com/SpectrumQT/XXMI-Launcher/blob/main/src/xxmi_launcher/core/packages/migoto_package.py). This is why the runtime decompression belongs in the shared XXMI DLL layer rather than in three separate game-specific DLLs.

The user has reported a successful in-game smoke test with the custom runtime and compressed candidate resources. For release-grade compatibility records, track the tested GIMI, SRMI, and ZZMI importer versions separately. Also verify whether launcher update, repair, package-signature, or integrity-check operations replace or reject a locally modified DLL. Do not assume a manual DLL replacement will persist through launcher maintenance.

## What it changes

- **.dds.zst**: decompresses to the original DDS bytes, then calls DirectXTK's CreateDDSTextureFromMemoryEx().
- **.buf.zst, .ib.zst, .vb.zst**: decompresses to the original bytes, then passes a malloc-owned buffer to the existing SubstantiateBuffer() function. This is important because that function may resize the buffer with realloc().
- Original .dds, .buf, .ib, and .vb paths remain unchanged.
- Adds the vcpkg zstd package and links zstd.lib in Debug, Release, and Zip Release configurations.

The loader rejects malformed frames, concatenated frames or trailing bytes, unknown frame content sizes, resources above 512 MiB, and restored sizes that cannot fit the existing D3D11 buffer size type. Zstandard checksum validation is performed during decompression. It does not extract temporary files to disk.

## Apply locally

Clone the exact source and its submodules:

    git clone --recurse-submodules https://github.com/SpectrumQT/XXMI-Libs-Package.git .\XXMI-Libs-Package
    git -C .\XXMI-Libs-Package checkout 78849a075731366c6e302353adff16bfcf23cf74
    git -C .\XXMI-Libs-Package submodule update --init --recursive

From this optimizer repository, run:

    .\scripts\apply_xxmi_zstd_patch.ps1 -XxmiPath .\XXMI-Libs-Package
    .\XXMI-Libs-Package\tools\restore-deps.ps1
    .\XXMI-Libs-Package\tools\build.ps1 -Configuration Release -SkipDependencyRestore -Rebuild

Expected output DLL:

    XXMI-Libs-Package\x64\Release\d3d11.dll

The source pin is intentional: the patch script checks both the Git remote and exact commit before changing files. If upstream changes, the patch stops rather than guessing at a different source layout.

## Automated build

.github/workflows/xxmi-runtime-build.yml performs the same patch and Release x64 build on a Windows 2022 runner. The resulting DLL is uploaded as a GitHub Actions artifact for 30 days.

## XXMI Launcher deployment and signature behavior

The XXMI Launcher implementation in `src/xxmi_launcher/core/packages/migoto_package.py` deploys the official `d3d11.dll` from its package before launch, checks the deployed library signatures, and can offer an automatic package repair when validation fails. Its `unsafe_mode` branch skips automatic re-deployment when a third-party DLL has a different signature. This behavior means the custom Zstandard DLL cannot be treated as a normal drop-in replacement in a standard Launcher profile. The optimizer does not modify the Launcher configuration or enable unsafe mode on the user's behalf.

## When does the custom DLL actually need rebuilding?

- **XXMI Launcher application/UI update:** does not by itself require replacing or rebuilding the custom DLL. The patched DLL is built from XXMI-Libs-Package, not from the Launcher's UI application.
- **Game importer or configuration update:** does not automatically require a DLL rebuild. Re-test the affected importer when its runtime-loading behavior or compatibility contract changes.
- **XXMI-Libs-Package source revision change:** review the upstream diff first. Rebase and rebuild only through the reviewed patch process when relevant loader code, APIs, ABI, dependencies, or patch anchors change; then run native and per-game regression tests.
- **Launcher repair/reinstall or package deployment:** may put the official DLL back in place. Compare the explicitly selected DLL with the known-good SHA-256 baseline. A changed hash means the file changed, not that the new upstream source requires a rebuild. Confirm which DLL is now active before using a .zst candidate.

There is no routine replace-the-DLL-after-every-XXMI-update step. Keep the last-known-good custom DLL and official DLL backup separate, and never let the optimizer replace either automatically.

## Safety and current status

- This is a prototype integration patch against the shared XXMI DLL v1.4.4. The user-reported live smoke test passed for their setup, but that does not automatically cover every importer version, launcher maintenance path, resource combination, or mod.
- The user's test used an XXMI `unsafe_mode` profile and completed successfully. Keep this kind of custom-DLL testing isolated, preserve a clean copy of the official DLL, and verify that the normal launcher-managed installation can be restored.
- XXMI Launcher currently deploys `d3d11.dll` from its signed XXMI package before launch and validates deployed library signatures when `unsafe_mode` is disabled. A locally modified DLL will not match the official signature and may trigger the Launcher's repair/restore flow. The Launcher source exposes an `unsafe_mode` path that skips automatic deployment of signature-mismatched third-party DLLs; this is an explicitly unsafe experimental option, not a normal supported install method. Use only an isolated profile, understand the risks, and keep a clean backup. Never assume a modified DLL will survive package updates or repairs.
- Expand the successful smoke test into a per-game matrix covering representative .dds.zst, .buf.zst, .ib.zst, and .vb.zst resources, plus more than one mod sample. Compare rendered output and restored resource hashes against the original loose files.
- Keep a copy of the original XXMI installation and use the normal launcher-managed installation unless the project's maintainers document another supported method.
- The upstream XXMI project is GPL-3.0. Preserve its copyright and license notices; if you distribute a modified DLL, review and comply with the GPL-3.0 corresponding-source requirements.

This patch preserves texture and mesh payload bytes exactly. It does not transcode images and does not reduce VRAM usage. Its expected gain is reduced disk usage for assets that Zstandard can compress, at the cost of a small amount of CPU time and temporary RAM during initial resource creation.


## Upstream update watch

A scheduled GitHub Actions workflow checks the current default-branch commit of `SpectrumQT/XXMI-Libs-Package` against the pinned revision. It reports whether the pinned revision is current, behind, or has diverged from upstream. Run the check manually with:

    py -3.11 scripts/check_xxmi_upstream.py

This is a notification/check only. It never checks out a new upstream revision for patching, rewrites the pinned commit, builds a replacement DLL, or changes a user's installed runtime. New revisions require a reviewed patch-anchor update, native tests, and a successful build.
