#pragma once

#include <charconv>
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <initializer_list>
#include <string>
#include <string_view>
#include <system_error>
#include <vector>

#include "errors.hpp"

namespace pqrt {

inline constexpr std::size_t kMaxIdBytes = 128;
inline constexpr std::size_t kMaxDataBytes = 64 * 1024;
inline constexpr std::string_view kBase64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

std::string b64_encode(std::string_view input);
std::string b64_decode(std::string_view input);
std::string decode_limited(std::string_view input, std::size_t max_bytes);
std::filesystem::path path_from_utf8(std::string_view value);
bool valid_utf8(std::string_view value);
std::uint32_t crc32(std::string_view value);
std::vector<std::string> split(std::string_view line);
std::string make_event(char kind, std::initializer_list<std::string> fields);

// 输入：完整的十进制整数文本；输出：转换后的 T。拒绝空串、尾随字符和溢出。
template <typename T>
T parse_int(std::string_view value) {
    T parsed{};
    const auto [ptr, ec] = std::from_chars(value.data(), value.data() + value.size(), parsed);
    if (ec != std::errc{} || ptr != value.data() + value.size())
        throw Error("invalid integer");
    return parsed;
}

} // namespace pqrt
