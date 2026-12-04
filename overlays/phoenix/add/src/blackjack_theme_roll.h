#pragma once

#include <stdint.h>

struct BlackjackTheme {
    uint8_t felt;
    uint8_t back;
};

constexpr uint32_t blackjackThemeBuckets = 6000;
// Diagnostic only: no successful weighted draw can produce this pair.
constexpr BlackjackTheme blackjackThemeEntropyFailure{2, 4};

constexpr bool validBlackjackTheme(uint8_t felt, uint8_t back) {
    return (felt < 4 && back < 4) || (felt == 4 && back == 4) ||
           (felt == blackjackThemeEntropyFailure.felt && back == blackjackThemeEntropyFailure.back);
}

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

template <typename Hooks>
BlackjackTheme blackjackThemeFromEntropy(const Hooks& entropy) {
    if (!entropy.acquire(entropy.context)) return blackjackThemeEntropyFailure;
    BlackjackTheme theme = blackjackThemeEntropyFailure;
    // Reject the short leading range to keep all accepted buckets equally likely.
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
