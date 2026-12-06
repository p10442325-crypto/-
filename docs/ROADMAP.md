# Roadmap

## v0.2.0 — safe analysis and clean-copy MVP

- [x] Scan 3DMigoto/GIMI mod folders.
- [x] Parse static INI filename references.
- [x] Report DDS format, dimensions and mip levels.
- [x] Identify exact duplicate files by SHA-256.
- [x] Create a separate copy excluding user-selected unreferenced candidates.
- [x] Re-scan before copying to reject stale analysis.
- [x] Unit tests for analysis and clean-copy safety.

## v0.3.0-alpha2 — lossless Zstandard asset preview

- [x] Compress DDS / BUF / IB / VB assets with Zstandard.
- [x] Keep a file raw when compression does not reduce its size.
- [x] Decompress every generated frame and verify exact SHA-256 equality.
- [x] Preserve non-payload metadata separately.
- [x] Write a manifest that maps original resource paths to stored paths.
- [x] Keep the source mod unchanged and mark output as non-installable by stock 3DMigoto.
- [x] Add GUI and CLI entry points.

## v0.4.0-alpha1 — custom runtime package candidate

- [x] Compress statically referenced DDS/BUF/IB/VB assets only.
- [x] Keep unreferenced or non-beneficial assets at their original paths.
- [x] Verify compressed payloads by restoring and comparing SHA-256.
- [x] Add the .zst suffix to INI filename entries only for successfully compressed assets.
- [x] Preserve INI comments, path spelling, line endings and common encodings.
- [x] Write a runtime manifest and a clear non-installable warning.
- [x] Add GUI and CLI entry points.
- [x] Add unit tests for INI rewrites, compression, source preservation and stale-report rejection.
- [x] Run the full Windows test suite and verify a Windows standalone executable.

## v0.5-alpha — shared XXMI Zstandard runtime prototype (GIMI / SRMI / ZZMI)

- [x] Add a bounded Zstandard frame reader to a local patch workflow for XXMI-Libs-Package v1.4.4.
- [x] Extend CustomResource::LoadBufferFromFile() to load .buf.zst / .ib.zst / .vb.zst into memory.
- [x] Extend CustomResource::LoadFromFile() to recognize .dds.zst and use CreateDDSTextureFromMemoryEx().
- [x] Retain existing raw .dds / .buf / .ib / .vb loading paths.
- [x] Reject malformed, unknown-size, multi-frame, trailing-data and over-512-MiB inputs.
- [x] Keep decompression in the existing one-time resource creation path, not per draw call.
- [x] Add an exact-source patch script and a Windows Release x64 build workflow.
- [x] Verify the patched shared XXMI DLL build in GitHub Actions (Windows Release x64 compile and DLL artifact upload succeeded).
- [x] Document GIMI / SRMI / ZZMI as separate game importers using the common XXMI DLL layer.
- [x] Report equivalent savings for the statically INI-referenced payload subset in preview and runtime-candidate results.
- [x] Distinguish all-payload preview savings from the conservative runtime-candidate savings.
- [ ] Verify the patched runtime can be deployed without XXMI Launcher repair/update or integrity checks replacing/rejecting it.
- [ ] Test .dds.zst / .buf.zst / .ib.zst / .vb.zst with GIMI (Genshin Impact) in an isolated profile.
- [ ] Repeat the same resource test matrix with SRMI (Honkai: Star Rail).
- [ ] Repeat the same resource test matrix with ZZMI (Zenless Zone Zero).
- [ ] Compare screenshots, resource descriptors, loading time and memory use for each importer.

## v0.6 — batch processing and runtime lifecycle

- [x] CLI batch accepts explicit mod roots or discovers INI-bearing mod folders under a parent; each mod remains separate. (Issue #2)
- [x] Batch analyze, preview, and build runtime candidates; report per-mod progress and continue after individual failures.
- [x] Write per-mod result rows and aggregate CSV/JSON summaries (input/output bytes, savings, compressed/raw counts, diagnostics, failures); compressed package actions retain their own manifests.
- [x] Use indexed output names, reject overlapping source roots and existing/overlapping output folders; never modify source mods.
- [x] Add GUI parent-folder discovery, operation selection, per-mod progress, and between-mod cancellation.
- [x] Runtime batch emits a delta overlay containing only changed INIs and newly compressed payloads, preserving relative paths; it never asks the user to replace the whole game Mods folder.
- [x] Keep preview output separate from install-oriented output; preview is explicitly non-installable.
- [x] Show file-level batch progress during preview/runtime packaging and include DDS / BUF / IB / VB resource-type labels.
- [ ] Add GUI manual multi-select, dry-run, and restart/resume support.
- [x] Embed runtime build metadata: upstream repository and exact commit, patch version, architecture/configuration, optimizer commit, DLL SHA-256.
- [x] Compare candidate/runtime manifests and DLL SHA-256; fail closed on unknown or mismatched runtime before manual activation.
- [x] Weekly check the upstream default-branch HEAD against the pinned commit and report drift without patching or replacing DLLs.
- [x] Inspect a user-selected installed DLL read-only (SHA-256 and PE architecture), compare it with an explicit known-good baseline or build manifest, and never overwrite an existing baseline.
- [ ] Extend the update report with release-tag tracking and a reviewed patch-rebase workflow.
- [ ] Add reviewed rebase workflow for new upstream revisions, native decompression regression tests, and rollback/official-DLL restore with hash verification. (Issue #3)
- [x] Document the difference between XXMI Launcher updates and XXMI-Libs-Package runtime updates.

## v1.0 — release candidate

- [ ] Validate game-specific INI/path handling against representative GIMI, SRMI, and ZZMI mods.
- [ ] Test a mix of XXMI mods including texture and model-heavy cases across all three importers.
- [ ] Compare screenshots and resource descriptors with the original mods.
- [ ] Measure disk-size savings and load-time overhead.
- [ ] Add a runtime version check and fallback behavior.
- [ ] Publish source/build instructions while complying with the upstream GPL-3.0 license.

The runtime candidate generated by v0.4 is not installable by stock XXMI/3DMigoto. It needs the separately patched runtime described in docs/XXMI_RUNTIME_INTEGRATION.md. The current local test has passed according to the user; keep per-game/version details in the compatibility matrix. A successful compile alone is not proof of in-game compatibility.

## XUBC7 research (deferred)

- [ ] Decide whether to build a BC7-block-preserving XUBC7 encoder path or accept pixel decode + BC7 re-encode.
- [ ] If re-encoding, compare every mip against the source DDS with perceptual image metrics and visual review.
- [ ] Keep the XUBC7 path opt-in and separate from the lossless Zstandard path.

Basis Universal v2.5 docs describe XUBC7 as supercompressed BC7, but the existing compressor path for DDS inputs is not a drop-in lossless wrapper for already-compressed BC7 DDS blocks.
