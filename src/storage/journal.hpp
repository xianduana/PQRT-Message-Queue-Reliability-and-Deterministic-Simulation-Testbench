#pragma once

#include "../queue/backends.hpp"

#include <cstdint>
#include <filesystem>
#include <string>
#include <string_view>
#include <vector>

namespace pqrt::storage {

// 负责日志二进制帧、追加同步、尾部残缺修复和测试故障钩子；不解释业务事件含义。
class Journal final : public EventStore {
public:
    // 输入：日志路径和可选故障阶段/操作；输出：可供队列写入及恢复的日志对象。
    Journal(std::filesystem::path path, std::string crash_at = {}, std::string crash_on = {});

    // 输入：一条完整业务事件文本；输出：无。写入带长度和 CRC32 的帧，并刷新到平台同步边界。
    void append(std::string_view event) override;

    // 输入：无；输出：按日志顺序校验后的事件列表。尾部不完整数据会被截断，长度/校验损坏会抛异常。
    std::vector<std::string> read_events() override;

private:
    std::filesystem::path path_;
    std::string crash_at_;
    std::string crash_on_;

    // 输入：故障阶段和事件类型；输出：无。配置匹配时立即退出进程，用于稳定复现指定写入窗口。
    void crash_if(std::string_view stage, char event_kind) const;
};

} // namespace pqrt::storage
