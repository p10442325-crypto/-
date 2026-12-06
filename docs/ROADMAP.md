# Roadmap

## v0.2.0 — safe analysis and clean-copy MVP

- [x] Scan 3DMigoto/GIMI mod folders.
- [x] Parse static INI filename references.
- [x] Report DDS format, dimensions and mip levels.
- [x] Identify exact duplicate files by SHA-256.
- [x] Create a separate copy excluding user-selected unreferenced candidates.
- [x] Re-scan before copying to reject stale analysis.
- [x] Unit tests for analysis and clean-copy safety.

## v0.3 — texture compression proof of concept

- [ ] Detect Basis Universal version and the basisu executable.
- [ ] Add an opt-in XUBC7 conversion experiment for BC7 DDS inputs.
- [ ] Preserve sRGB/linear intent and mip-level information.
- [ ] Report before/after file sizes.
- [ ] Decode converted KTX2 back to BC7 DDS for visual and binary comparison.
- [ ] Do not replace source files or mark output as game-installable.

Important codec detail: XUBC7 lossless mode is lossless relative to the BC7 blocks produced by its base encoder. When the input is an existing DDS, the encoder may decode and re-encode the image before supercompression, so the resulting BC7 blocks are not guaranteed to match the source DDS bit-for-bit. Every conversion must be validated against the original.

## v0.4 — model-data compression experiments

- [ ] Add optional Zstandard compression for BUF/IB files.
- [ ] Verify exact byte-for-byte restoration.
- [ ] Measure compression ratios on real model buffers.
- [ ] Keep original file naming and metadata in a manifest.

## v1.0 — runtime integration research

- [ ] Identify the exact XXMI/GIMI runtime fork and revision to target.
- [ ] Design a resource-provider interface for compressed assets.
- [ ] Prototype a single texture load path before touching buffer resources.
- [ ] Maintain compatibility with existing INI resource names and DXGI formats.
- [ ] Add runtime cache and failure fallback to original loose files.
- [ ] Build and test against a legally usable local test setup.

Runtime format support is not included in v0.2.0. A compressed KTX2/Zstandard file cannot be used by an unmodified 3DMigoto resource loader just by changing the filename extension.
