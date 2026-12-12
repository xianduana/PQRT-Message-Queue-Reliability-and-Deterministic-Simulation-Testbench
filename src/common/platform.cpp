#include "platform.hpp"

#include "errors.hpp"

#ifdef _WIN32
#define NOMINMAX
#include <Windows.h>

namespace pqrt {

// 输入：UTF-16 字符串；输出：UTF-8 字节串。先查询缓冲区长度，再执行转换，转换失败抛 Error。
std::string wide_to_utf8(std::wstring_view value) {
    if (value.empty()) return {};
    const int count = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, value.data(), static_cast<int>(value.size()), nullptr, 0, nullptr, nullptr);
    if (count <= 0) throw Error("invalid command line text");
    std::string out(static_cast<std::size_t>(count), '\0');
    if (WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, value.data(), static_cast<int>(value.size()), out.data(), count, nullptr, nullptr) <= 0)
        throw Error("command line conversion failed");
    return out;
}

} // namespace pqrt
#endif
