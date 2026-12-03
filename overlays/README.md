# Source compilation overlays

These files contain the dual-specific adaptation, not frozen game source trees or prebuilt asset banks. Both game checkouts remain external inputs and are copied into a new isolated work directory before any changes.

```sh
python3 tools/build-components.py \
  --phoenix-source /path/to/exact-phoenix-checkout \
  --blackjack-source /path/to/exact-blackjack-checkout \
  --output /path/to/new-components \
  --work-dir /path/to/new-work-directory \
  --pio /path/to/pinned-venv/bin/pio
```

Use `--plan` for a read-only drift check. `--prepare-only` applies the guarded patches and generates compact Blackjack banks and launcher artwork, without claiming to compile firmware. It does not create release artifacts. Every full build compiles original Phoenix first, extracts immutable arrays from that exact target ELF, and recompiles the compact launcher/Phoenix image. This first compile is required because the retained table contains target-ABI-padded C++ structs. A host compiler or textual initializer parser is not accepted as the byte oracle.

The PlatformIO and framework pins come from Phoenix's upstream firmware configuration. The Linux build environment needs PlatformIO 6.1.19, esptool 4.9.0, Zopfli 0.4.3, FFmpeg, Python 3.12 or newer, and the Xtensa Rust 1.97.0.0 toolchain with its matching vendored rust-src. Set `STARDUST_TOOLCHAIN` to the installed rustup toolchain name, normally `esp`. PlatformIO installs the pinned GCC and partition generator before the Rust compile. The build reads both versions from the source manifests and leaves the external checkouts untouched.

The optional Phoenix coin cache reconstructs the native Xtensa sampler's 847,104 bytes. The build records whether the cache matches the exact sampler and coin artwork sources. A change to those inputs uses Phoenix's own sampler. The firmware verifies the reconstructed data before exposing it to the renderer.

The qualified Blackjack sprite and font banks use the existing ROM inflater during the two 120 ms display recovery intervals. The loading frame uses its own small bitmap and appears before audio decode. The game sees the asset banks only after every inflate passes its size and zlib checks. A change to either qualified bank keeps the original loading-first schedule until the new assets can be timed on a StickS3.

Every patch hunk requires a unique, exact preimage. Unrelated upstream changes and manifest version bumps remain eligible, while changed/ambiguous adaptation points stop before output generation and require review. `guards.json` retains reviewed file digests as provenance rather than a whole-file freeze. The boot transformation uses the same strict contextual policy and preserves upstream PMU, I2C-timeout and hardware-initialization flow. No patch fuzz or replacement with an older complete game snapshot is permitted. The existing upstream firmware builder retains its linked-stack and IRAM/DRAM alias audits. The suite additionally enforces the exact known bootloader/table digests, both app capacities and the reserved RTC appearance handoff range.

The launcher shell is generated from the already-published `media/selector.png`. Runtime Blackjack cards are generated from that exact Blackjack checkout's normal-size sprite records, retaining mirrored edge sampling and rounded corners. Its packed banks and Phoenix arrays are decoded back to their original bytes during generation. Audio uses lossless FLAC, with deterministic metadata and a byte-for-byte PCM round trip. Generated arrays are written only beneath the work directory.

The added dr_flac decoder is fetched from [mackron/dr_libs](https://github.com/mackron/dr_libs) at commit `09e1d68709127b32e74c0029e04198df6ee0b4b2`, SHA-256 `bd569c910a7c465e481fd50af84e2871e81e2154e30ac510d98f953cc0d5a546`. The fetched header retains its complete public-domain/MIT-0 notices. Existing game artwork, fonts and audio keep their upstream provenance and rights status; these build overlays do not grant additional rights.

When Blackjack supports the `dual-boot-preferences` feature, the build adds the shared launch setting to both games. Each verifies the complete dual partition table and flash size before using it. DBP1 records use the two unallocated 4 KiB sectors at `0x7fe000` and `0x7ff000`. Each save keeps the previous sector, verifies a CRC and uses a separate final write to commit. Restarting with a missing or ambiguous record opens the selector. The seven firmware writes preserve both preference sectors.

The output tree contains only the six compiled/verified component inputs and `component-build.json`. The package builder remains responsible for curated release assembly and source-lock validation. No build action opens serial ports, flashes hardware or changes releases.
