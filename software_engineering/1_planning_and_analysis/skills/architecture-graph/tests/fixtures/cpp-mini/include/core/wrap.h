#pragma once
#include <streambuf>
namespace core {
struct Plain {};
template <class TBase> struct Wrapped : public TBase {};
struct LogBuffer : public std::streambuf {};
struct Derived : public Plain {};
}
