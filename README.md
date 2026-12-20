# XXMI Mods Optimizer

Windows tool for losslessly compressing statically referenced DDS / BUF / IB / VB resources in GIMI, SRMI, and ZZMI mods.

## Use

1. Run `XXMIModOptimizer.exe`.
2. Choose one of the two modes:
   - **전체 Mods 폴더 선택**: select the game's `Mods` folder to process every detected mod.
   - **단일 모드 폴더 선택**: select one mod folder. Its mod INI may be directly inside it or at any depth in a subfolder. INI references are resolved relative to each INI file.
3. The app creates a separate optimized copy. Full mode processes every detected mod. Single-mod mode copies and optimizes only the selected folder, including nested INIs and assets; parent folders and sibling mods are not copied. Its clean output is created beside the selected folder as `<SelectedFolder>_Optimized` (or a numbered suffix if that name already exists). The output contains only the ready-to-use mod folder contents, with no report, manifest, or wrapper directory. Replace only that output folder at the selected folder's original location.
4. To undo an optimized candidate, choose **압축 버전 복원** and select the actual optimized `Mods` folder or single-mod folder. The wrapper `XXMI_Optimized_...` folder, `batch-report.json`, and `manifests` directory are not required. The app creates a separate `XXMI_Restored_...` copy, decompresses `.dds.zst`, `.buf.zst`, `.ib.zst`, and `.vb.zst` files, and restores matching INI references. The selected folder remains unchanged.

The app keeps the original folder structure, other assets, and empty directories. It adds compressed `.zst` resources and updates only the copied INI files that refer to them. After the compressed file and INI rewrite are verified, the corresponding raw DDS / BUF / IB / VB file is removed from the **optimized copy**. The selected source folder is never modified.

Full Mods mode also includes diagnostic reports and manifests in its wrapper output. Single-mod mode omits those sidecar files and leaves only the finished optimized folder. Unreferenced resources and files that did not become smaller remain unchanged.

## Important

- `.zst` resources require the matching custom XXMI runtime. The stock XXMI / 3DMigoto DLL cannot read them.
- The optimizer does not modify, install, or replace `d3d11.dll`.
- In full mode, the generated `Mods` directory is a complete replacement tree. In single-mod mode, the generated `<SelectedFolder>_Optimized` directory replaces only the selected mod folder after testing (rename it to the original folder name when swapping it in); keep its original parent and sibling folders in place so external relative paths can still resolve.
- The content-only restore action restores `.dds.zst`, `.buf.zst`, `.ib.zst`, and `.vb.zst` files referenced by the selected folder's INI files; unrelated or unreferenced `.zst` files are left untouched. It refuses to overwrite an existing raw file. Without the optimizer manifest, original SHA-256 values are unavailable, so successful Zstandard decompression is checked but byte-for-byte identity with the deleted original cannot be independently proven.
- Test the generated optimized copy in an isolated setup before replacing your active Mods folder.
- Compression is lossless: every generated Zstandard resource is decompressed and SHA-256 checked against its source.
- The scanner follows static INI `filename =` references. It cannot guarantee detection of paths constructed dynamically by scripts.
- If an INI already points to a compressed `.zst` resource while its raw counterpart is still present, the app stops because an earlier experimental build may have modified the active Mods folder. Restore a clean original backup before retrying.

## Custom runtime

The shared XXMI runtime patch is pinned to `SpectrumQT/XXMI-Libs-Package` v1.4.4, commit `78849a075731366c6e302353adff16bfcf23cf74`. Build and deployment notes are in [the runtime integration guide](docs/XXMI_RUNTIME_INTEGRATION.md).

Launcher repair or updates may restore the official DLL. Keep a clean backup and do not assume a locally modified DLL will survive maintenance. Compatibility still requires in-game testing with each importer and mod type.

## Development

Requires Python 3.11 on Windows.

```powershell
py -3.11 -m pip install -e .
py -3.11 -m mod_optimizer
```

Run tests:

```powershell
py -3.11 -m unittest discover -s tests -v
```

The Windows standalone EXE and custom runtime DLL are built by the GitHub Actions workflows in `.github/workflows/`.
