#pragma once
#include "core/util.h"
#include "core/unused_target.h"
#include "core/member.h"
namespace app {
inline void execute() {}
inline int otherValue() { core::Widget w{1}; return w.value; }
inline void runIt(core::Runner& r) { r.execute(); }
}
