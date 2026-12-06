# XXMI / 3DMigoto Zstandard runtime patch

## Scope

This patch adds **lossless Zstandard file loading** to a private/local checkout of XXMI-Libs-Package. It does not change the contents of DDS textures or model buffers: the original bytes are restored in memory before the existing resource-creation functions receive them.

The patch is pinned to the XXMI-Libs-Package v1.4.4 source revision:

- Repository: https://github.com/SpectrumQT/XXMI-Libs-Package
- Commit: 78849a075731366c6e302353adff16bfcf23cf74
- License: upstream GPL-3.0 (see the upstream LICENSE.GPL.txt)

The patch script does not push changes to the upstream project. It changes only the local checkout supplied with -XxmiPath.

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

## Safety and current status

- This is a prototype integration patch. A successful compile does not prove compatibility with every game, launcher, or mod.
- Do not replace an installed XXMI DLL with a locally built one until it has been tested in a separate game installation/profile and can be rolled back.
- First test one small .buf.zst resource, then one small BC7 DDS, then a full sample mod. Compare image output and resource sizes against the original loose files.
- Keep a copy of the original XXMI installation and use the normal launcher-managed installation unless the project's maintainers document another supported method.
- The upstream XXMI project is GPL-3.0. Preserve its copyright and license notices; if you distribute a modified DLL, review and comply with the GPL-3.0 corresponding-source requirements.

This patch preserves texture and mesh payload bytes exactly. It does not transcode images and does not reduce VRAM usage. Its expected gain is reduced disk usage for assets that Zstandard can compress, at the cost of a small amount of CPU time and temporary RAM during initial resource creation.
