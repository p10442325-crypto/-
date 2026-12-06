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
- [ ] Run the Windows CI workflow and verify the packaged GUI executable.

## v1.0 — runtime integration

- [ ] Identify the exact XXMI/GIMI runtime fork and revision to target.
- [ ] Add a resource-provider layer that can read .zst assets from the manifest.
- [ ] Decompress resource bytes in memory and create the same Direct3D texture/buffer as the current loader.
- [ ] Preserve DDS headers, DXGI formats, mip levels, buffer stride and index format.
- [ ] Add a cache so compressed assets are decoded once rather than every draw.
- [ ] Fall back to the existing loose-file loading path.
- [ ] Verify behavior with the sample mod and a broader set of community mods.

The v0.3 preview is only a storage-size experiment. A .zst file cannot be used by an unmodified 3DMigoto resource loader.

## XUBC7 research (deferred)

- [ ] Decide whether to build a BC7-block-preserving XUBC7 encoder path or accept pixel decode + BC7 re-encode.
- [ ] If re-encoding, compare every mip against the source DDS with perceptual image metrics and visual review.
- [ ] Keep the XUBC7 path opt-in and separate from the lossless Zstandard path.

Basis Universal v2.5 docs describe XUBC7 as supercompressed BC7, but its compressor's DDS source path is limited to supported uncompressed DDS formats. A compressed BC7 input therefore cannot currently be sent straight to the XUBC7 encoder and assumed to preserve the original BC7 blocks.
