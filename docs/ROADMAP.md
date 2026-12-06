# Roadmap

## v0.2.0 — safe analysis and clean-copy MVP

- [x] Scan 3DMigoto/GIMI mod folders.
- [x] Parse static INI filename references.
- [x] Report DDS format, dimensions and mip levels.
- [x] Identify exact duplicate files by SHA-256.
- [x] Create a separate copy excluding user-selected unreferenced candidates.
- [x] Re-scan before copying to reject stale analysis.
- [x] Unit tests for analysis and clean-copy safety.

## v0.3.0-alpha1 — XUBC7 texture preview

- [x] Detect a Basis Universal executable with XUBC7 support.
- [x] Create an opt-in XUBC7 KTX2 output folder without touching source DDS.
- [x] Preserve the source texture's linear/sRGB intent when choosing CLI flags.
- [x] Validate KTX2 signature, XUBC7 supercompression scheme and DFD color model.
- [x] Validate image dimensions and mip count.
- [x] Write before/after size report.
- [x] Clearly label the KTX2 folder as non-installable with stock 3DMigoto.
- [x] Unit tests using a fake basisu executable process.
- [ ] Run end-to-end conversion using a real Basis Universal v2.50+ binary and inspect the actual texture output.
- [ ] Compare decoded output against the source DDS using image metrics and human visual inspection.

Important codec detail: XUBC7 quality 100 disables its lossy DCT stage and losslessly supercompresses the BC7 blocks produced by its base encoder. If the input is an existing DDS, the encoder decodes its pixels and may generate new BC7 blocks. Therefore the output is not guaranteed to be bit-identical to the input DDS.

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

Runtime format support is not included yet. A compressed KTX2/Zstandard file cannot be used by an unmodified 3DMigoto resource loader just by changing the filename extension.
