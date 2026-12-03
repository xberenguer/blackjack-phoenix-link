#include "dual_assets.h"
#include <Arduino.h>
#include <esp_heap_caps.h>
#include <rom/miniz.h>
#include <atomic>
#include <cstdlib>
#if defined(ARDUINO_ARCH_ESP32) && !CONFIG_FREERTOS_UNICORE
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>
#include <freertos/task.h>
#endif

#define DR_FLAC_IMPLEMENTATION
#define DR_FLAC_NO_STDIO
#define DR_FLAC_NO_OGG
#define DR_FLAC_NO_SIMD
#include "third_party/dr_flac.h"

namespace {
enum class Group : uint8_t { Graphics, Audio };

struct PackedAsset {
    const uint8_t* bytes;
    size_t packed;
    size_t unpacked;
    Group group;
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

// Keep small codec state in faster internal SRAM when sufficient memory
// remains for hardware DMA and task stacks. PCM and images stay in PSRAM.
constexpr uint32_t internalMemory = MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT;
bool canUseInternalMemory(size_t bytes) {
    return bytes <= 65536 && heap_caps_get_free_size(internalMemory) > bytes + 32768;
}
void* codecAllocate(size_t bytes, void*) {
    if (canUseInternalMemory(bytes)) {
        if (auto* result = heap_caps_malloc(bytes, internalMemory)) return result;
    }
    return allocate(bytes, nullptr);
}
void* codecReallocate(void* address, size_t bytes, void*) {
    if (canUseInternalMemory(bytes)) {
        if (auto* result = heap_caps_realloc(address, bytes, internalMemory)) return result;
    }
    return reallocate(address, bytes, nullptr);
}
const drflac_allocation_callbacks callbacks = {nullptr, codecAllocate, codecReallocate, release};
}

namespace {
constexpr size_t assetCount = sizeof(packed_assets) / sizeof(packed_assets[0]);
// Zero initialization precedes all translation-unit dynamic initialization.
// Inline/header array references can therefore reserve in any TU order.
void* destinations[assetCount]{};
std::atomic_bool prepared{false};
bool preparing = false;
bool primaryReady = false;
bool audioStarted = false;

void decode(const PackedAsset& asset, void* storage) {
    const size_t size = asset.unpacked;
    if (asset.group != Group::Graphics) {
        auto* audio = drflac_open_memory(asset.bytes, asset.packed, &callbacks);
        if (!audio || audio->channels != 1 || audio->sampleRate != 22050) std::abort();
        auto* pcm = static_cast<drflac_int16*>(storage);
        if (drflac_read_pcm_frames_s16(audio, size / sizeof(*pcm), pcm) != size / sizeof(*pcm))
            std::abort();
        drflac_int16 extra;
        if (drflac_read_pcm_frames_s16(audio, 1, &extra) != 0) std::abort();
        drflac_close(audio);
        return;
    }
    const auto destination = static_cast<uint8_t*>(storage);
    const auto decoder = static_cast<tinfl_decompressor*>(codecAllocate(sizeof(tinfl_decompressor), nullptr));
    if (!decoder) std::abort();
    tinfl_init(decoder);
    size_t input_size = asset.packed;
    size_t output_size = size;
    const auto result = tinfl_decompress(decoder, asset.bytes, &input_size, destination, destination,
        &output_size, TINFL_FLAG_PARSE_ZLIB_HEADER | TINFL_FLAG_USING_NON_WRAPPING_OUTPUT_BUF);
    release(decoder, nullptr);
    if (result != TINFL_STATUS_DONE || input_size != asset.packed || output_size != size) std::abort();
}

void decodeGroup(Group group) {
    for (unsigned index = 0; index < assetCount; ++index) {
        const auto& asset = packed_assets[index];
        if (asset.group == group) decode(asset, destinations[index]);
    }
}

#if defined(ARDUINO_ARCH_ESP32) && !CONFIG_FREERTOS_UNICORE
StaticSemaphore_t audioSignal;
SemaphoreHandle_t audioReady = nullptr;

void decodeAudioTask(void* done) {
    decodeGroup(Group::Audio);
    xSemaphoreGive(static_cast<SemaphoreHandle_t>(done));
    vTaskDelete(nullptr);
}
#endif
}

const void* dual_assets::unpack(unsigned index, size_t size) {
    if (index >= assetCount || packed_assets[index].unpacked != size) std::abort();
    if (!destinations[index]) {
        destinations[index] = allocate(size, nullptr);
        if (!destinations[index]) std::abort();
    }
    return destinations[index];
}

void dual_assets::startAudioPreparation() {
    if (audioStarted) return;
    audioStarted = true;
    for (unsigned index = 0; index < assetCount; ++index) unpack(index, packed_assets[index].unpacked);
#if defined(ARDUINO_ARCH_ESP32) && !CONFIG_FREERTOS_UNICORE
    audioReady = xSemaphoreCreateBinaryStatic(&audioSignal);
    const auto started = xTaskCreatePinnedToCore(decodeAudioTask, "dual_pcm", 6144, audioReady,
        uxTaskPriorityGet(nullptr), nullptr, 1 - xPortGetCoreID());
    if (started != pdPASS) {
        vSemaphoreDelete(audioReady);
        audioReady = nullptr;
    }
#endif
}

void dual_assets::preparePrimary() {
    if (primaryReady) return;
    if (preparing) std::abort();
    preparing = true;
    startAudioPreparation();
    decodeGroup(Group::Graphics);
    primaryReady = true;
    preparing = false;
}

void dual_assets::finishPreparation() {
    if (allPrepared()) return;
    if (!primaryReady) std::abort();
    // Only the independent MP3 stream and its caches are used during setup.
    // The caller joins here before registering any packed reference cue.
#if defined(ARDUINO_ARCH_ESP32) && !CONFIG_FREERTOS_UNICORE
    if (audioReady) {
        if (xSemaphoreTake(audioReady, portMAX_DELAY) != pdTRUE) std::abort();
        vSemaphoreDelete(audioReady);
    } else
#endif
    {
        decodeGroup(Group::Audio);
    }
    prepared.store(true, std::memory_order_release);
}

bool dual_assets::allPrepared() { return prepared.load(std::memory_order_acquire); }
