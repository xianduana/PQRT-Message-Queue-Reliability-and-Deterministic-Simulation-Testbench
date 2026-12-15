#include "frames.hpp"
#include "../common/protocol.hpp"

#include <utility>

namespace pqrt::storage {

constexpr std::uint32_t kMaxRecordBytes = 2 * 1024 * 1024;

// 真实文件与仿真内存共用相同的长度、CRC32 和事件编码。
std::string encode_frame(std::string_view event) {
    if (event.empty() || event.size() > kMaxRecordBytes) throw StorageUncertain("record exceeds maximum size");
    std::string frame;
    const auto length = static_cast<std::uint32_t>(event.size());
    const auto checksum = crc32(event);
    for (int i = 0; i < 4; ++i) frame.push_back(static_cast<char>((length >> (i * 8)) & 0xff));
    for (int i = 0; i < 4; ++i) frame.push_back(static_cast<char>((checksum >> (i * 8)) & 0xff));
    frame.append(event);
    return frame;
}

// 仅返回完整且有效的前缀。残尾由调用方截断，完整坏帧必须报错。
DecodedLog decode_frames(std::string_view bytes) {
    std::vector<std::string> events;
    std::size_t offset = 0;
    while (offset < bytes.size()) {
        const auto remaining = bytes.size() - offset;
        if (remaining < 8) break;
        // 输入：帧内偏移；输出：该位置的 4 字节小端整数，用于解出记录长度或校验值。
        auto read32 = [&](std::size_t pos) {
            std::uint32_t value = 0;
            for (int i = 0; i < 4; ++i)
                value |= static_cast<std::uint32_t>(static_cast<unsigned char>(bytes[pos + i])) << (i * 8);
            return value;
        };
        const auto length = read32(offset);
        const auto checksum = read32(offset + 4);
        if (length == 0 || length > kMaxRecordBytes) throw Error("RECOVERY_ERROR: invalid record length at offset " + std::to_string(offset));
        if (remaining - 8 < length) break;
        const std::string_view event(bytes.data() + offset + 8, length);
        if (crc32(event) != checksum) throw Error("RECOVERY_ERROR: checksum mismatch at offset " + std::to_string(offset));
        events.emplace_back(event);
        offset += 8 + length;
    }
    return {std::move(events), offset};
}

} // namespace pqrt::storage
