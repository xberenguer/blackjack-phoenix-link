#!/usr/bin/env python3
"""Compile compact StickS3 components from two external exact source checkouts.

Never opens serial, flashes, pushes, or edits either source checkout. The game
asset banks are generated from the exact inputs in the isolated work tree.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tomllib
import urllib.request
import zlib

ROOT = Path(__file__).resolve().parents[1]
OVERLAYS = ROOT / "overlays"
BOOT_SHA = "1776e4dd896a69d0a5c2e79957b0e2a88aa4129b1381d6478683515a1f6af343"
TABLE_SHA = "dc38990eb958456863d4788d494f5af589a217ac3f831021cbda2fb7d7c2c0da"
SELECTOR_SHA = "4d0c8f7c613a2b037aebf34593914813b846dcba3105748891ad0461ee402a20"
FLAC_COMMIT = "09e1d68709127b32e74c0029e04198df6ee0b4b2"
FLAC_SHA = "bd569c910a7c465e481fd50af84e2871e81e2154e30ac510d98f953cc0d5a546"
FLAC_URL = f"https://raw.githubusercontent.com/mackron/dr_libs/{FLAC_COMMIT}/dr_flac.h"
ROM_PRELOAD_BANKS = {
    "sprites.bin": "5a4aefe3ba89e10b419cc55ca24547adcd089a2779405d893823e84d7199c8e6",
    "fonts.bin": "4d6f2aae8613c6a2e8db828ef36e9ff6a7b83441f6a44d5f19e99f9dc2ca65fc",
}
SKIP = {".git", ".pio", ".build", "build", "build-waveshare175c", "__pycache__", "target", ".vendor"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(path):
    return sha(Path(path).read_bytes())


def run(command, *, cwd=None, env=None):
    print("+ " + " ".join(map(str, command)), flush=True)
    subprocess.run(list(map(str, command)), cwd=cwd, env=env, check=True)


def fingerprint(tree):
    result = {}
    for path in sorted(tree.rglob("*")):
        rel = path.relative_to(tree)
        if any(part in SKIP for part in rel.parts):
            continue
        require(not path.is_symlink(), f"Linked source input is not supported: {rel}")
        if path.is_file():
            result[rel.as_posix()] = digest(path)
    return result


def copy_tree(source, destination):
    # Check before copytree, which otherwise follows file symlinks.
    fingerprint(source)
    shutil.copytree(source, destination, ignore=lambda _folder, names: [n for n in names if n in SKIP])


def source_roots(phoenix, blackjack):
    phoenix = phoenix.resolve()
    blackjack = blackjack.resolve()
    firmware = phoenix / "firmware" if (phoenix / "firmware/platformio.ini").is_file() else phoenix
    require((firmware / "src/main.cpp").is_file(), "Phoenix source must contain firmware/src/main.cpp")
    require((blackjack / "firmware/src/main.rs").is_file(), "Blackjack source must contain firmware/src/main.rs")
    return firmware, blackjack


def validate_guards(name, source, boot_preferences=False):
    guards = json.loads((OVERLAYS / "guards.json").read_text())["components"][name]
    for relative in guards:
        path = source / relative
        require(path.is_file() and not path.is_symlink(), f"Missing or linked {name} overlay input {relative}")
    results = contextual_results(name, source, guards)
    if name == "phoenix":
        patch_phoenix_start(results["src/main.cpp"].decode())
        patch_phoenix_audio_start(results["src/audio_music.cpp"].decode())
        patch_phoenix_ui_start(results["src/ui.cpp"].decode())
        if boot_preferences:
            patch_phoenix_boot_preferences(results["src/ui.cpp"].decode())
    return guards


def contextual_results(name, source, guards):
    """Apply checked context exactly; no fuzz, shell patch tool or path escapes."""
    rows = (OVERLAYS / name / "runtime.patch").read_text().splitlines(keepends=True)
    i = 0
    results = {}
    while i < len(rows):
        require(rows[i].startswith("--- a/"), "Malformed overlay file header")
        relative = rows[i][6:].rstrip("\n")
        require(relative in guards and ".." not in Path(relative).parts, "Unexpected overlay destination")
        i += 1
        require(rows[i].rstrip("\n") == "+++ b/" + relative, "Overlay destination mismatch")
        i += 1
        original = (source / relative).read_text().splitlines(keepends=True)
        while i < len(rows) and not rows[i].startswith("--- a/"):
            hunk = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", rows[i])
            require(hunk is not None, f"Malformed hunk in {relative}")
            before, after = [], []
            i += 1
            while i < len(rows) and not rows[i].startswith(("@@ ", "--- a/")):
                row = rows[i]
                require(row[:1] in (" ", "+", "-"), "Unsupported patch line")
                if row[0] in " -":
                    before.append(row[1:])
                if row[0] in " +":
                    after.append(row[1:])
                i += 1
            require(before, "Empty patch preimage is not guarded")
            starts = [at for at in range(len(original) - len(before) + 1) if original[at:at + len(before)] == before]
            require(len(starts) == 1, f"{name} source drift or ambiguous context in {relative}; expected one exact hunk, found {len(starts)}")
            at = starts[0]
            original[at:at + len(before)] = after
        results[relative] = "".join(original).encode()
    require(set(results) == set(guards), "Overlay did not cover every declared input")
    return results


def load_script(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def qualify_rom_preload(source, boot_preferences):
    if not boot_preferences:
        return False
    return all((source / "assets" / name).is_file() and digest(source / "assets" / name) == expected
               for name, expected in ROM_PRELOAD_BANKS.items())


def patch_boot(text, boot_preferences, preload_banks=False):
    overlay = load_script(OVERLAYS / "tooling/patch_blackjack_boot.py")
    result = overlay.transform(text, boot_preferences)
    if boot_preferences:
        result = overlay.overlap_panel_startup(result)
    if preload_banks:
        result = overlay.schedule_rom_preload(result)
    return result


def patch_phoenix_boot_preferences(text):
    return load_script(OVERLAYS / "tooling/patch_phoenix_boot_preference.py").transform(text)


def configure_blackjack_features(source, boot_preferences):
    core = source / "Cargo.toml"
    core_text = core.read_text()
    core_features = tomllib.loads(core_text)["features"]
    heading = "\n[features]\n"
    require(core_text.count(heading) == 1 and "packed-banks" not in core_features,
            "Unexpected Blackjack core feature layout")
    core.write_text(core_text.replace(heading, heading + "packed-banks = []\n", 1))

    firmware = source / "firmware/Cargo.toml"
    firmware_text = firmware.read_text()
    features = tomllib.loads(firmware_text)["features"]["sticks3"]
    changed = [*features, "stardust-blackjack/packed-banks"]
    if boot_preferences:
        changed.append("stardust-blackjack/dual-boot-preferences")
    firmware_text, edits = re.subn(r"(?m)^sticks3[ \t]*=[ \t]*\[[^\n]*\][ \t]*$",
                                   lambda _: "sticks3 = " + json.dumps(changed), firmware_text)
    require(edits == 1, "Unexpected Blackjack StickS3 feature layout")
    firmware.write_text(firmware_text)


def apply_unified(name, source, boot_preferences, preload_banks=False):
    guards = validate_guards(name, source)
    for relative, result in contextual_results(name, source, guards).items():
        (source / relative).write_bytes(result)
    if name == "phoenix":
        for relative, transform in (("main.cpp", patch_phoenix_start),
                                    ("audio_music.cpp", patch_phoenix_audio_start),
                                    ("ui.cpp", patch_phoenix_ui_start)):
            path = source / "src" / relative
            path.write_text(transform(path.read_text()))
    else:
        main = source / "firmware/src/main.rs"
        main.write_text(patch_boot(main.read_text(), boot_preferences, preload_banks))
        if boot_preferences:
            usb = source / "firmware/src/usb.rs"
            panel = source / "firmware/src/panel.rs"
            overlay = load_script(OVERLAYS / "tooling/patch_blackjack_boot.py")
            usb.write_text(overlay.transform_usb(usb.read_text()))
            panel.write_text(overlay.transform_panel_schedule(panel.read_text()))
            if preload_banks:
                banks = source / "src/assets.rs"
                banks.write_text(overlay.transform_packed_banks(banks.read_text()))
        configure_blackjack_features(source, boot_preferences)
    additions = OVERLAYS / name / "add"
    for path in additions.rglob("*"):
        if path.is_file():
            if path.name.startswith("boot_preference") and not boot_preferences:
                continue
            target = source / path.relative_to(additions)
            require(not target.exists(), f"Overlay addition would replace an upstream file: {target.name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)


def patch_phoenix_start(code):
    header = '#include "dual_launcher.h"\n'
    palette = '  const auto blackjackTheme = rollBlackjackTheme();\n'
    launch = "  launchGame(blackjackTheme);\n"
    ready = "  uiFrame();\n  reportStatus();\n"
    status = "void reportStatus() {\n"
    output = r'''#if defined(COIN_SAMPLER_PACKED)
  const auto coinTiming = coin_sampler::packedTiming();
  char cacheProbe[190];
  std::snprintf(cacheProbe, sizeof(cacheProbe), ",\"coinDecodeUs\":{\"allocate\":%u,\"inflate\":%u,\"maps\":%u,\"texels\":%u,\"verify\":%u}",
      unsigned(coinTiming.allocateUs), unsigned(coinTiming.inflateUs), unsigned(coinTiming.mapsUs),
      unsigned(coinTiming.texelsUs), unsigned(coinTiming.verifyUs));
  line += cacheProbe;
#endif
  line += String(",\"bootUs\":{\"first\":") + phoenixBootUs(PhoenixBootStage::First)
      + ",\"banks\":" + phoenixBootUs(PhoenixBootStage::Banks) + ",\"game\":" + phoenixBootUs(PhoenixBootStage::Game)
      + ",\"audio\":" + phoenixBootUs(PhoenixBootStage::Audio) + ",\"effects\":" + phoenixBootUs(PhoenixBootStage::Effects)
      + ",\"ready\":" + phoenixBootUs(PhoenixBootStage::Ready) + "}";
'''
    # Keep the existing status command and release fields usable after startup.
    status_anchor = code[code.index(status):].split("\n", 3)
    require(status_anchor[1].strip().startswith("String line"), "Unexpected Phoenix status formatter")
    status_prefix = status_anchor[0] + "\n" + status_anchor[1] + "\n"
    edits = (
        (header, header + '''#include "dual_assets.h"
#include "audio_cues.h"
#include "coin_sampler.h"
#if defined(DUAL_BOOT_PREFERENCES)
#include "boot_preference.h"
#endif
'''),
        (palette, palette + '''#if defined(DUAL_BOOT_PREFERENCES)
  if (boot_preference::selection() == boot_preference::Mode::Phoenix)
    dual_assets::startAudioPreparation();
#endif
'''),
        ("  if (usbOutput.length() + line.length() + 1 > 4096) { ++usbQueueDrops; return; }\n",
         "  if (usbOutput.length() + line.length() + 1 > 8192) { ++usbQueueDrops; return; }\n"),
        (launch, launch + "  showPhoenixLoading();\n  dual_assets::preparePrimary();\n  reportPhoenixBootStage(PhoenixBootStage::Banks);\n"),
        ("  const bool fresh125=uiInitFresh(outcomeRandom125);\n",
         "  const bool fresh125=uiInitFresh(outcomeRandom125);\n  reportPhoenixBootStage(PhoenixBootStage::Game);\n"),
        ("  audioInit(false);\n  uiLoading(2);\n",
         "  audioInit(false);\n  reportPhoenixBootStage(PhoenixBootStage::Audio);\n"
         "  finishPhoenixCoinPreparation();\n  uiLoading(2);\n"),
        ("  uiPrepareEffects();\n  uiLoading(3);\n",
         "  uiPrepareEffects();\n  reportPhoenixBootStage(PhoenixBootStage::Effects);\n"
         "  dual_assets::finishPreparation();\n  audioRegisterReferenceCues();\n  uiLoading(3);\n"),
        (ready, "  uiFrame();\n  reportPhoenixBootStage(PhoenixBootStage::Ready);\n  reportStatus();\n"),
        (status_prefix, status_prefix + output),
    )
    for anchor, replacement in edits:
        require(code.count(anchor) == 1, f"Unexpected Phoenix startup hook: {anchor.strip()}")
        code = code.replace(anchor, replacement)
    return code


def patch_phoenix_audio_start(code):
    edits = [
        ("#include <esp_partition.h>\n", '#include <esp_partition.h>\n#include "dual_assets.h"\n#include "dual_launcher.h"\n'),
        ("bool twinSourceAvailable39(){\n", "bool twinSourceAvailable39(){\n if(!dual_assets::allPrepared())return false;\n"),
    ]
    for name in ("Award", "Completion"):
        source = name.lower()
        allocate = f"heap_caps_malloc({source}_cache::storageBytes,MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT)"
        edits.extend((
            (f"bool prepare{name}Cache(){{", f"bool prepare{name}Cache(int16_t* reservation){{"),
            (f"auto* block=static_cast<int16_t*>({allocate});",
             f"auto* block=reservation?reservation:static_cast<int16_t*>({allocate});"),
        ))
    edits.append((" prepareCompletionCache();\n prepareAwardCache();\n", """
 // Secure both existing audio caches before coin work can allocate PSRAM.
 const unsigned caps=MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT;
 auto* completion=collectedSourceReady&&!completionBlock?
     static_cast<int16_t*>(heap_caps_malloc(completion_cache::storageBytes,caps)):nullptr;
 auto* award=awardSourceReady&&!awardBlock?
     static_cast<int16_t*>(heap_caps_malloc(award_cache::storageBytes,caps)):nullptr;
 if(completion&&award)startPhoenixCoinPreparation();
 prepareCompletionCache(completion);
 prepareAwardCache(award);
"""))
    for anchor, replacement in edits:
        require(code.count(anchor) == 1, f"Unexpected Phoenix audio startup hook: {anchor.strip()}")
        code = code.replace(anchor, replacement)
    return code


def patch_phoenix_ui_start(code):
    anchor = ("bool uiPrepareEffects(){preparePickupSamples();const bool ready=prepareEffectFrames();"
              "const bool titleReady=major_material153::init();if(!coin_sampler::info().ready){"
              "const uint32_t begin=micros();coin_sampler::prepare();coinMapsBuildUs=micros()-begin;}"
              "return ready&&titleReady;}")
    replacement = ("void uiPrepareCoinSampling(){if(!coin_sampler::info().ready){"
                   "const uint32_t begin=micros();coin_sampler::prepare();coinMapsBuildUs=micros()-begin;}}\n"
                   "bool uiPrepareEffects(){preparePickupSamples();const bool ready=prepareEffectFrames();"
                   "const bool titleReady=major_material153::init();uiPrepareCoinSampling();return ready&&titleReady;}")
    require(code.count(anchor) == 1, "Unexpected Phoenix coin preparation hook")
    code = code.replace(anchor, replacement)
    anchor = "#ifndef UI_HOST_TEST\n  audioRegisterReferenceCues();\n#endif\n"
    require(code.count(anchor) == 1 and code.count("audioRegisterReferenceCues();") == 1,
            "Unexpected Phoenix reference cue registration")
    code = code.replace(anchor, "")
    loading = "void uiLoading(uint8_t prepared){\n if(!initialized)return;\n rasterScene(millis());\n"
    fill = " fill(87,72,66*std::min<unsigned>(prepared,3)/3,4,0xff6e);\n"
    require(code.count(loading) == 1 and code.count(fill) == 1, "Unexpected Phoenix loading frame layout")
    return code.replace(loading, """void uiLoading(uint8_t prepared){
 if(!initialized)return;
 if(prepared>1){
  // Stage one already drew the backdrop and track. Update only the fill.
  M5.Display.fillRect(87,72,66*std::min<unsigned>(prepared,3)/3,4,0xff6e);
  return;
 }
 rasterScene(millis());
""")


def boot_preference_map_prefix():
    package = load_script(ROOT / "tools/package-sticks3.py")
    entries = b"".join(struct.pack("<HBBII16sI", 0x50aa, kind, subtype, address, size, name.encode(), 0)
                       for name, kind, subtype, address, size in package.PARTITIONS)
    prefix = entries + b"\xeb\xeb" + b"\xff" * 14 + hashlib.md5(entries).digest()
    require(sha(prefix.ljust(3072, b"\xff")) == TABLE_SHA, "Boot preference partition signature changed")
    return prefix


def enable_boot_preferences(phoenix, blackjack):
    prefix = boot_preference_map_prefix()
    (blackjack / "firmware/src/boot_preference_map.bin").write_bytes(prefix)
    (phoenix / "src/boot_preference_map.inc").write_text(
        "constexpr uint8_t dualMapPrefix[] = {" + ",".join(f"0x{value:02x}" for value in prefix) + "};\n")
    ui = phoenix / "src/ui.cpp"
    ui.write_text(patch_phoenix_boot_preferences(ui.read_text()))
    ini = phoenix / "platformio.ini"
    config = ini.read_text()
    hook = "build_flags =\n"
    require(config.count(hook) == 1, "Unexpected Phoenix Link build-flags layout")
    ini.write_text(config.replace(hook, hook + "    -DDUAL_BOOT_PREFERENCES=1\n", 1))


def versions(phoenix, blackjack):
    header = (phoenix / "src/build_version.h").read_text()
    match = re.search(r'#define PHOENIX_BUILD_VERSION "([0-9]+\.[0-9]+\.[0-9]+)"', header)
    require(match is not None, "Phoenix version is not source-bound")
    return {"phoenix": match[1], "blackjack": tomllib.loads((blackjack / "Cargo.toml").read_text())["package"]["version"]}


def git_commit(path):
    result = subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"], capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else None


def configure_phoenix(path, *, dual):
    ini = path / "platformio.ini"
    text = ini.read_text()
    require("platform = espressif32@6.12.0" in text, "Unreviewed PlatformIO platform")
    if dual:
        # This flag works around a classic ESP32 revision 1 erratum. The
        # pinned ESP32-S3 SDK implements its own cache/interrupt mitigation.
        boards = re.findall(r"(?m)^board[ \t]*=[ \t]*(\S+)[ \t]*$", text)
        workaround = "    -mfix-esp32-psram-cache-issue\n"
        if boards == ["esp32-s3-devkitc-1"] and text.count(workaround) == 1:
            ini.write_text(text.replace(workaround, "", 1))
        shutil.copy2(OVERLAYS / "common/partitions.csv", path / "partitions-offline.csv")
    else:
        post = "    post:scripts/merge_firmware.py\n"
        require(text.count(post) == 1, "Upstream merge hook drift")
        # Build the stock reference ELF without standalone image merging.
        ini.write_text(text.replace(post, "", 1))


def pack_blackjack_banks(blackjack):
    try:
        import zopfli
        from zopfli import zlib as zopfli_zlib
    except ImportError as error:
        raise ValueError("Blackjack bank packing requires zopfli==0.4.3") from error
    require(zopfli.__version__ == "0.4.3",
            f"Blackjack bank packing requires zopfli==0.4.3; found {zopfli.__version__}")
    options = {"numiterations": 15, "blocksplitting": True, "blocksplittingmax": 15}
    entries, proof = [], {}
    for name in ("sprites", "fonts", "audio"):
        original = (blackjack / "assets" / (name + ".bin")).read_bytes()
        candidates = {
            "zlib": zlib.compress(original, 9),
            "zopfli": zopfli_zlib.compress(original, **options),
        }
        # Stable insertion order retains zlib on ties and never grows a bank.
        encoder = min(candidates, key=lambda candidate: len(candidates[candidate]))
        packed = candidates[encoder]
        require(zlib.decompress(packed) == original, "Lossless Blackjack bank packing failed")
        (blackjack / "assets" / (name + ".zlib")).write_bytes(packed)
        entries.append(f'(include_bytes!("../assets/{name}.zlib"), {len(original)})')
        proof[name] = {"original_bytes": len(original), "original_sha256": sha(original), "packed_bytes": len(packed), "packed_sha256": sha(packed)}
        proof[name]["compression"] = {
            "format": "zlib",
            "selected": encoder,
            "selection": "smallest byte length; zlib on ties",
            "candidates": {
                "zlib": {"version": zlib.ZLIB_VERSION, "runtime_version": zlib.ZLIB_RUNTIME_VERSION,
                         "level": 9, "packed_bytes": len(candidates["zlib"]), "packed_sha256": sha(candidates["zlib"])},
                "zopfli": {"version": zopfli.__version__, **options,
                           "packed_bytes": len(candidates["zopfli"]), "packed_sha256": sha(candidates["zopfli"])},
            },
        }
    (blackjack / "assets/packed-banks.inc.rs").write_text("// Generated from this exact checkout's verified raw banks.\nconst STREAMS: [(&[u8], usize); 3] = [\n    " + ",\n    ".join(entries) + ",\n];\n")
    return proof


def launcher_shell(phoenix, ffmpeg):
    selector = ROOT / "media/selector.png"
    require(digest(selector) == SELECTOR_SHA, "Launcher artwork source drift")
    rgb = subprocess.check_output([ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(selector), "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"])
    require(len(rgb) == 240 * 135 * 3, "Launcher PNG must be exactly 240 by 135")
    pixels = [((rgb[i] >> 3) << 11) | ((rgb[i + 1] >> 2) << 5) | (rgb[i + 2] >> 3) for i in range(0, len(rgb), 3)]
    for y in range(5, 98):
        pixels[y * 240 + 5:y * 240 + 115] = [0x080D] * 110
    raw = struct.pack("<32400H", *pixels)
    packed = zlib.compress(raw, 9)
    lines = ["    " + ",".join(f"0x{b:02x}" for b in packed[i:i + 24]) + "," for i in range(0, len(packed), 24)]
    (phoenix / "src/dual_launcher_frames.inc").write_text("alignas(4) const uint8_t frame[] = {\n" + "\n".join(lines) + "\n};\n")
    return {"selector_png_sha256": SELECTOR_SHA, "rgb565_shell_sha256": sha(raw), "shell_zlib_bytes": len(packed)}


def flac_header(destination, cache, local=None):
    cache.mkdir(parents=True, exist_ok=True)
    path = Path(local) if local else cache / "dr_flac.h"
    if not path.exists():
        request = urllib.request.Request(FLAC_URL, headers={"User-Agent": "casino-duo-source-build"})
        path.write_bytes(urllib.request.urlopen(request, timeout=90).read())
    require(digest(path) == FLAC_SHA, "dr_flac.h digest mismatch; refusing unreviewed decoder")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, destination)


def tool_paths():
    core = Path(os.environ.get("PLATFORMIO_CORE_DIR", Path.home() / ".platformio"))
    return {"gcc": core / "packages/toolchain-xtensa-esp32s3/bin/xtensa-esp32s3-elf-gcc", "nm": core / "packages/toolchain-xtensa-esp32s3/bin/xtensa-esp32s3-elf-nm", "partition_tool": core / "packages/framework-arduinoespressif32/tools/gen_esp32part.py"}


def source_asset_identity(phoenix):
    """Use the checked-out source's own immutable asset declarations, not an
    older release's global MP3/atlas hashes. Fixed dual-slot limits still apply.
    """
    music_header = (phoenix / "src/music_asset.h").read_text()
    music_size = re.search(r"\bbytes\s*=\s*([0-9]+)u?\s*;", music_header)
    music_hash = re.search(r"\bsha256\s*\[\s*\]\s*=\s*\{([^}]+)\}", music_header)
    require(music_size is not None and music_hash is not None, "Unsupported source music identity declarations")
    expected_hash = bytes(int(v, 16) for v in re.findall(r"0x([0-9a-fA-F]{2})\b", music_hash[1]))
    require(len(expected_hash) == 32, "Source MP3 identity must contain a full SHA-256")
    music = (phoenix / "data/feature_music.mp3").read_bytes()
    require(len(music) == int(music_size[1]) and 0 < len(music) <= 0x126000, "Source MP3 length mismatch or dual-slot overflow")
    require(sha(music) == expected_hash.hex(), "MP3 does not match this source's music_asset.h")
    atlas_header = (phoenix / "src/phoenix_asset.h").read_text()

    def declared(name):
        match = re.search(r"\b" + name + r"\s*=\s*([0-9]+)u?\s*;", atlas_header)
        require(match is not None, f"Unsupported source atlas declaration {name}")
        return int(match[1])

    def fnv(blob):
        value = 2166136261
        for byte in blob:
            value = ((value ^ byte) * 16777619) & 0xFFFFFFFF
        return value

    atlas = (phoenix / "data/phoenix_atlas.zlib").read_bytes()
    require(len(atlas) == declared("compressedBytes") and 0 < len(atlas) <= 0x31000, "Source atlas length mismatch or dual-slot overflow")
    require(fnv(atlas) == declared("compressedFNV"), "Atlas does not match this source's compressed FNV")
    expected_bytes = declared("decodedBytes")
    require(0 < expected_bytes <= 8 * 1024 * 1024, "Source atlas exceeds the board's PSRAM address space")
    decoder = zlib.decompressobj()
    raw = decoder.decompress(atlas, expected_bytes + 1)
    require(decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail, "Invalid, trailing or oversized atlas zlib stream")
    require(len(raw) == expected_bytes and fnv(raw) == declared("decodedFNV"), "Decoded atlas does not match this source's identity")
    require(expected_bytes == declared("recordBytes") * declared("count"), "Source atlas record count mismatch")
    return {"music": {"bytes": len(music), "sha256": sha(music), "source_header": "src/music_asset.h"}, "atlas": {"bytes": len(atlas), "sha256": sha(atlas), "decoded_bytes": len(raw), "decoded_sha256": sha(raw), "source_header": "src/phoenix_asset.h"}}


def assert_boot_and_table(path):
    require(digest(path / "bootloader.bin") == BOOT_SHA, "Pinned standard 8 MiB bootloader hash mismatch")
    require(digest(path / "partitions.bin") == TABLE_SHA, "Exact dual partition-table hash mismatch")


def load_rtc_checker():
    spec = importlib.util.spec_from_file_location("casino_rtc_checker", OVERLAYS / "tooling/verify_theme_handoff.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def copy_outputs(phoenix, blackjack, out, proof):
    pio = phoenix / ".pio/build/m5stack-sticks3"
    require((pio / "firmware.bin").stat().st_size <= 0x400000, "Phoenix exceeds the 4 MiB factory slot")
    require((blackjack / "firmware/build/stardust-sticks3.bin").stat().st_size <= 0x206000, "Blackjack exceeds its dual app slot")
    assert_boot_and_table(pio)
    checker = load_rtc_checker()
    checker.verify(pio, blackjack / "firmware/build")
    require(digest(blackjack / "firmware/build/partitions.bin") == TABLE_SHA, "Blackjack and launcher maps differ")
    inputs = {
        "phoenix/.pio/build/m5stack-sticks3/bootloader.bin": pio / "bootloader.bin",
        "phoenix/.pio/build/m5stack-sticks3/partitions.bin": pio / "partitions.bin",
        "phoenix/.pio/build/m5stack-sticks3/firmware.bin": pio / "firmware.bin",
        "blackjack/firmware/build/stardust-sticks3.bin": blackjack / "firmware/build/stardust-sticks3.bin",
        "phoenix/data/feature_music.mp3": phoenix / "data/feature_music.mp3",
        "phoenix/data/phoenix_atlas.zlib": phoenix / "data/phoenix_atlas.zlib",
    }
    require(source_asset_identity(phoenix) == proof["phoenix_source_assets"], "Source-bound read-only assets changed during compilation")
    if proof["boot_preferences"]:
        for image in (pio / "firmware.bin", blackjack / "firmware/build/stardust-sticks3.bin"):
            require(b"DUAL PREFS DBP1" in image.read_bytes(), f"Missing compiled boot-preference bridge in {image.name}")
    out.mkdir(parents=True, exist_ok=False)
    proof["artifacts"] = {}
    for relative, source in inputs.items():
        destination = out / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        proof["artifacts"][relative] = {"bytes": source.stat().st_size, "sha256": digest(source)}
    for key, path in (("phoenix", pio / "firmware.elf"), ("blackjack", blackjack / "firmware/build/stardust-sticks3.elf")):
        proof.setdefault("compiled_elf_sha256", {})[key] = digest(path)
    proof["verification"] = {"rtc_handoff_reserved": "0x50001ff0..0x50001fff", "bootloader_sha256": BOOT_SHA, "partition_table_sha256": TABLE_SHA, "lossless_bank_roundtrip": True, "source_checkouts_modified": False, "device_access": False}
    (out / "component-build.json").write_text(json.dumps(proof, indent=2, sort_keys=True) + "\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phoenix-source", type=Path, required=True)
    parser.add_argument("--blackjack-source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--pio", default="pio")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--flac-header", type=Path, help="Optional already-downloaded exact pinned decoder")
    parser.add_argument("--plan", action="store_true", help="Read-only source/overlay drift preflight, without tools or output creation")
    parser.add_argument("--prepare-only", action="store_true", help="Generate source overlays and compact banks, without target compilation")
    args = parser.parse_args(argv)
    require(args.jobs > 0, "jobs must be positive")
    phoenix_source, blackjack_source = source_roots(args.phoenix_source, args.blackjack_source)
    boot_preferences = "dual-boot-preferences" in tomllib.loads((blackjack_source / "Cargo.toml").read_text())["features"]
    preload_banks = qualify_rom_preload(blackjack_source, boot_preferences)
    validate_guards("phoenix", phoenix_source, boot_preferences)
    blackjack_guards = validate_guards("blackjack", blackjack_source)
    patch_boot((blackjack_source / "firmware/src/main.rs").read_text(), boot_preferences, preload_banks)
    if boot_preferences:
        overlay = load_script(OVERLAYS / "tooling/patch_blackjack_boot.py")
        overlay.transform_usb((blackjack_source / "firmware/src/usb.rs").read_text())
        overlay.transform_panel_schedule((blackjack_source / "firmware/src/panel.rs").read_text())
        if preload_banks:
            banks = contextual_results("blackjack", blackjack_source, blackjack_guards)["src/assets.rs"]
            overlay.transform_packed_banks(banks.decode())
    proof = {"schema_version": 1, "source_versions": versions(phoenix_source, blackjack_source), "source_commits": {"phoenix": git_commit(args.phoenix_source), "blackjack": git_commit(args.blackjack_source)}, "overlay_inputs": fingerprint(OVERLAYS), "builder_sha256": digest(__file__), "decoder_dependency": {"commit": FLAC_COMMIT, "url": FLAC_URL, "sha256": FLAC_SHA}}
    proof["boot_preferences"] = boot_preferences
    proof["blackjack_scheduled_rom_preload"] = preload_banks
    proof["phoenix_source_assets"] = source_asset_identity(phoenix_source)
    if args.plan:
        print(json.dumps(proof, indent=2, sort_keys=True))
        return 0
    work = args.work_dir.resolve()
    out = args.output.resolve()
    require(not work.exists(), "work-dir must be new; never reusing a stale or partially built source tree")
    require(not out.exists(), "output must be new; never replacing approved/reviewed build artifacts")
    require(not any(work == s or work in s.parents or s in work.parents for s in (phoenix_source, blackjack_source)), "work-dir must be separate from both source checkouts")
    work.mkdir(parents=True)
    phoenix = work / "phoenix"
    blackjack = work / "blackjack"
    copy_tree(phoenix_source, phoenix)
    # Preserve only original firmware sources for ELF-to-array extraction. The
    # generated dual code is never used as its own packing input.
    original = work / "phoenix-original"
    copy_tree(phoenix_source / "src", original)
    blackjack.mkdir()
    for filename in ("Cargo.toml", "Cargo.lock"):
        shutil.copy2(blackjack_source / filename, blackjack / filename)
    for directory in ("src", "assets", "firmware", "resume-journal", "examples"):
        copy_tree(blackjack_source / directory, blackjack / directory)
    env = os.environ.copy()
    env.setdefault("SOURCE_DATE_EPOCH", "0")
    proof["source_date_epoch"] = env["SOURCE_DATE_EPOCH"]
    run([args.ffmpeg, "-hide_banner", "-loglevel", "error", "-xerror", "-i", phoenix / "data/feature_music.mp3", "-f", "null", "-"])
    configure_phoenix(phoenix, dual=False)
    stock_elf = phoenix / ".pio/build/m5stack-sticks3/firmware.elf"
    if not args.prepare_only:
        run([args.pio, "run", "-d", phoenix, "-e", "m5stack-sticks3", "-j", args.jobs], env=env)
        require(stock_elf.is_file(), "Stock source compilation did not produce its reference ELF")
        proof["stock_phoenix_elf_sha256"] = digest(stock_elf)
    apply_unified("phoenix", phoenix, boot_preferences)
    coin_cache = load_script(OVERLAYS / "tooling/install_phoenix_coin_cache.py")
    proof["phoenix_coin_sampler"] = coin_cache.install(phoenix)
    configure_phoenix(phoenix, dual=True)
    apply_unified("blackjack", blackjack, boot_preferences, preload_banks)
    shutil.copy2(OVERLAYS / "common/partitions.csv", blackjack / "firmware/partitions.csv")
    if boot_preferences:
        enable_boot_preferences(phoenix, blackjack)
    proof["blackjack_asset_banks"] = pack_blackjack_banks(blackjack)
    proof["launcher_shell"] = launcher_shell(phoenix, args.ffmpeg)
    run([sys.executable, OVERLAYS / "tooling/generate_blackjack_tile_art.py", blackjack / "assets/sprites.bin", phoenix / "src/blackjack_tile_art.inc"])
    flac_header(phoenix / "src/third_party/dr_flac.h", work / "downloads", args.flac_header)
    if args.prepare_only:
        proof["prepared_only"] = True
        proof["pending"] = ["Compile pristine Phoenix to obtain ABI-correct immutable-array bytes", "Pack Phoenix arrays from that matching ELF", "Compile final dual Phoenix", "Compile compact dual Blackjack", "Verify RTC ranges, exact boot/table hashes and capacities"]
        (work / "prepared-components.json").write_text(json.dumps(proof, indent=2, sort_keys=True) + "\n")
        print("Prepared overlays only; no firmware artifacts or release proof were produced.")
        return 0
    tools = tool_paths()
    for name, path in tools.items():
        require(path.is_file(), f"PlatformIO did not provision required {name}: {path.name}")
    # Required once: the table includes ABI-padded C++ structs, so source regex
    # parsing or a host compiler cannot safely stand in for the target bytes.
    run([sys.executable, OVERLAYS / "tooling/pack_phoenix.py", original, phoenix / "src", stock_elf, tools["nm"]])
    run([args.pio, "run", "-d", phoenix, "-e", "m5stack-sticks3", "-j", args.jobs], env=env)
    assert_boot_and_table(phoenix / ".pio/build/m5stack-sticks3")
    env.setdefault("STARDUST_TOOLCHAIN", "esp")
    env["STARDUST_XTENSA_GCC"] = str(tools["gcc"])
    env["STARDUST_PARTITION_TOOL"] = str(tools["partition_tool"])
    env["STARDUST_ESPTOOL_PYTHON"] = sys.executable
    env["STARDUST_BUILD_DIR"] = str(work / "blackjack-cache")
    env.pop("RUSTFLAGS", None)
    env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(["-C", "link-arg=-nostartfiles", "-C", "link-arg=-Tlinkall.x", "--remap-path-prefix", str(work) + "=casino-build"])
    run([sys.executable, blackjack / "firmware/tools/build.py", "--board", "sticks3", "--download"], cwd=blackjack, env=env)
    copy_outputs(phoenix, blackjack, out, proof)
    print("Compiled and verified both source-bound components. No device was accessed.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f"Component build refused: {error}", file=sys.stderr)
        raise SystemExit(1)
