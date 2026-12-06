# XXMI Zstandard runtime

The optimizer writes \`.zst\` resources. They cannot be loaded by the stock XXMI / 3DMigoto DLL. This separate experimental patch adds Zstandard decompression to the shared XXMI runtime used by GIMI, SRMI, and ZZMI.

## Pinned source

- Repository: https://github.com/SpectrumQT/XXMI-Libs-Package
- Version: v1.4.4
- Commit: \`78849a075731366c6e302353adff16bfcf23cf74\`
- License: GPL-3.0

The patch script checks the repository origin and exact commit before editing. It does not push to upstream or install the generated DLL.

## What the patch adds

- \`.dds.zst\`: decompress to the original DDS bytes, then pass the bytes to DirectXTK texture loading.
- \`.buf.zst\`, \`.ib.zst\`, \`.vb.zst\`: decompress to the original buffer bytes before the existing buffer creation path.
- Existing uncompressed \`.dds\`, \`.buf\`, \`.ib\`, and \`.vb\` loading paths remain unchanged.
- Invalid frames, extra/trailing data, unknown content sizes, and resources over 512 MiB are rejected.
- Decompression verifies the Zstandard checksum and happens during resource loading, not per draw call.

The patch does not re-encode textures or mesh data and does not reduce VRAM usage.

## Build locally

On Windows with Visual Studio 2022, Git, and the XXMI build dependencies installed:

\`\`\`powershell
git clone --recurse-submodules https://github.com/SpectrumQT/XXMI-Libs-Package.git .\XXMI-Libs-Package
git -C .\XXMI-Libs-Package checkout 78849a075731366c6e302353adff16bfcf23cf74
git -C .\XXMI-Libs-Package submodule update --init --recursive

.\scripts\apply_xxmi_zstd_patch.ps1 -XxmiPath .\XXMI-Libs-Package
.\XXMI-Libs-Package\tools\restore-deps.ps1
.\XXMI-Libs-Package\tools\build.ps1 -Configuration Release -SkipDependencyRestore -Rebuild
\`\`\`

Expected DLL: \`XXMI-Libs-Package\\x64\\Release\\d3d11.dll\`.

The automated workflow \`.github/workflows/xxmi-runtime-build.yml\` performs the same pinned patch and Release x64 build. It uploads \`XXMI-Zstandard-DLL-Release-x64\` as a downloadable build artifact.

## Launcher warning

XXMI Launcher normally deploys and validates its official \`d3d11.dll\`. A locally patched DLL may be replaced or rejected during repair, reinstall, update, or signature validation. The optimizer does not change Launcher settings or replace the DLL automatically.

Keep a clean official DLL backup and test the custom runtime in an isolated profile. Do not assume it will survive Launcher maintenance. Restore the official DLL through the normal Launcher-managed installation when finished testing.

## Compatibility status

A successful compile proves only that the DLL builds. It does not prove compatibility with every mod or importer version. Before relying on the patch, test representative \`.dds.zst\`, \`.buf.zst\`, \`.ib.zst\`, and \`.vb.zst\` resources in each of GIMI, SRMI, and ZZMI and compare the rendered result with the original mod.

The upstream project is GPL-3.0. Preserve its copyright and license notices and comply with the corresponding-source requirements when distributing a modified DLL.
