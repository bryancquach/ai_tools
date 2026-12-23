#include "app/feature.h"
#include "app/other.h"
#include "core/gadget.h"
#include "core/up.h"
static const char* kText = R"x(
#include "core/missing.h"
)x";
int main() {
  core::Widget w = *core::makeWidget();
  execute();
  int h = core::unusedHelper();  // reached only through app/other.h
  core::Gadget g; g.polish();
  std::Widget* nope = nullptr;  // foreign namespace: not a use of core::Widget
  return app::featureMode(nullptr) + core::upward() + w.value;
}
