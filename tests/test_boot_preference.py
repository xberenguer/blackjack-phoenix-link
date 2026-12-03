import hashlib
import importlib.util
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib


ROOT = Path(__file__).resolve().parents[1]
CPP = ROOT / "overlays/phoenix/add/src"
RUST = ROOT / "overlays/blackjack/add/firmware/src"


def record(mode, generation):
    header = struct.pack("<4sBB2xI12x", b"DBP1", 1, mode, generation)
    return header + struct.pack("<I4s", zlib.crc32(header), b"CMIT")


def image(table, first=b"", second=b""):
    return b"".join(blob.ljust(4096, b"\xff") for blob in (table, first, second))


ESP_FLASH_H = """
#include <stdint.h>
#include <stddef.h>
struct esp_flash_t {};
extern esp_flash_t* esp_flash_default_chip;
constexpr int ESP_OK = 0;
int esp_flash_get_size(esp_flash_t*, uint32_t*);
int esp_flash_read(esp_flash_t*, void*, uint32_t, size_t);
int esp_flash_write(esp_flash_t*, const void*, uint32_t, size_t);
int esp_flash_erase_region(esp_flash_t*, uint32_t, size_t);
"""


CPP_FIXTURE = """
#include <esp_flash.h>
#include "boot_preference.h"
#include <cassert>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>

esp_flash_t* esp_flash_default_chip;
uint8_t flash[3 * 4096];
uint32_t capacity;
bool interruptCommit;
unsigned mutations;

size_t offset(uint32_t address) {
    if (address >= 0x7fe000 && address < 0x800000) return 4096 + address - 0x7fe000;
    assert(address >= 0x8000 && address < 0x9000);
    return address - 0x8000;
}
int esp_flash_get_size(esp_flash_t*, uint32_t* size) { *size = capacity; return ESP_OK; }
int esp_flash_read(esp_flash_t*, void* bytes, uint32_t address, size_t count) {
    std::memcpy(bytes, flash + offset(address), count);
    return ESP_OK;
}
int esp_flash_write(esp_flash_t*, const void* bytes, uint32_t address, size_t count) {
    ++mutations;
    assert(address >= 0x7fe000 && address < 0x800000);
    assert((count == 28 && address % 4096 == 0) || (count == 4 && address % 4096 == 28));
    const auto* input = static_cast<const uint8_t*>(bytes);
    auto* destination = flash + offset(address);
    const bool partial = interruptCommit && count == 4;
    for (size_t i = 0; i < (partial ? 2 : count); ++i) {
        assert((destination[i] & input[i]) == input[i]);
        destination[i] &= input[i];
    }
    return partial ? 1 : ESP_OK;
}
int esp_flash_erase_region(esp_flash_t*, uint32_t address, size_t count) {
    ++mutations;
    assert((address == 0x7fe000 || address == 0x7ff000) && count == 4096);
    std::memset(flash + offset(address), 0xff, count);
    return ESP_OK;
}
int main(int argc, char** argv) {
    assert(argc == 6);
    std::ifstream input(argv[1], std::ios::binary);
    assert(input.read(reinterpret_cast<char*>(flash), sizeof(flash)));
    capacity = std::strtoul(argv[3], nullptr, 10);
    interruptCommit = std::atoi(argv[5]);
    boot_preference::initialize();
    int before = boot_preference::available() ? int(boot_preference::selection()) : -1;
    bool saved = boot_preference::setSelection(boot_preference::Mode(std::atoi(argv[4])));
    int after = boot_preference::available() ? int(boot_preference::selection()) : -1;
    std::cout << before << ' ' << saved << ' ' << after << ' ' << mutations << '\\n';
    std::ofstream output(argv[2], std::ios::binary);
    assert(output.write(reinterpret_cast<const char*>(flash), sizeof(flash)));
}
"""


RUST_FIXTURE = """
extern crate self as esp_storage;
mod boot_preference;
mod boot_preference_journal;

pub struct FlashStorage<'a> {
    bytes: &'a mut [u8],
    capacity: usize,
    interrupt_commit: bool,
    mutations: usize,
}
fn offset(address: u32) -> usize {
    if (0x7fe000..0x800000).contains(&address) {
        return (4096 + address - 0x7fe000) as usize;
    }
    assert!((0x8000..0x9000).contains(&address));
    (address - 0x8000) as usize
}
impl FlashStorage<'_> {
    pub fn capacity(&self) -> usize { self.capacity }
    pub fn read_nor(&self, address: u32, output: &mut [u8]) -> Result<(), ()> {
        let off = offset(address);
        output.copy_from_slice(&self.bytes[off..off + output.len()]);
        Ok(())
    }
    pub fn write_nor(&mut self, address: u32, input: &[u8]) -> Result<(), ()> {
        self.mutations += 1;
        assert!((0x7fe000..0x800000).contains(&address));
        assert!((input.len() == 28 && address % 4096 == 0) || (input.len() == 4 && address % 4096 == 28));
        let off = offset(address);
        let partial = self.interrupt_commit && input.len() == 4;
        let length = if partial { 2 } else { input.len() };
        for (destination, &byte) in self.bytes[off..off + length].iter_mut().zip(input) {
            assert_eq!(*destination & byte, byte);
            *destination &= byte;
        }
        if partial { Err(()) } else { Ok(()) }
    }
    pub fn erase(&mut self, start: u32, end: u32) -> Result<(), ()> {
        self.mutations += 1;
        assert!([0x7fe000, 0x7ff000].contains(&start));
        assert_eq!(end - start, 4096);
        let off = offset(start);
        self.bytes[off..off + 4096].fill(0xff);
        Ok(())
    }
}
fn main() {
    let args: Vec<_> = std::env::args().collect();
    let mut bytes = std::fs::read(&args[1]).unwrap();
    let mut flash = FlashStorage { bytes: &mut bytes, capacity: args[3].parse().unwrap(),
                                   interrupt_commit: args[5] == "1", mutations: 0 };
    let before = boot_preference::selection(&mut flash).map_or(-1, i32::from);
    let saved = boot_preference::save_selection(&mut flash, args[4].parse().unwrap());
    let after = boot_preference::selection(&mut flash).map_or(-1, i32::from);
    println!("{before} {} {after} {}", u8::from(saved), flash.mutations);
    std::fs::write(&args[2], bytes).unwrap();
}
"""


class BootPreferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.path = Path(tmp.name)
        script = ROOT / "tools/build-components.py"
        spec = importlib.util.spec_from_file_location("build_components", script)
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        cls.table = builder.boot_preference_map_prefix()
        assert hashlib.sha256(cls.table.ljust(3072, b"\xff")).hexdigest() == builder.TABLE_SHA
        (cls.path / "esp_flash.h").write_text(ESP_FLASH_H)
        (cls.path / "boot_preference_map.inc").write_text(
            "constexpr uint8_t dualMapPrefix[] = {" + ",".join(str(byte) for byte in cls.table) + "};\n")
        (cls.path / "boot_preference_map.bin").write_bytes(cls.table)
        (cls.path / "fixture.cpp").write_text(CPP_FIXTURE)
        (cls.path / "fixture.rs").write_text(RUST_FIXTURE)
        for path in RUST.glob("boot_preference*.rs"):
            shutil.copy2(path, cls.path)
        rustc = shutil.which("rustc") or str(Path.home() / ".cargo/bin/rustc")
        subprocess.run([os.environ.get("CXX", "c++"), "-std=c++17", "-Wall", "-Wextra", "-Werror", "-I", cls.path, "-I", CPP,
                        CPP / "boot_preference.cpp", cls.path / "fixture.cpp", "-o", cls.path / "phoenix"], check=True)
        subprocess.run([rustc, "--edition", "2021", "-D", "warnings", cls.path / "fixture.rs", "-o", cls.path / "blackjack"], check=True)

    def device(self, executable, flash, mode, expected, *, capacity=0x800000, interrupt=False):
        before, after = self.path / "before.bin", self.path / "after.bin"
        before.write_bytes(flash)
        summary = subprocess.check_output([self.path / executable, before, after, str(capacity), str(mode), str(int(interrupt))], text=True)
        self.assertEqual(tuple(map(int, summary.split())), expected)
        return after.read_bytes()

    def test_both_games_share_choice_and_exact_record_bytes(self):
        blank = image(self.table)
        phoenix = self.device("phoenix", blank, 1, (0, 1, 1, 3))
        self.assertEqual(phoenix, image(self.table, record(1, 0)))
        unchanged = self.device("blackjack", phoenix, 1, (1, 1, 1, 0))
        self.assertEqual(unchanged, phoenix)
        blackjack = self.device("blackjack", phoenix, 2, (1, 1, 2, 3))
        self.assertEqual(blackjack, image(self.table, record(1, 0), record(2, 1)))
        selector = self.device("phoenix", blackjack, 0, (2, 1, 0, 3))
        self.assertEqual(selector, image(self.table, record(0, 2), record(2, 1)))

    def test_partial_commit_crc_conflict_wrap_and_exact_map_guard(self):
        for device in ("phoenix", "blackjack"):
            with self.subTest(device=device):
                initial = image(self.table, record(1, 9))
                interrupted = self.device(device, initial, 2, (1, 0, 1, 3), interrupt=True)
                self.assertEqual(interrupted[4096:8192], initial[4096:8192])
                self.assertEqual(interrupted[8192 + 28:8192 + 32], b"CM\xff\xff")
                torn = bytearray(record(2, 10))
                torn[9] ^= 64
                corrupt = image(self.table, record(1, 9), torn)
                self.assertEqual(self.device(device, corrupt, 1, (1, 1, 1, 0)), corrupt)
                for generation in (9, 9 + 0x80000000):
                    ambiguous = image(self.table, record(1, generation), record(2, 9))
                    self.assertEqual(self.device(device, ambiguous, 0, (0, 1, 0, 0)), ambiguous)
                    repaired = self.device(device, ambiguous, 1, (0, 1, 1, 3))
                    self.assertEqual(repaired, image(self.table, record(1, 10), record(2, 9)))
                wrapped = image(self.table, record(1, 0xffffffff))
                self.assertEqual(self.device(device, wrapped, 2, (1, 1, 2, 3)),
                                 image(self.table, record(1, 0xffffffff), record(2, 0)))
                invalid = image(self.table + b"\x00", record(1, 9))
                self.assertEqual(self.device(device, invalid, 2, (-1, 0, -1, 0)), invalid)
                self.assertEqual(self.device(device, initial, 2, (-1, 0, -1, 0), capacity=0x1000000), initial)
                self.assertEqual(self.device(device, initial, 3, (1, 0, 1, 0)), initial)
