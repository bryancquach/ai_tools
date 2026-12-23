#pragma once
#include <vector>
namespace core {
constexpr int max_pos = 100;
constexpr bool reverse_key = false;
constexpr int max_len = 8;
enum Kind { Region, Variant };
inline int regionCount() { return 3; }
inline const std::vector<int> known_limits = {1, 2, 3};
constexpr int braced_limit{7};
}
