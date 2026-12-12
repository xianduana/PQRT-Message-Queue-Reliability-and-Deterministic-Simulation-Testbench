#include "protocol.hpp"

#include <array>

namespace pqrt {

// 输入：二进制字节串；输出：Base64 文本。每 3 字节拼成 24 位，再按 6 位索引编码，尾部不足用 '=' 补齐。
std::string b64_encode(std::string_view input) {
    std::string out;
    out.reserve((input.size() + 2) / 3 * 4);
    for (std::size_t i = 0; i < input.size(); i += 3) {
        const auto a = static_cast<unsigned char>(input[i]);
        const auto b = i + 1 < input.size() ? static_cast<unsigned char>(input[i + 1]) : 0;
        const auto c = i + 2 < input.size() ? static_cast<unsigned char>(input[i + 2]) : 0;
        const std::uint32_t n = (static_cast<std::uint32_t>(a) << 16) |
                                (static_cast<std::uint32_t>(b) << 8) | c;
        out.push_back(kBase64[(n >> 18) & 63]);
        out.push_back(kBase64[(n >> 12) & 63]);
        out.push_back(i + 1 < input.size() ? kBase64[(n >> 6) & 63] : '=');
        out.push_back(i + 2 < input.size() ? kBase64[n & 63] : '=');
    }
    return out;
}

// 输入：Base64 文本；输出：解码后的字节串。验证长度、字母表和补位位置后，每 4 字符解出最多 3 字节。
std::string b64_decode(std::string_view input) {
    if (input.size() % 4 != 0) throw Error("invalid base64 length");
    std::array<int, 256> values{};
    values.fill(-1);
    for (std::size_t i = 0; i < kBase64.size(); ++i)
        values[static_cast<unsigned char>(kBase64[i])] = static_cast<int>(i);
    std::string out;
    out.reserve(input.size() / 4 * 3);
    for (std::size_t i = 0; i < input.size(); i += 4) {
        const bool last = i + 4 == input.size();
        const int a = values[static_cast<unsigned char>(input[i])];
        const int b = values[static_cast<unsigned char>(input[i + 1])];
        const int c = input[i + 2] == '=' ? 0 : values[static_cast<unsigned char>(input[i + 2])];
        const int d = input[i + 3] == '=' ? 0 : values[static_cast<unsigned char>(input[i + 3])];
        if (a < 0 || b < 0 || c < 0 || d < 0 || (!last && (input[i + 2] == '=' || input[i + 3] == '=')) ||
            (input[i + 2] == '=' && input[i + 3] != '=')) throw Error("invalid base64 data");
        const std::uint32_t n = (static_cast<std::uint32_t>(a) << 18) |
                                (static_cast<std::uint32_t>(b) << 12) |
                                (static_cast<std::uint32_t>(c) << 6) | static_cast<std::uint32_t>(d);
        out.push_back(static_cast<char>((n >> 16) & 0xff));
        if (input[i + 2] != '=') out.push_back(static_cast<char>((n >> 8) & 0xff));
        if (input[i + 3] != '=') out.push_back(static_cast<char>(n & 0xff));
    }
    return out;
}

// 输入：Base64 字段和解码后字节上限；输出：解码值。先按编码长度预检查，再解码确认真实长度。
std::string decode_limited(std::string_view input, std::size_t max_bytes) {
    if (input.size() > ((max_bytes + 2) / 3) * 4) throw Error("encoded field exceeds limit");
    auto value = b64_decode(input);
    if (value.size() > max_bytes) throw Error("decoded field exceeds limit");
    return value;
}

// 输入：UTF-8 路径文本；输出：filesystem::path，按 char8_t 字符串构造，避免依赖系统代码页。
std::filesystem::path path_from_utf8(std::string_view value) {
    return std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(value.data()), value.size()));
}

// 输入：任意字节串；输出：是否是合法 UTF-8。检查续字节、截断、过长编码、代理区和 Unicode 最大码点。
bool valid_utf8(std::string_view s) {
    std::size_t i = 0;
    while (i < s.size()) {
        const auto c = static_cast<unsigned char>(s[i]);
        if (c <= 0x7f) { ++i; continue; }
        const std::size_t count = c >= 0xc2 && c <= 0xdf ? 2 : c >= 0xe0 && c <= 0xef ? 3 : c >= 0xf0 && c <= 0xf4 ? 4 : 0;
        if (count == 0 || i + count > s.size()) return false;
        for (std::size_t j = 1; j < count; ++j)
            if ((static_cast<unsigned char>(s[i + j]) & 0xc0) != 0x80) return false;
        const auto c1 = static_cast<unsigned char>(s[i + 1]);
        if ((c == 0xe0 && c1 < 0xa0) || (c == 0xed && c1 >= 0xa0) ||
            (c == 0xf0 && c1 < 0x90) || (c == 0xf4 && c1 >= 0x90)) return false;
        i += count;
    }
    return true;
}

// 输入：日志事件字节串；输出：CRC-32/IEEE 校验值，使用反射多项式 0xEDB88320。
std::uint32_t crc32(std::string_view s) {
    std::uint32_t crc = 0xffffffffU;
    for (unsigned char c : s) {
        crc ^= c;
        for (int k = 0; k < 8; ++k) crc = (crc >> 1) ^ (0xedb88320U & (0U - (crc & 1U)));
    }
    return ~crc;
}

// 输入：制表符分隔的文本；输出：字段数组并保留空字段。用于解析请求和日志事件。
std::vector<std::string> split(std::string_view line) {
    std::vector<std::string> out;
    std::size_t start = 0;
    while (start <= line.size()) {
        auto end = line.find('\t', start);
        if (end == std::string_view::npos) end = line.size();
        out.emplace_back(line.substr(start, end - start));
        if (end == line.size()) break;
        start = end + 1;
    }
    return out;
}

// 输入：事件类型和字段列表；输出：用制表符连接的事件文本，不带日志二进制帧头。
std::string make_event(char kind, std::initializer_list<std::string> fields) {
    std::string out(1, kind);
    for (const auto& field : fields) { out.push_back('\t'); out += field; }
    return out;
}

} // namespace pqrt
