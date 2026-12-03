#pragma once

#include "boot_preference.h"
#include <array>
#include <cstddef>
#include <cstdint>

namespace boot_preference {

constexpr uint32_t sectorAddresses[] = {0x7fe000, 0x7ff000};
constexpr uint32_t sectorBytes = 4096;
constexpr uint32_t magic = 0x31504244;  // DBP1
constexpr uint32_t committed = 0x54494d43;  // CMIT
constexpr size_t commitOffset = 28;
struct alignas(4) Record { std::array<uint8_t, 32> bytes{}; };

struct Choice {
    Mode mode = Mode::Selector;
    uint32_t generation = 0;
    int slot = -1;
};

inline uint32_t read32(const Record& record, size_t off) {
    uint32_t value = 0;
    for (unsigned i = 0; i < 4; ++i) value |= uint32_t(record.bytes[off + i]) << (8 * i);
    return value;
}

inline void write32(Record& record, size_t off, uint32_t value) {
    for (unsigned i = 0; i < 4; ++i) record.bytes[off + i] = uint8_t(value >> (8 * i));
}

inline uint32_t crc32(const Record& record) {
    uint32_t crc = 0xffffffffu;
    for (size_t i = 0; i < 24; ++i) {
        crc ^= record.bytes[i];
        for (unsigned bit = 0; bit < 8; ++bit) crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1u)));
    }
    return ~crc;
}

inline Record encode(Mode mode, uint32_t generation) {
    Record record;
    write32(record, 0, magic);
    record.bytes[4] = 1;
    record.bytes[5] = uint8_t(mode);
    write32(record, 8, generation);
    write32(record, 24, crc32(record));
    write32(record, commitOffset, committed);
    return record;
}

inline Choice decode(const Record& record, int slot) {
    if (read32(record, 0) != magic || record.bytes[4] != 1 || record.bytes[5] > 2
        || record.bytes[6] || record.bytes[7] || read32(record, 12) || read32(record, 16) || read32(record, 20)
        || read32(record, commitOffset) != committed || read32(record, 24) != crc32(record)) return {};
    return {Mode(record.bytes[5]), read32(record, 8), slot};
}

inline Choice choose(const Record& first, const Record& second) {
    const auto a = decode(first, 0), b = decode(second, 1);
    if (a.slot < 0) return b;
    if (b.slot < 0) return a;
    const uint32_t delta = a.generation - b.generation;
    if (delta == 0) return a.mode == b.mode ? a : Choice{};
    if (delta == 0x80000000u) return {};
    return delta < 0x80000000u ? a : b;
}

template<class Flash> bool readRecords(Flash& flash, Record& first, Record& second) {
    return flash.read(sectorAddresses[0], first.bytes.data(), first.bytes.size())
        && flash.read(sectorAddresses[1], second.bytes.data(), second.bytes.size());
}

template<class Flash> bool current(Flash& flash, Choice& result) {
    Record first, second;
    if (!readRecords(flash, first, second)) return false;
    result = choose(first, second);
    return true;
}

template<class Flash> bool save(Flash& flash, Mode mode) {
    Record first, second;
    if (uint8_t(mode) > 2 || !readRecords(flash, first, second)) return false;
    const auto old = choose(first, second);
    if (mode == old.mode) return true;
    const int slot = old.slot == 0 ? 1 : 0;
    const auto predecessor = old.slot < 0 ? decode(second, 1) : old;
    const uint32_t generation = predecessor.slot < 0 ? 0 : predecessor.generation + 1;
    const uint32_t address = sectorAddresses[slot];
    const Record record = encode(mode, generation);
    if (!flash.eraseSector(address) || !flash.write(address, record.bytes.data(), commitOffset)
        || !flash.write(address + commitOffset, record.bytes.data() + commitOffset, 4)) return false;
    Choice written;
    return current(flash, written) && written.mode == mode && written.generation == generation && written.slot == slot;
}

}  // namespace boot_preference
