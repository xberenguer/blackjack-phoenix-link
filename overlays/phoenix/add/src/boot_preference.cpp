#include "boot_preference.h"
#include "boot_preference_journal.h"

#include <esp_flash.h>

namespace boot_preference {
namespace {
#include "boot_preference_map.inc"

struct DeviceFlash {
    bool read(uint32_t address, void* bytes, size_t size) {
        return esp_flash_read(esp_flash_default_chip, bytes, address, size) == ESP_OK;
    }
    bool eraseSector(uint32_t address) {
        return esp_flash_erase_region(esp_flash_default_chip, address, sectorBytes) == ESP_OK;
    }
    bool write(uint32_t address, const void* bytes, size_t size) {
        return esp_flash_write(esp_flash_default_chip, bytes, address, size) == ESP_OK;
    }
};

bool exactDualLayout() {
    uint32_t capacity = 0;
    if (esp_flash_get_size(esp_flash_default_chip, &capacity) != ESP_OK || capacity != 0x800000) return false;
    DeviceFlash flash;
    alignas(4) uint8_t page[128];
    for (unsigned offset = 0; offset < sectorBytes; offset += sizeof(page)) {
        if (!flash.read(0x8000 + offset, page, sizeof(page))) return false;
        for (unsigned i = 0; i < sizeof(page); ++i) {
            const auto at = offset + i;
            if (page[i] != (at < sizeof(dualMapPrefix) ? dualMapPrefix[at] : 0xff)) return false;
        }
    }
    return true;
}

bool enabled;
}

void initialize() { enabled = exactDualLayout(); }
bool available() { return enabled; }

Mode selection() {
    DeviceFlash flash;
    Choice result;
    return enabled && current(flash, result) ? result.mode : Mode::Selector;
}

bool setSelection(Mode mode) {
    DeviceFlash flash;
    return enabled && exactDualLayout() && save(flash, mode);
}

}  // namespace boot_preference
