#include "boot_preference.h"
#include "boot_preference_journal.h"

#include <esp_flash.h>
#include <esp_ota_ops.h>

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
    if (!enabled || !exactDualLayout() || !save(flash, mode)) return false;
    // The confirmed preference is durable even if a subsequent OTA operation
    // loses power. Either app can repair its boot target on the next startup.
    selectBootTarget(mode);
    return true;
}

bool selectBootTarget(Mode mode) {
    if (!enabled) return false;
    const bool blackjack = mode == Mode::Blackjack;
    const auto* target = esp_partition_find_first(ESP_PARTITION_TYPE_APP,
        blackjack ? ESP_PARTITION_SUBTYPE_APP_OTA_0 : ESP_PARTITION_SUBTYPE_APP_FACTORY,
        blackjack ? "blackjack" : "dual_menu");
    const auto* assigned = esp_ota_get_boot_partition();
    if (!target || target->address != (blackjack ? 0x410000u : 0x10000u)) return false;
    if (assigned && assigned->address == target->address) return true;
    if (esp_ota_set_boot_partition(target) != ESP_OK) return false;
    assigned = esp_ota_get_boot_partition();
    return assigned && assigned->address == target->address;
}

}  // namespace boot_preference
