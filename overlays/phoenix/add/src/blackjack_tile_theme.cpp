#include "blackjack_tile_theme.h"

#include <algorithm>

namespace {

constexpr int screenWidth = 240;

struct TileColors {
    uint16_t felt;
    uint16_t title;
    uint16_t ink;
    uint16_t divider;
};

#include "blackjack_tile_art.inc"

uint16_t rgb565(int r, int g, int b) {
    return (r >> 3) << 11 | (g >> 2) << 5 | (b >> 3);
}

uint16_t backColor(uint16_t color, uint8_t back) {
    if (back == 0) return color;
    const int r = (color >> 11) * 255 / 31;
    const int g = ((color >> 5) & 63) * 255 / 63;
    const int b = (color & 31) * 255 / 31;
    const int hi = std::max(r, std::max(g, b));
    const int lo = std::min(r, std::min(g, b));
    const int chroma = hi - lo;
    if (chroma * 100 < hi * 16) return color;

    switch (back) {
    case 1: return rgb565(hi, lo, lo);
    case 2: return rgb565(lo, lo + chroma / 4, hi);
    case 3: {
        const int grey = ((54 * r + 183 * g + 19 * b) * 3 / 1024) & 255;
        return rgb565(grey, grey, grey);
    }
    default: {
        if (lo >= 190) return color;
        const int highlight = std::clamp(lo - 88, 0, 100);
        const int shade = std::max(88 - lo, 0) / 2;
        return rgb565(185 + 70 * highlight / 100 - shade,
                      33 + 209 * highlight / 100 - shade / 2,
                      189 + 33 * highlight / 100 - shade);
    }
    }
}

uint16_t blend565(uint16_t dest, uint16_t source, unsigned alpha) {
    if (alpha == 255) return source;
    if (alpha == 0) return dest;
    const unsigned remaining = 255 - alpha;
    const unsigned r = ((source >> 11) * alpha + (dest >> 11) * remaining + 127) / 255;
    const unsigned g = (((source >> 5) & 63) * alpha + ((dest >> 5) & 63) * remaining + 127) / 255;
    const unsigned b = ((source & 31) * alpha + (dest & 31) * remaining + 127) / 255;
    return r << 11 | g << 5 | b;
}

void drawAce(uint16_t* bitmap) {
    const uint8_t* data = acePackets;
    for (int pixel = 0; pixel < cardWidth * cardHeight;) {
        const uint8_t control = *data++;
        const bool repeat = (control & 0x80) != 0;
        const int count = (control & 0x7f) + 1;
        for (int i = 0; i < count; ++i, ++pixel) {
            const uint8_t* sample = data + (repeat ? 0 : 3 * i);
            const uint16_t color = sample[0] | (uint16_t(sample[1]) << 8);
            const int y = aceY + pixel / cardWidth;
            const int x = aceX + pixel % cardWidth;
            uint16_t& dest = bitmap[screenWidth * y + x];
            dest = blend565(dest, color, sample[2]);
        }
        data += repeat ? 3 : 3 * count;
    }
}

void drawTitle(uint16_t* bitmap, const TileColors& colors) {
    std::fill_n(bitmap + 98 * screenWidth + 5, 110, colors.divider);
    for (int y = 99; y < 117; ++y) {
        for (int x = 5; x < 115; ++x) {
            uint16_t& pixel = bitmap[y * screenWidth + x];
            // The original glyph blends green 8 (strip) through 59 (ink).
            const int alpha = std::clamp((((pixel >> 5) & 63) - 8) * 5, 0, 255);
            pixel = blend565(colors.title, colors.ink, alpha);
        }
    }
}
} // namespace

void apply_blackjack_tile_theme(uint16_t* bitmap, uint8_t felt, uint8_t back) {
    if (felt > 4 || back > 4) return;
    const TileColors& colors = tileColors[felt];

    // Both cards, including the default blue roll, use the gameplay sprite bank.
    for (int y = 5; y < 98; ++y) {
        std::fill_n(bitmap + screenWidth * y + 5, 110, colors.felt);
    }

    uint16_t tinted[sizeof(backAlpha)];
    for (unsigned i = 1; i < sizeof(backAlpha); ++i) {
        tinted[i] = backColor(backColors[i], back);
    }
    const uint8_t* indices = backIndices;
    for (int pixel = 0; pixel < cardWidth * cardHeight;) {
        const unsigned index = *indices++;
        if (index == 0) {
            pixel += *indices++;
            continue;
        }
        const int y = backY + pixel / cardWidth;
        const int x = backX + pixel % cardWidth;
        uint16_t& dest = bitmap[screenWidth * y + x];
        dest = blend565(dest, tinted[index], backAlpha[index]);
        ++pixel;
    }

    drawAce(bitmap);
    if (felt != 1) drawTitle(bitmap, colors);
}
