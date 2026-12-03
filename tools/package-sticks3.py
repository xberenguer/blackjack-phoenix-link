#!/usr/bin/env python3
"""Package the reviewed v0.1.0 StickS3 dual-boot build outputs."""

import argparse
import hashlib
import json
import struct
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory


VERSION = "0.1.0"
ARCHIVE = f"sticks3-dual-boot-v{VERSION}.zip"
FLASH_BYTES = 0x800000
SECTOR = 0x1000
PIO = Path("phoenix/.pio/build/m5stack-sticks3")
INPUTS = {
    "bootloader.bin": (PIO / "bootloader.bin", "1776e4dd896a69d0a5c2e79957b0e2a88aa4129b1381d6478683515a1f6af343"),
    "partitions.bin": (PIO / "partitions.bin", "dc38990eb958456863d4788d494f5af589a217ac3f831021cbda2fb7d7c2c0da"),
    "launcher-phoenix.bin": (PIO / "firmware.bin", "26b656eb87487ba51cedf65ef414c98e0d51448a891d7c63b53102b05fa93a1e"),
    "blackjack.bin": (Path("blackjack/firmware/build/stardust-sticks3.bin"), "1e0efd8f7caec2168ede9c1730f9e002d7dd9df60bb64b1d00cbaac3eb356a6c"),
    "feature-music.bin": (Path("phoenix/data/feature_music.mp3"), "ff6fb76c36e0b08779a1fa864ac1495cf43c19cada1bb5c70f8bdef85ea5ad01"),
    "feature-atlas.bin": (Path("phoenix/data/phoenix_atlas.zlib"), "d446eed1663db531ac8dbe927d41e32f262d0c445a323085e76b4bfd25f24d3c"),
}
PARTITIONS = (
    ("nvs", 1, 2, 0x9000, 0x5000),
    ("otadata", 1, 0, 0xE000, 0x2000),
    ("dual_menu", 0, 0, 0x10000, 0x400000),
    ("blackjack", 0, 0x10, 0x410000, 0x206000),
    ("featuremusic", 1, 0x42, 0x616000, 0x126000),
    ("featureatlas", 1, 0x43, 0x73C000, 0x31000),
    ("rustresume", 1, 0x41, 0x770000, 0x80000),
    ("rustsave", 1, 0x40, 0x7F0000, 0x2000),
)
PART_BY_NAME = {name: (offset, size) for name, _, _, offset, size in PARTITIONS}
PROTECTED = ("nvs", "rustresume", "rustsave")
WRITES = (
    ("bootloader.bin", "bootloader", 0, 0x8000),
    ("partitions.bin", "partitions", 0x8000, SECTOR),
    ("ota-factory.bin", "otadata", *PART_BY_NAME["otadata"]),
    ("launcher-phoenix.bin", "dual_menu", *PART_BY_NAME["dual_menu"]),
    ("blackjack.bin", "blackjack", *PART_BY_NAME["blackjack"]),
    ("feature-music.bin", "featuremusic", *PART_BY_NAME["featuremusic"]),
    ("feature-atlas.bin", "featureatlas", *PART_BY_NAME["featureatlas"]),
)
ESP_IMAGES = ("bootloader.bin", "launcher-phoenix.bin", "blackjack.bin")
README = Path(__file__).resolve().parents[1] / "INSTALL.md"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def validate(payloads, blackjack_digest):
    """Check identity and the full sector erase ranges, not just byte counts."""
    require(set(payloads) == {name for name, *_ in WRITES}, "Unexpected flash file set")
    for name, (_, expected) in INPUTS.items():
        if name == "blackjack.bin":
            expected = blackjack_digest
        require(sha(payloads[name]) == expected, f"Unreviewed build output for {name}")
    require(payloads["ota-factory.bin"] == b"\xff" * 0x2000, "OTA state must start empty")

    table = payloads["partitions.bin"]
    require(len(table) == 3072, "Expected the generated 3 KiB partition table")
    for index, (name, kind, subtype, offset, size) in enumerate(PARTITIONS):
        entry = struct.unpack_from("<HBBII16sI", table, index * 32)
        require(entry == (0x50AA, kind, subtype, offset, size, name.encode().ljust(16, b"\0"), 0),
                f"Partition table mismatch for {name}")
    end = len(PARTITIONS) * 32
    require(table[end:end + 16] == b"\xeb\xeb" + b"\xff" * 14, "Missing table digest record")
    require(table[end + 16:end + 32] == hashlib.md5(table[:end]).digest(), "Invalid table digest")
    require(table[end + 32:] == b"\xff" * (len(table) - end - 32), "Unexpected trailing table entries")

    rows = []
    last_end = 0
    for name, label, offset, capacity in WRITES:
        data = payloads[name]
        erased = (len(data) + SECTOR - 1) // SECTOR * SECTOR
        region_end = offset + erased
        require(offset % SECTOR == 0 and offset >= last_end, f"Misaligned or overlapping write at {label}")
        require(0 < erased <= capacity and region_end <= FLASH_BYTES, f"{name} exceeds its flash region")
        for protected in PROTECTED:
            start, length = PART_BY_NAME[protected]
            require(region_end <= start or offset >= start + length, f"{name} erases {protected}")
        if name in ESP_IMAGES:
            require(data[0] == 0xE9 and data[3] >> 4 == 3 and data[12:14] == b"\x09\0",
                    f"{name} must target the 8 MiB ESP32-S3")
            require(data[23] == 1 and hashlib.sha256(data[:-32]).digest() == data[-32:],
                    f"{name} has an invalid embedded image digest")
        rows.append({
            "file": name, "region": label, "address": f"0x{offset:06x}",
            "bytes": len(data), "capacity": capacity, "erase_bytes": erased, "sha256": sha(data),
        })
        last_end = region_end
    return rows


def release_files(payloads, blackjack_digest):
    manifest = {
        "schema_version": 1,
        "product": "Blackjack + Phoenix Link",
        "version": VERSION,
        "target": "M5Stack StickS3",
        "flash_bytes": FLASH_BYTES,
        "games": [
            {"name": "Confucius Say", "base_version": "0.2.179", "file": "launcher-phoenix.bin"},
            {"name": "Blackjack", "base_version": "0.12.9", "file": "blackjack.bin"},
        ],
        "protected_regions": {
            name: {"address": f"0x{PART_BY_NAME[name][0]:06x}", "bytes": PART_BY_NAME[name][1]}
            for name in PROTECTED
        },
        "writes": validate(payloads, blackjack_digest),
    }
    files = {name: payloads[name] for name, *_ in WRITES}
    files["manifest.json"] = (json.dumps(manifest, indent=2) + "\n").encode()
    files["INSTALL.md"] = README.read_bytes()
    files["SHA256SUMS"] = "".join(f"{sha(data)}  {name}\n" for name, data in files.items()).encode()
    return files


def verify(archive, blackjack_digest):
    with zipfile.ZipFile(archive) as bundle:
        names = bundle.namelist()
        require(len(names) == len(set(names)), "Duplicate ZIP members")
        payloads = {name: bundle.read(name) for name, *_ in WRITES}
        expected = release_files(payloads, blackjack_digest)
        require(set(names) == set(expected), "Unexpected ZIP members")
        for name, data in expected.items():
            require(bundle.read(name) == data, f"Archive mismatch for {name}")
    print(f"Verified {archive.name} ({archive.stat().st_size:,} bytes)")


def package(build_root, output, blackjack_binary, blackjack_digest):
    sources = {name: build_root / path for name, (path, _) in INPUTS.items()}
    if blackjack_binary:
        sources["blackjack.bin"] = blackjack_binary
    payloads = {name: path.read_bytes() for name, path in sources.items()}
    payloads["ota-factory.bin"] = b"\xff" * 0x2000
    files = release_files(payloads, blackjack_digest)
    require(not output.exists(), f"Choose a new release directory instead of {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="sticks3-package-", dir=output.parent) as temp:
        stage = Path(temp) / "release"
        stage.mkdir()
        archive = stage / ARCHIVE
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
            for name, data in files.items():
                member = zipfile.ZipInfo(name)
                member.create_system = 3
                member.external_attr = 0o100644 << 16
                bundle.writestr(member, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        verify(archive, blackjack_digest)
        (stage / "SHA256SUMS").write_text(f"{sha(archive.read_bytes())}  {archive.name}\n")
        stage.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("package")
    build.add_argument("build_root", type=Path, help="Directory containing the paired local builds")
    build.add_argument("output", type=Path, help="New release output directory")
    build.add_argument("--blackjack-bin", type=Path, help="Path to the reviewed replacement Blackjack app")
    check = sub.add_parser("verify")
    check.add_argument("archive", type=Path)
    for command in (build, check):
        command.add_argument("--blackjack-sha256", default=INPUTS["blackjack.bin"][1],
                             help="Expected SHA-256 of the reviewed Blackjack app")
    args = parser.parse_args()
    if args.command == "package":
        package(args.build_root, args.output, args.blackjack_bin, args.blackjack_sha256)
    else:
        verify(args.archive, args.blackjack_sha256)


if __name__ == "__main__":
    main()
