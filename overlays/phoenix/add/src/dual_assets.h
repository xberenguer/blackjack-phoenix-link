#pragma once
#include <cstddef>

namespace dual_assets {
// Bind stable PSRAM addresses during C++ global initialization. No bytes are
// decoded yet, and callers must not read array contents before prepareAll().
const void* unpack(unsigned index, size_t size);

// Boot-thread operation: call after the first loading frame, before UI/math or
// audio initialization. Idempotent after success; malformed banks abort exactly
// as the original eager loader did. No concurrent first-use initialization.
// Call on the setup task. A saved Phoenix start can begin PCM before display
// initialization, but the game still joins this worker before using the cues.
void startAudioPreparation();
void preparePrimary();
void finishPreparation();
bool allPrepared();

// An array reference preserves the original sizes and access patterns.
template<class Element, size_t Count>
const Element (&array(unsigned index))[Count] {
    return *static_cast<const Element (*)[Count]>(unpack(index, sizeof(Element) * Count));
}
}
