#include <pybind11/pybind11.h>
#include "mix/engine.h"

PYBIND11_MODULE(_native, m) {
    m.def("compute", &compute);
}
