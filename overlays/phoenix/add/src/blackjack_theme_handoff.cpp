#include "blackjack_theme_handoff.h"
#include "blackjack_theme_roll.h"

#include <sdkconfig.h>

namespace {
// ESP32-S3 RTC slow SRAM is 0x50000000–0x50001fff. The bundle verifier
// reserves this final 16 bytes across both app images and the bootloader.
constexpr uintptr_t ThemeSlot = 0x50001ff0;
constexpr uint32_t ThemeMagic = 0x42544d31;
static_assert(CONFIG_ESP32S3_ULP_COPROC_RESERVE_MEM == 0, "RTC theme slot requires no ULP");

volatile uint32_t* slot() {
    return reinterpret_cast<volatile uint32_t*>(ThemeSlot);
}

void memory_barrier() {
    asm volatile ("memw" ::: "memory");
}
}

void clear_blackjack_theme() {
    auto* words = slot();
    for (unsigned i = 0; i < 4; ++i) {
        words[i] = 0;
    }
    memory_barrier();
}

void store_blackjack_theme(uint8_t felt, uint8_t back) {
    clear_blackjack_theme();
    if (!validBlackjackTheme(felt, back)) {
        return;
    }
    const uint32_t payload = uint32_t(felt) | (uint32_t(back) << 8);
    auto* words = slot();
    words[1] = payload;
    words[2] = ~payload;
    words[3] = ~ThemeMagic;
    memory_barrier();
    words[0] = ThemeMagic;
    memory_barrier();
}
