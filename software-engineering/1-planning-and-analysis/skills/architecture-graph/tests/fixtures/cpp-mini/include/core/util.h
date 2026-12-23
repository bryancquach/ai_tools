#ifndef CORE_UTIL_H
#define CORE_UTIL_H
#include <memory>
// a commented-out #include "core/ghost.h" must be ignored
#ifndef CORE_CHECK
#define CORE_CHECK(x) do { if (!(x)) throw 1; } while (0)
#endif
namespace core {
constexpr int kLimitValue = 4;
typedef long LegacyCount;
typedef void (*Callback)(int);
enum Mode { MODE_FAST, MODE_SLOW };
struct Widget { int value; };
inline std::shared_ptr<Widget> makeWidget() { return std::make_shared<Widget>(); }
struct Processor {
  void process() { int local = 0; (void)local; }
};
}  // namespace core
#endif
