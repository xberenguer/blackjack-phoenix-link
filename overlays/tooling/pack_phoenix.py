#!/usr/bin/env python3
"""Pack known immutable arrays from the matching Xtensa release ELF."""
import re
import struct
import subprocess
import sys
import zlib
from pathlib import Path
from zopfli import zlib as zopfli_zlib

original, target, elf, nm = map(Path, sys.argv[1:])
image = elf.read_bytes()
section_offset = struct.unpack_from("<I", image, 32)[0]
section_size, section_count, names_index = struct.unpack_from("<HHH", image, 46)
sections = [
    struct.unpack_from("<10I", image, section_offset + index * section_size)
    for index in range(section_count)
]
names_section = sections[names_index]
names = image[names_section[4]:names_section[4] + names_section[5]]
rodata, = [section for section in sections if names[section[0]:].split(b"\0", 1)[0] == b".flash.rodata"]
symbols = {}
for row in subprocess.check_output([nm, "-S", "-C", elf], text=True).splitlines():
    match = re.fullmatch(r"([0-9a-f]{8}) ([0-9a-f]{8}) [A-Za-z] (.*)", row)
    if match:
        address, size = (int(value, 16) for value in match.groups()[:2])
        if rodata[3] <= address and address + size <= rodata[3] + rodata[5]:
            offset = rodata[4] + address - rodata[3]
            symbols[match[3]] = image[offset:offset + size]

global_namespace = "(anonymous namespace)::"
assets = []
OPTIONAL_LEGACY_PCM = frozenset({
    "k_hold_start", "k_feature_end", "k_big_win", "k_free_end", "k_coin_rain",
})


def pack(file, name, scoping, kind, scalar_bytes):
    source = sources.setdefault(file, (original / file).read_text())
    symbol_name = scoping + name
    initializer = rf"(?ms)^(?:alignas\(\d+\) )?(?P<link>inline |static )?(?:const |constexpr ){re.escape(kind)} {re.escape(name)}\[[^\]\n]*\]\s*=\s*\{{.*?^\}};"
    if file == "audio_cues.cpp" and name in OPTIONAL_LEGACY_PCM:
        # Newer Phoenix versions remove these five never-routed legacy banks.
        # A source/ELF disagreement still means the release pair is invalid.
        has_initializer = re.search(initializer, source) is not None
        assert (symbol_name in symbols) == has_initializer, (file, name, "source/ELF mismatch")
        if not has_initializer:
            return
    contents = symbols[symbol_name]
    count, remainder = divmod(len(contents), scalar_bytes)
    assert count and not remainder, symbol_name
    flac = kind == "int16_t"
    if flac:
        packed = subprocess.check_output(
            ["ffmpeg", "-loglevel", "error", "-f", "s16le", "-ar", "22050", "-ac", "1",
             "-i", "pipe:0", "-c:a", "flac", "-compression_level", "8", "-metadata_header_padding",
             "0", "-bitexact", "-f", "flac", "pipe:1"], input=contents
        )
        restored = subprocess.check_output(
            ["ffmpeg", "-loglevel", "error", "-f", "flac", "-i", "pipe:0", "-f", "s16le", "pipe:1"],
            input=packed
        )
    else:
        # Both streams use the same firmware decoder. Keep the shorter
        # checked encoding to leave room for the exact coin sampling cache.
        packed = min((zlib.compress(contents, 9),
                      zopfli_zlib.compress(contents, numiterations=5)), key=len)
        restored = zlib.decompress(packed)
    assert restored == contents and len(packed) < len(contents), symbol_name
    index = len(assets)
    assets.append((symbol_name, packed, len(contents), flac))
    declaration = (
        f"const {kind} (&{name})[{count}] = dual_assets::array<{kind}, {count}>({index});"
    )
    patched, matches = re.subn(initializer, lambda match: (match["link"] or "") + declaration, source)
    assert matches == 1, (file, name, matches)
    sources[file] = patched


sources = {}
pack("static_grand_table.h", "entries", "static_grand_table::", "static_grand::Entry", 48)
pack("bell_art.h", "data", "bell_art::", "uint8_t", 1)
for name, width in [("bookPackedFrames", 1), ("abacusPackedFrames", 1), ("sagePacked", 1),
                    ("backdropRgb", 2), ("footerRgb", 2), ("holdBackgroundRgb", 2)]:
    pack("generated_assets.cpp", name, "pa::", f"uint{width * 8}_t", width)
for name, width in [("heroRgb", 2), ("heroAlpha", 1)]:
    pack("winged_phoenix.cpp", name, global_namespace, f"uint{width * 8}_t", width)
for file, name, width in [("cabinet_scene145", "rgb", 2), ("cabinet_selection146", "denominationRgb", 2)]:
    pack(f"{file}.h", name, global_namespace + file + "::", f"uint{width * 8}_t", width)
for name, width in [("hollowRgb", 2), ("hollowAlpha", 1)]:
    pack("source_major153.h", name, "source_major153::", f"uint{width * 8}_t", width)
for size in [14, 16, 18, 20, 24, 26]:
    for prefix, width in [("rgb", 2), ("alpha", 1), ("face", 1)]:
        if size >= 18 or prefix == "rgb":
            pack("award_cash153.h", f"{prefix}{size}", global_namespace + "award_cash153::",
                 f"uint{width * 8}_t", width)
for name in ["k_phoenix_land", "k_phoenix_follow", "k_small_win", "k_free_start",
             "k_hold_start", "k_count_up", "k_feature_end", "k_big_win", "k_free_end", "k_coin_rain"]:
    pack("audio_cues.cpp", name, global_namespace, "int16_t", 2)
for file, name in [("audio_third_generated.inc", "k_phoenix_third"),
                   ("audio_free_start_generated.inc", "k_free_start_measured"),
                   ("audio_cash_in_generated.inc", "k_cash_in")]:
    pack(file, name, global_namespace, "int16_t", 2)
pack("twin_music42_generated.inc", "samples", "twin_music42::", "int16_t", 2)

for file, source in sources.items():
    if not file.endswith(".inc"):
        # Some headers are included inside namespaces. The translation units
        # include the decoder declaration globally before any such headers.
        if file.endswith(".cpp"):
            source = '#include "dual_assets.h"\n' + source
    (target / file).write_text(source)

data_source = (original / "twin_music42.cpp").read_text()
(target / "twin_music42.cpp").write_text('#include "dual_assets.h"\n' + data_source)
header = (original / "twin_music42.h").read_text()
(target / "twin_music42.h").write_text(header.replace("samples[frames];", "(&samples)[frames];"))

with (target / "dual_asset_data.inc").open("w") as output:
    for index, (_, packed, _, _) in enumerate(assets):
        output.write(f"alignas(4) const uint8_t asset_{index}[] = {{\n")
        for at in range(0, len(packed), 24):
            output.write("  " + ",".join(f"0x{byte:02x}" for byte in packed[at:at+24]) + ",\n")
        output.write("};\n")
    output.write("const PackedAsset packed_assets[] = {\n")
    for index, (_, _, length, flac) in enumerate(assets):
        group = "Audio" if flac else "Graphics"
        output.write(f"  {{asset_{index}, sizeof(asset_{index}), {length}, Group::{group}}},\n")
    output.write("};\n")
print("Packed Phoenix arrays:", len(assets), "savings:", sum(length - len(data) for _, data, length, _ in assets))
