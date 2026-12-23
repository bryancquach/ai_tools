#pragma once
#ifndef CORE_CHECK
#define CORE_CHECK(x) ((void)(x))
#endif
inline int checkTwice(int v) { CORE_CHECK(v); return v; }
