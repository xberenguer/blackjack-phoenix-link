#pragma once

#include "clean_coins.h"
#include "coin_sampler.h"
#include <cstddef>
#include <cstdint>
#include <cstring>

namespace coin_sampler::packed_cache {

#include "coin_cache_data.inc"

constexpr unsigned mapCount = (maxSize - minSize + 1) * rollCount;
constexpr unsigned spanCount = clean_coins::frameCount * rollCount * canonicalRows;
constexpr unsigned rowCount = 17088;
constexpr unsigned entryCount = 180928;
constexpr size_t mapBytes = mapCount * sizeof(Map);
constexpr size_t rowBytes = rowCount * sizeof(Row);
constexpr size_t texelBytes = entryCount * sizeof(uint32_t);
constexpr size_t cacheBytes = mapBytes + rowBytes + texelBytes + spanCount * sizeof(Span);
constexpr size_t slopeBytes = rollCount * 2 * sizeof(int64_t);
constexpr size_t rowSpanBytes = rowCount * 2;
constexpr unsigned maxReach = packedCoinReach[maxSize - minSize];
static_assert(sizeof(Map) == 8 && sizeof(Row) == 4 && sizeof(Span) == 2);
static_assert(slopeBytes + rowSpanBytes + spanCount * sizeof(Span) == packedCoinDecodedBytes);

inline uint8_t* inflateDestination(uint8_t* storage) {
    return storage + cacheBytes - packedCoinDecodedBytes;
}

inline int32_t coefficient(int64_t term, unsigned size) {
    const uint64_t magnitude = term < 0 ? -term : term;
    // floor(floor(a / 512) / size) is exactly floor(a / (size * 512)).
    // The shift narrows the numerator to 30 bits, avoiding Xtensa's 64-bit division helper.
    const uint32_t reduced = (magnitude + (size << 8)) >> 9;
    const int32_t scaled = reduced / size;
    return term < 0 ? -scaled : scaled;
}

inline uint32_t fnv(const uint8_t* storage) {
    uint32_t hash = 2166136261u;
    const auto* aligned = static_cast<const uint8_t*>(__builtin_assume_aligned(storage, 4));
    for (size_t i = 0; i < cacheBytes; i += sizeof(uint32_t)) {
        uint32_t word;
        std::memcpy(&word, aligned + i, sizeof word);
        hash = (hash ^ (word & 255u)) * 16777619u;
        hash = (hash ^ ((word >> 8) & 255u)) * 16777619u;
        hash = (hash ^ ((word >> 16) & 255u)) * 16777619u;
        hash = (hash ^ (word >> 24)) * 16777619u;
    }
    return hash;
}

enum class Stage { Maps, Texels, Verified };

struct CorrectionCursor {
    const uint8_t* next;
    const uint8_t* end;
    unsigned position = 0;
    uint8_t code = 13;

    bool advance() {
        if (next == end) {
            position = entryCount + 1;
            return true;
        }
        unsigned distance = 0;
        for (unsigned shift = 0; shift <= 14; shift += 7) {
            if (next == end) return false;
            const uint8_t part = *next++;
            distance |= unsigned(part & 127u) << shift;
            if (part & 128u) continue;
            if (!distance || distance > entryCount - position || next == end) return false;
            code = *next++;
            if (code == 13 || code > 25) return false;
            position += distance;
            return true;
        }
        return false;
    }
};

constexpr int8_t deltaU[] = {0, -2,-2,-2,-2,-2, -1,-1,-1,-1,-1, 0,0,0,0,0, 1,1,1,1,1, 2,2,2,2,2};
constexpr int8_t deltaV[] = {0, -2,-1,0,1,2, -2,-1,0,1,2, -2,-1,0,1,2, -2,-1,0,1,2, -2,-1,0,1,2};

template <typename Mark> inline bool expand(uint8_t* storage, Mark mark,
        const uint8_t* corrections = packedCoinCorrections, size_t correctionBytes = sizeof(packedCoinCorrections)) {
    const uint8_t* packed = inflateDestination(storage);
    int64_t slopes[rollCount][2];
    std::memcpy(slopes, packed, sizeof slopes);
    for (const auto& pair : slopes)
        for (const int64_t term : pair)
            if (term < -(int64_t{1} << 38) || term > int64_t{1} << 38) return false;
    auto* maps = reinterpret_cast<Map*>(storage);
    auto* rows = reinterpret_cast<Row*>(storage + mapBytes);
    auto* texels = reinterpret_cast<uint32_t*>(storage + mapBytes + rowBytes);
    const auto* rowSpans = reinterpret_cast<const int8_t*>(packed + slopeBytes);
    unsigned currentRow = 0;
    unsigned currentEntry = 0;

    // The suffix already leaves the canonical frame spans at their final address.
    // First move row extents to their final records, deriving offsets as we go.
    for (unsigned i = 0; i < mapCount; ++i) {
        const unsigned reach = packedCoinReach[i / rollCount];
        if (reach > maxReach || 2 * reach > rowCount - currentRow) return false;
        maps[i] = {currentEntry, uint16_t(currentRow), uint8_t(reach), 0};
        Row prepared[2 * maxReach];
        unsigned mapEntries = 0;
        for (unsigned y = 0; y < 2 * reach; ++y) {
            const int8_t left = rowSpans[2 * (currentRow + y)];
            const int8_t right = rowSpans[2 * (currentRow + y) + 1];
            if (left < -int(reach) || right > int(reach) || left > right) return false;
            prepared[y] = {uint16_t(mapEntries), left, right};
            mapEntries += right - left;
        }
        std::memcpy(rows + currentRow, prepared, 2 * reach * sizeof(Row));
        currentRow += 2 * reach;
        if (mapEntries > entryCount - currentEntry) return false;
        currentEntry += mapEntries;
    }
    if (currentRow != rowCount || currentEntry != entryCount) return false;
    mark(Stage::Maps);

    // The row extents have already moved to the front of the allocation.
    // Sparse corrections live in flash, so nothing unread overlaps the output.
    CorrectionCursor cursor{corrections, corrections + correctionBytes};
    if (!cursor.advance()) return false;
    currentEntry = 0;
    for (unsigned i = 0; i < mapCount; ++i) {
        const auto& map = maps[i];
        const unsigned size = minSize + i / rollCount;
        const auto& pair = slopes[i % rollCount];
        const int32_t cs = coefficient(pair[0], size);
        const int32_t sn = coefficient(pair[1], size);
        for (int y = -map.reach; y < map.reach; ++y) {
            const auto& row = rows[map.row + y + map.reach];
            const unsigned count = row.right - row.left;
            if (count == 0) continue;
            int32_t u = row.left * cs + y * sn;
            int32_t v = -row.left * sn + y * cs;
            uint32_t prepared[2 * maxReach];
            unsigned ordinal = currentEntry + 1;
            for (unsigned x = 0; x < count; ++x) {
                int pu = 4224 + (u >> 16);
                int pv = 4224 + (v >> 16);
                u += cs;
                v -= sn;
                if (ordinal++ == cursor.position) {
                    const auto code = cursor.code;
                    if (!cursor.advance()) return false;
                    if (code == 0) {
                        prepared[x] = 0;
                        continue;
                    }
                    pu += deltaU[code];
                    pv += deltaV[code];
                }
                if (unsigned(pu) >= 8448 || unsigned(pv) >= 8448) return false;
                prepared[x] = validBit | unsigned(pu >> 8) | (unsigned(pv >> 8) << 6)
                    | ((unsigned(pu) & 255u) << 12) | ((unsigned(pv) & 255u) << 20);
            }
            // Buffering one row avoids a PSRAM store barrier after every texel.
            // The complete row's input has been read before this in-place copy.
            std::memcpy(texels + currentEntry, prepared, count * sizeof(uint32_t));
            currentEntry += count;
        }
    }
    if (currentEntry != entryCount || cursor.position != entryCount + 1) return false;
    mark(Stage::Texels);
    if (fnv(storage) != packedCoinFNV) return false;
    mark(Stage::Verified);
    return true;
}

inline bool expand(uint8_t* storage) {
    return expand(storage, [](Stage) {});
}

} // namespace coin_sampler::packed_cache
