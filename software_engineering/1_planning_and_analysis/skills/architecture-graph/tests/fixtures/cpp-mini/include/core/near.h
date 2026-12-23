#pragma once
#include "regions.h"
// includes regions.h, so a same-named local does not hide the edge (only its use counts)
namespace core {
inline int nearValue() { int max_pos = 2; return max_pos; }
}
