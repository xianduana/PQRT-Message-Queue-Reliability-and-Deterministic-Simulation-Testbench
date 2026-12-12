#pragma once

#include <string>
#include <string_view>

namespace pqrt {

#ifdef _WIN32
// 输入：Windows UTF-16 命令行参数；输出：UTF-8 字节串，非法字符时抛 Error。
std::string wide_to_utf8(std::wstring_view value);
#endif

} // namespace pqrt
