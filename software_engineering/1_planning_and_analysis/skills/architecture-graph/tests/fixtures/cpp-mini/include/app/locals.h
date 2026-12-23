#pragma once
// does not include core/regions.h: every name below that regions.h defines is a local,
// except regionCount(), which is a real missing include
namespace app {
inline int localsOnly(int max_len) {
  auto max_pos = max_len * 2;
  bool a = false, reverse_key = true;
  enum class Group { Other, Region };
  Group g = Group::Region;
  (void)a; (void)g;
  return reverse_key ? max_pos : regionCount();
}
}
