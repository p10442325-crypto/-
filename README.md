# XXMI Mods Optimizer

Windows tool for losslessly compressing statically referenced DDS / BUF / IB / VB resources in GIMI, SRMI, and ZZMI mods.

## Use

1. Run \`XXMIModOptimizer.exe\`.
2. Select the game's \`Mods\` folder.
3. The app scans the mods and creates a complete copy beside the original:

   \`XXMI_Optimized_YYYYMMDD_HHMMSS/Mods\`

The app keeps the original folder structure, other assets, and empty directories. It adds compressed `.zst` resources and updates only the copied INI files that refer to them. After the compressed file and INI rewrite are verified, the corresponding raw DDS / BUF / IB / VB file is removed from the **optimized copy**. The source `Mods` folder is never modified.

The output folder also contains `batch-report.json`, per-mod manifests, and `removed-originals-from-candidate.txt` as a record of raw files removed from the copy. Unreferenced resources and files that did not become smaller remain unchanged.

## Important

- \`.zst\` resources require the matching custom XXMI runtime. The stock XXMI / 3DMigoto DLL cannot read them.
- The optimizer does not modify, install, or replace \`d3d11.dll\`.
- Test the generated \`XXMI_Optimized_.../Mods\` copy in an isolated setup before replacing your active Mods folder.
- Compression is lossless: every generated Zstandard resource is decompressed and SHA-256 checked against its source.
- The scanner follows static INI \`filename =\` references. It cannot guarantee detection of paths constructed dynamically by scripts.
- If an INI already points to a compressed `.zst` resource while its raw counterpart is still present, the app stops because an earlier experimental build may have modified the active Mods folder. Restore a clean original Mods backup before retrying.

## Custom runtime

The shared XXMI runtime patch is pinned to \`SpectrumQT/XXMI-Libs-Package\` v1.4.4, commit \`78849a075731366c6e302353adff16bfcf23cf74\`. Build and deployment notes are in [the runtime integration guide](docs/XXMI_RUNTIME_INTEGRATION.md).

Launcher repair or updates may restore the official DLL. Keep a clean backup and do not assume a locally modified DLL will survive maintenance. Compatibility still requires in-game testing with each importer and mod type.

## Development

Requires Python 3.11 on Windows.

\`\`\`powershell
py -3.11 -m pip install -e .
py -3.11 -m mod_optimizer
\`\`\`

Run tests:

\`\`\`powershell
py -3.11 -m unittest discover -s tests -v
\`\`\`

The Windows standalone EXE and custom runtime DLL are built by the GitHub Actions workflows in \`.github/workflows/\`.

## Nahida Model Viewer

The GUI includes a `Nahida 모델 뷰어 열기` button. Select one **original, uncompressed mod folder** (the folder containing that mod's INI files); the app forwards it to Nahida Desktop using its `--model-viewer` launch option. If the standard per-user installation is not found, select `nahida-desktop.exe` manually.

Do not select the optimizer's compressed candidate when its INI files point to `.zst` resources. The launcher detects those references and asks you to use the original mod folder instead. Nahida Desktop is a separate application and must be installed: [GitHub Releases](https://github.com/myparsleycat/nahida-desktop/releases) · [Model Viewer guide](https://desktop.nahida.live/features/mod-manager/model-viewer).
