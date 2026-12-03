#pragma once

#include <cstdint>

namespace boot_preference {
enum class Mode : uint8_t { Selector = 0, Blackjack = 1, Phoenix = 2 };
void initialize();
bool available();
Mode selection();
bool setSelection(Mode mode);
bool selectBootTarget(Mode mode);
}
