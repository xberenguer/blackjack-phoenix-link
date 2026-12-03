#include "dual_assets.h"
#include <Arduino.h>
#include <esp_heap_caps.h>
#include <rom/miniz.h>
#include <cstdlib>

#define DR_FLAC_IMPLEMENTATION
#define DR_FLAC_NO_STDIO
#define DR_FLAC_NO_OGG
#define DR_FLAC_NO_SIMD
#include "third_party/dr_flac.h"

namespace {
struct PackedAsset {
    const uint8_t* bytes;
    size_t packed;
    size_t unpacked;
    bool flac;
};
#include "dual_asset_data.inc"

void* allocate(size_t bytes, void*) {
    return heap_caps_malloc(bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
}
void* reallocate(void* address, size_t bytes, void*) {
    return heap_caps_realloc(address, bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
}
void release(void* address, void*) {
    heap_caps_free(address);
}
const drflac_allocation_callbacks callbacks = {nullptr, allocate, reallocate, release};
}

const void* dual_assets::unpack(unsigned index, size_t size) {
    if (index >= sizeof(packed_assets) / sizeof(packed_assets[0])) std::abort();
    const auto& asset = packed_assets[index];
    if (asset.unpacked != size) std::abort();
    if (asset.flac) {
        auto* audio = drflac_open_memory(asset.bytes, asset.packed, &callbacks);
        if (!audio || audio->channels != 1 || audio->sampleRate != 22050) std::abort();
        auto* pcm = static_cast<drflac_int16*>(allocate(size, nullptr));
        if (!pcm || drflac_read_pcm_frames_s16(audio, size / sizeof(*pcm), pcm) != size / sizeof(*pcm))
            std::abort();
        drflac_int16 extra;
        if (drflac_read_pcm_frames_s16(audio, 1, &extra) != 0) std::abort();
        drflac_close(audio);
        return pcm;
    }
    const auto destination = static_cast<uint8_t*>(allocate(size, nullptr));
    const auto decoder = static_cast<tinfl_decompressor*>(allocate(sizeof(tinfl_decompressor), nullptr));
    if (!destination || !decoder) std::abort();
    tinfl_init(decoder);
    size_t input_size = asset.packed;
    size_t output_size = size;
    const auto result = tinfl_decompress(decoder, asset.bytes, &input_size, destination, destination,
        &output_size, TINFL_FLAG_PARSE_ZLIB_HEADER | TINFL_FLAG_USING_NON_WRAPPING_OUTPUT_BUF);
    release(decoder, nullptr);
    if (result != TINFL_STATUS_DONE || input_size != asset.packed || output_size != size) std::abort();
    return destination;
}
