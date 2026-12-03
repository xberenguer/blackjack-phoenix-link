#!/usr/bin/env python3
"""Pack the actual Blackjack cards into the StickS3 selector."""

import argparse
from colorsys import hls_to_rgb, rgb_to_hls
from itertools import groupby
from pathlib import Path
import re
import struct
import zlib

CARD_W, CARD_H = 44, 64
BACK_X, BACK_Y = 52, 17
ACE_X, ACE_Y = 25, 22
FRAME_W, FRAME_H = 240, 135
BLUE_FELT = 0x080d

# These are the normal-size records used by Renderer::card in render.rs.
ACE_OF_HEARTS = 38
CARD_BACK = 104


def pack565(r, g, b):
    return ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)


def unpack565(color):
    return tuple(((color >> shift) & mask) * 255 // mask for shift, mask in [(11, 31), (5, 63), (0, 31)])


def card_pixels(bank, index):
    assert bank[:4] == b"SART", "unexpected Blackjack sprite bank"
    offset = struct.unpack_from("<I", bank, 8 + index * 4)[0]
    width, height = struct.unpack_from("<HH", bank, offset)
    assert (width, height) == (55, 80), "expected the normal-size Stick card"
    size = width * height
    colors = struct.unpack_from(f"<{size}H", bank, offset + 4)
    alphas = bank[offset + 4 + size * 2:offset + 4 + size * 3]
    assert len(alphas) == size

    # Nearest-neighbour at the exact 4/5 aspect, sampling both outside columns.
    # Left and right use mirrored source coordinates, avoiding any lost edge.
    columns = [(x * (width - 1) + (CARD_W - 1) // 2) // (CARD_W - 1) for x in range(CARD_W)]
    rows = [(y * (height - 1) + (CARD_H - 1) // 2) // (CARD_H - 1) for y in range(CARD_H)]
    return [
        (colors[i] if alphas[i] else 0, alphas[i])
        for y in rows
        for x in columns
        for i in [y * width + x]
    ]


def pack_back(back, ace):
    palette = [(0, 0)]
    indices_by_pixel = {(0, 0): 0}
    pixels = []
    for index, (color, alpha) in enumerate(back):
        y, x = divmod(index, CARD_W)
        ace_x, ace_y = x + BACK_X - ACE_X, y + BACK_Y - ACE_Y
        covered = 0 <= ace_x < CARD_W and 0 <= ace_y < CARD_H and ace[ace_y * CARD_W + ace_x][1] == 255
        sample = (color, alpha) if alpha and not covered else (0, 0)
        if sample not in indices_by_pixel:
            indices_by_pixel[sample] = len(palette)
            palette.append(sample)
        pixels.append(indices_by_pixel[sample])
    assert len(palette) <= 256, "card artwork requires more than byte-sized palette indices"

    result = bytearray()
    for index, group in groupby(pixels):
        count = sum(1 for _ in group)
        if index:
            result.extend(bytes((index,)) * count)
        else:
            while count:
                packet = min(count, 255)
                result.extend((0, packet))
                count -= packet
    return palette, result


def pack_front(pixels):
    # RGB565 little-endian and alpha triples, capped at 128. The high bit
    # marks a repeated triple; the remaining bits hold the count minus one.
    result, literals = bytearray(), bytearray()

    def flush_literals():
        if literals:
            result.append(len(literals) // 3 - 1)
            result.extend(literals)
            literals.clear()

    for (color, alpha), group in groupby(pixels):
        triplet = struct.pack("<HB", color, alpha)
        count = sum(1 for _ in group)
        while count > 1:
            flush_literals()
            packet = min(count, 128)
            result.append(0x80 | (packet - 1))
            result.extend(triplet)
            count -= packet
        if count:
            literals.extend(triplet)
            if len(literals) == 128 * 3:
                flush_literals()
    flush_literals()
    return result


def title_colors(felt):
    hue, _, saturation = rgb_to_hls(*(channel / 255 for channel in unpack565(felt)))

    def title_color(lightness, chroma):
        bands = hls_to_rgb(hue, lightness, chroma if saturation else 0)
        return pack565(*(round(channel * 255) for channel in bands))

    return title_color(0.18, 0.45), title_color(0.93, 0.88), title_color(0.50, 0.35)


def initializer(kind, name, values, columns):
    rows = [
        "    " + ", ".join(values[i:i + columns]) + ","
        for i in range(0, len(values), columns)
    ]
    return f"constexpr {kind} {name}[] = {{\n" + "\n".join(rows) + "\n};\n"


def clean_launcher_frame(source, output):
    compressed = bytes(int(value, 16) for value in re.findall(r"0x([0-9a-fA-F]{2})", source.read_text()))
    pixels = list(struct.unpack(f"<{FRAME_W * FRAME_H}H", zlib.decompress(compressed)))
    for y in range(5, 98):
        start = y * FRAME_W + 5
        pixels[start:start + 110] = [BLUE_FELT] * 110
    compressed = zlib.compress(struct.pack(f"<{len(pixels)}H", *pixels), level=9)
    lines = [
        "    " + ",".join(f"0x{value:02x}" for value in compressed[start:start + 24]) + ","
        for start in range(0, len(compressed), 24)
    ]
    output.write_text("alignas(4) const uint8_t frame[] = {\n" + "\n".join(lines) + "\n};\n")
    print(f"{len(compressed)} bytes for the launcher shell")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sprites", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--launcher-frame", type=Path, nargs=2, metavar=("SOURCE", "OUTPUT"),
                        help="remove the old baked artwork from the launcher shell")
    args = parser.parse_args()
    if args.launcher_frame and args.launcher_frame[0].resolve() == args.launcher_frame[1].resolve():
        parser.error("the original launcher frame and output must be different files")

    bank = args.sprites.read_bytes()
    ace = card_pixels(bank, ACE_OF_HEARTS)
    back = card_pixels(bank, CARD_BACK)
    palette, indices = pack_back(back, ace)
    front = pack_front(ace)
    felts = [pack565(*v) for v in [(0, 0, 0), (11, 0, 107), (0, 107, 11), (107, 11, 0), (66, 20, 112)]]
    sections = [
        "// Generated by generate_blackjack_tile_art.py from the actual normal-size SART card records.\n",
        f"constexpr int cardWidth = {CARD_W}, cardHeight = {CARD_H};",
        f"constexpr int backX = {BACK_X}, backY = {BACK_Y}, aceX = {ACE_X}, aceY = {ACE_Y};\n",
        initializer("uint16_t", "backColors", [f"0x{c:04x}" for c, _ in palette], 12),
        initializer("uint8_t", "backAlpha", [str(a) for _, a in palette], 18),
        initializer("uint8_t", "backIndices", [str(index) for index in indices], 18),
        initializer("uint8_t", "acePackets", [f"0x{value:02x}" for value in front], 16),
        initializer("TileColors", "tileColors",
                    ["{" + ", ".join(f"0x{c:04x}" for c in (felt, *title_colors(felt))) + "}"
                     for felt in felts], 1),
    ]
    args.output.write_text("\n".join(sections))
    print(f"{len(palette)} back palette entries; {len(indices)} index bytes; {len(front)} bytes for the Ace")
    if args.launcher_frame:
        clean_launcher_frame(*args.launcher_frame)


if __name__ == "__main__":
    main()
