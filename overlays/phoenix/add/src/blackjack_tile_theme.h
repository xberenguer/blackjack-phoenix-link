#pragma once

#include <stdint.h>

// Apply a palette to the original 240×135 launcher framebuffer in place.
void apply_blackjack_tile_theme(uint16_t* bitmap, uint8_t felt, uint8_t back);
