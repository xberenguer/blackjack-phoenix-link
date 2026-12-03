#pragma once
#include <cstddef>

namespace dual_assets {
const void* unpack(unsigned index, size_t size);

// An array reference preserves the original sizes and access patterns.
template<class Element, size_t Count>
const Element (&array(unsigned index))[Count] {
    return *static_cast<const Element (*)[Count]>(unpack(index, sizeof(Element) * Count));
}
}
