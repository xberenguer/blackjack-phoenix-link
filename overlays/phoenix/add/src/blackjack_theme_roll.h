#pragma once

#include <stdint.h>

struct BlackjackTheme {
    uint8_t felt;
    uint8_t back;
};

constexpr uint32_t blackjackThemeBuckets = 6000;

// One draw divides each tier evenly without rounding fractional percentages.
constexpr BlackjackTheme blackjackThemeForBucket(uint32_t bucket) {
    constexpr BlackjackTheme featured[] = {{0, 3}, {3, 1}, {2, 0}};
    constexpr BlackjackTheme other[] = {
        {0, 0}, {0, 1}, {0, 2}, {1, 0}, {1, 1}, {1, 3},
        {2, 1}, {2, 2}, {2, 3}, {3, 0}, {3, 2}, {3, 3},
    };
    if (bucket < 4500) return {1, 2};
    if (bucket < 5760) return featured[(bucket - 4500) / 420];
    if (bucket < 5976) return other[(bucket - 5760) / 18];
    return {4, 4};
}
