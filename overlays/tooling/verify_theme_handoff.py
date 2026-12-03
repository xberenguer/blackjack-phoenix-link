#!/usr/bin/env python3
"""Check that none of the linked maps or flash images overlaps the RTC handoff."""

from pathlib import Path
import struct


THEME_START = 0x5000_1FF0
THEME_END = 0x5000_2000
SHF_ALLOC = 2


def check_range(path, description, address, length):
    if length and address < THEME_END and address + length > THEME_START:
        raise ValueError(f"{path}: {description} overlaps RTC theme slot")


def check_elf(path):
    data = path.read_bytes()
    ident, _, machine, _, _, _, sections, _, _, _, _, entry_size, count, name_index = (
        struct.unpack_from("<16sHHIIIIIHHHHHH", data)
    )
    if ident[:6] != b"\x7fELF\x01\x01" or machine != 94 or entry_size != 40:
        raise ValueError(f"{path}: expected 32-bit, little-endian Xtensa ELF")
    if not 0 < name_index < count or not sections <= len(data) - count * entry_size:
        raise ValueError(f"{path}: missing ELF section table")
    entries = tuple(struct.iter_unpack("<10I", data[sections : sections + count * entry_size]))
    names_at, names_size = entries[name_index][4:6]
    if not names_at <= len(data) - names_size:
        raise ValueError(f"{path}: invalid ELF section names")
    names = data[names_at : names_at + names_size]
    for name_at, _, flags, address, _, length, *_ in entries:
        if flags & SHF_ALLOC:
            name = names[name_at : names.index(b"\0", name_at)].decode("ascii")
            check_range(path, name, address, length)


def check_image(path):
    data = path.read_bytes()
    if len(data) < 24 or data[0] != 0xE9 or struct.unpack_from("<H", data, 12)[0] != 9:
        raise ValueError(f"{path}: expected ESP32-S3 flash image")
    count, offset = data[1], 24
    if not 1 <= count <= 16:
        raise ValueError(f"{path}: invalid flash image segment count")
    for index in range(count):
        address, length = struct.unpack_from("<II", data, offset)
        offset += 8 + length
        if offset >= len(data):
            raise ValueError(f"{path}: truncated flash image segment")
        check_range(path, f"segment {index}", address, length)


def verify(launcher, blackjack):
    for image in (launcher / "firmware.elf", blackjack / "stardust-sticks3.elf"):
        check_elf(image)
    for image in (
        launcher / "bootloader.bin",
        launcher / "firmware.bin",
        blackjack / "stardust-sticks3.bin",
    ):
        check_image(image)


if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    verify(
        root / "phoenix/.pio/build/m5stack-sticks3",
        root / "blackjack/firmware/build",
    )
    print("RTC theme slot 0x50001ff0–0x50001fff is reserved across both apps and bootloader")
