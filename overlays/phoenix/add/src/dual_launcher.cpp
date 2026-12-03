#include "dual_launcher.h"
#include "blackjack_theme_handoff.h"
#include "blackjack_tile_theme.h"
#ifdef DUAL_BOOT_PREFERENCES
#include "boot_preference.h"
#endif
#include "platform_entropy125.h"
#include <M5Unified.h>
#include <driver/usb_serial_jtag.h>
#include <esp_heap_caps.h>
#include <esp_ota_ops.h>
#include <freertos/semphr.h>
#include <hal/usb_serial_jtag_ll.h>
#include <rom/miniz.h>
#include <cstdio>
#include <cstring>

void uiPrepareCoinSampling();

namespace {
#include "dual_launcher_frames.inc"
constexpr size_t frameBytes = 240 * 135 * sizeof(uint16_t);
uint32_t bootTimes[6]{};
StaticSemaphore_t coinSignal;
SemaphoreHandle_t coinReady = nullptr;

void prepareCoins(void* done) {
    uiPrepareCoinSampling();
    xSemaphoreGive(static_cast<SemaphoreHandle_t>(done));
    vTaskDelete(nullptr);
}

enum class Action { None, Switch, Play, Status, Theme };

Action debugAction() {
    static char command[24]{};
    static size_t length = 0;
    uint8_t value;
    while (usb_serial_jtag_read_bytes(&value, 1, 0) == 1) {
        if (value == '\r' || value == '\n') {
            command[length] = 0;
            length = 0;
            if (!std::strcmp(command, "launcher status")) return Action::Status;
            if (!std::strcmp(command, "launcher theme")) return Action::Theme;
            if (!std::strcmp(command, "launcher grey")) return Action::Switch;
            if (!std::strcmp(command, "launcher blue")) return Action::Play;
        } else if (length < sizeof(command) - 1) {
            command[length++] = char(value);
        }
    }
    return Action::None;
}

void reportLine(const char* line) {
    usb_serial_jtag_write_bytes(line, std::strlen(line), 0);
    if (usb_serial_jtag_ll_txfifo_writable()) {
        usb_serial_jtag_ll_ena_intr_mask(USB_SERIAL_JTAG_INTR_SERIAL_IN_EMPTY);
        usb_serial_jtag_ll_txfifo_flush();
    }
}

void reportSelection(bool blackjack) {
    reportLine(blackjack ? "DUAL MENU blackjack\n" : "DUAL MENU confucius\n");
}

void reportTheme(BlackjackTheme theme) {
    char line[] = "DUAL THEME felt=0 back=0\n";
    line[sizeof("DUAL THEME felt=") - 1] += theme.felt;
    line[sizeof("DUAL THEME felt=0 back=") - 1] += theme.back;
    reportLine(line);
}

void showBlackjackLoading() {
    // Matches the first frame geometry in the Blackjack firmware.
    constexpr uint8_t title[7][7] = {
        {16, 16, 16, 16, 16, 16, 31}, {14, 17, 17, 17, 17, 17, 14},
        {14, 17, 17, 31, 17, 17, 17}, {30, 17, 17, 17, 17, 17, 30},
        {14, 4, 4, 4, 4, 4, 14}, {17, 25, 21, 19, 17, 17, 17},
        {14, 17, 16, 23, 17, 17, 14},
    };
    M5.Display.startWrite();
    M5.Display.fillScreen(0x0863);
    for (int letter = 0; letter < 7; ++letter) {
        for (int row = 0; row < 7; ++row) {
            for (int column = 0; column < 5; ++column) {
                if (title[letter][row] & (16 >> column)) {
                    M5.Display.fillRect(79 + letter * 12 + column * 2, 44 + row * 2, 2, 2, 0xde7d);
                }
            }
        }
    }
    M5.Display.fillRect(66, 76, 108, 6, 0x2947);
    M5.Display.fillRect(66, 76, 13, 6, 0xb7d2);
    M5.Display.endWrite();
    M5.Display.waitDisplay();
}

void startBlackjack(BlackjackTheme theme) {
#ifdef DUAL_BOOT_PREFERENCES
    if (boot_preference::selectBootTarget(boot_preference::Mode::Blackjack)) {
#else
    const auto* target = esp_partition_find_first(
        ESP_PARTITION_TYPE_APP, ESP_PARTITION_SUBTYPE_APP_OTA_0, "blackjack");
    if (target && esp_ota_set_boot_partition(target) == ESP_OK) {
#endif
        store_blackjack_theme(theme.felt, theme.back);
        showBlackjackLoading();
        esp_restart();
    }
}
}

BlackjackTheme rollBlackjackTheme() {
#ifdef DUAL_BOOT_PREFERENCES
    boot_preference::initialize();
    if (boot_preference::selection() == boot_preference::Mode::Phoenix) return {1, 2};
#endif
    const auto entropy = platform_entropy125::nativeHooks();
    if (!entropy.acquire(entropy.context)) return {1, 2};
    BlackjackTheme theme{1, 2};
    // Skip the short leading range so every bucket has the same number of inputs.
    constexpr uint32_t threshold = (0u - blackjackThemeBuckets) % blackjackThemeBuckets;
    for (unsigned attempt = 0; attempt < 3; ++attempt) {
        uint32_t sample;
        if (!entropy.fill(entropy.context, reinterpret_cast<uint8_t*>(&sample), sizeof(sample))) break;
        if (sample >= threshold) {
            theme = blackjackThemeForBucket(sample % blackjackThemeBuckets);
            break;
        }
    }
    entropy.release(entropy.context);
    return theme;
}

void launchGame(BlackjackTheme theme) {
    clear_blackjack_theme();
    M5.Display.setBrightness(220);
#ifdef DUAL_BOOT_PREFERENCES
    if (boot_preference::available()) reportLine("DUAL PREFS DBP1\n");
    const auto choice = boot_preference::selection();
    if (choice != boot_preference::Mode::Blackjack) boot_preference::selectBootTarget(choice);
    if (choice == boot_preference::Mode::Phoenix) return;
    if (choice == boot_preference::Mode::Blackjack) startBlackjack(theme);
#endif
    auto* bitmap = static_cast<uint16_t*>(ps_malloc(frameBytes));
    auto* decoder = static_cast<tinfl_decompressor*>(ps_malloc(sizeof(tinfl_decompressor)));
    if (!bitmap || !decoder) {
        free(bitmap);
        free(decoder);
        return;
    }
    bool blackjack = true;
    size_t inputBytes = sizeof(frame);
    size_t outputBytes = frameBytes;
    auto* output = reinterpret_cast<uint8_t*>(bitmap);
    tinfl_init(decoder);
    const auto result = tinfl_decompress(decoder, frame, &inputBytes, output, output,
        &outputBytes, TINFL_FLAG_PARSE_ZLIB_HEADER | TINFL_FLAG_USING_NON_WRAPPING_OUTPUT_BUF);
    if (result != TINFL_STATUS_DONE || outputBytes != frameBytes) {
        free(decoder);
        free(bitmap);
        return;
    }
    apply_blackjack_tile_theme(bitmap, theme.felt, theme.back);
    M5.Display.setSwapBytes(true);
    M5.Display.pushImage(0, 0, 240, 135, bitmap);
    free(decoder);
    free(bitmap);
    const auto drawSelection = [&] {
        const uint16_t left = blackjack ? 0xb7d2 : 0x53b5;
        const uint16_t right = blackjack ? 0xb3c8 : 0xb7d2;
        M5.Display.drawRect(3, 3, 114, 116, left);
        M5.Display.drawRect(4, 4, 112, 114, left);
        M5.Display.drawRect(123, 3, 114, 116, right);
        M5.Display.drawRect(124, 4, 112, 114, right);
    };
    reportSelection(blackjack);
    M5.update();
    while (M5.BtnA.isPressed() || M5.BtnB.isPressed()) {
        delay(10);
        M5.update();
    }
    for (;;) {
        delay(10);
        M5.update();
        const auto debug = debugAction();
        if (M5.BtnB.wasReleased() || debug == Action::Switch) {
            blackjack = !blackjack;
            drawSelection();
            reportSelection(blackjack);
        }
        if (debug == Action::Status) reportSelection(blackjack);
        if (debug == Action::Theme) reportTheme(theme);
        if (!M5.BtnA.wasReleased() && debug != Action::Play) continue;
        if (!blackjack) break;

        startBlackjack(theme);
        M5.Display.fillRect(44, 112, 152, 18, 0x5800);
        M5.Display.setTextColor(0xffff);
        M5.Display.setTextDatum(textdatum_t::middle_center);
        M5.Display.drawString("Blackjack unavailable", 120, 121);
    }
}

void showPhoenixLoading() {
    M5.Display.startWrite();
    M5.Display.fillScreen(0x0923);
    M5.Display.setTextDatum(textdatum_t::middle_center);
    M5.Display.setTextColor(0xff6e);
    M5.Display.drawString("LOADING", 120, 60);
    M5.Display.drawRect(86, 71, 68, 6, 0xe585);
    M5.Display.fillRect(87, 72, 8, 4, 0xff6e);
    M5.Display.endWrite();
    M5.Display.waitDisplay();
    reportPhoenixBootStage(PhoenixBootStage::First);
}

void startPhoenixCoinPreparation() {
    constexpr unsigned coinStackBytes = 4096;
    // Leave room for the existing music worker and FreeRTOS bookkeeping.
    constexpr unsigned internalReserve = 12288;
    if (coinReady || heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT)
            < coinStackBytes + internalReserve) return;
    coinReady = xSemaphoreCreateBinaryStatic(&coinSignal);
    if (xTaskCreatePinnedToCore(prepareCoins, "dual_coins", coinStackBytes, coinReady,
            uxTaskPriorityGet(nullptr), nullptr, 1 - xPortGetCoreID()) != pdPASS) {
        vSemaphoreDelete(coinReady);
        coinReady = nullptr;
    }
}

void finishPhoenixCoinPreparation() {
    if (!coinReady) return;
    xSemaphoreTake(coinReady, portMAX_DELAY);
    vSemaphoreDelete(coinReady);
    coinReady = nullptr;
}

void reportPhoenixBootStage(PhoenixBootStage stage) {
    constexpr const char* stages[] = {"first frame", "assets prepared", "game initialized",
                                      "audio initialized", "effects prepared", "ready"};
    const auto step = size_t(stage);
    bootTimes[step] = micros();
    char message[72];
    std::snprintf(message, sizeof(message), "DUAL PHOENIX %s t_us=%lu\n", stages[step],
                  static_cast<unsigned long>(bootTimes[step]));
    reportLine(message);
}

uint32_t phoenixBootUs(PhoenixBootStage stage) { return bootTimes[size_t(stage)]; }
