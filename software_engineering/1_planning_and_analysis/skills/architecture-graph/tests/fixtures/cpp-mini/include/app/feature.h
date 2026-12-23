#pragma once
#include "core/util.h"
#include "core/cycle_a.h"
namespace app {
struct FeatureThing { int size = core::kLimitValue; };
inline core::Mode featureMode(core::CycleA* a) { CORE_CHECK(a); core::LegacyCount n = 0; (void)n; return core::MODE_FAST; }
}
