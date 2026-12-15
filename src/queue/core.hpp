#pragma once

#include <cstdint>
#include <map>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace pqrt {

// 命令的候选结果。带事件的响应必须等存储确认且应用成功后才能交付。
struct Decision {
    std::string response;
    std::optional<std::string> event = std::nullopt;
};

class QueueCore {
public:
    // 输入协议字段与处理时刻，生成候选结果。此阶段只读任务表。
    Decision decide(const std::vector<std::string>& fields, std::uint64_t now) const;

    // 实时提交和日志恢复共用同一套事件校验与状态变更规则。
    void apply_event(std::string_view event);

    // 从有效日志构造新实例，恢复完成后使未完成租约失效。
    static QueueCore recover(const std::vector<std::string>& events);

    // 按任务 ID 返回当前可见的查询行，供只读快照使用。
    std::vector<std::string> snapshot(std::uint64_t now) const;

private:
    enum class State { Ready, Leased, Done };

    struct Task {
        std::string id;
        std::string payload;
        State state{State::Ready};
        std::uint64_t generation{0};
        std::string owner;
        std::uint64_t deadline{0};
        std::string done_result;
    };

    std::map<std::string, Task, std::less<>> tasks_;
    static bool is_ready(const Task& task, std::uint64_t now);
    Decision submit(const std::string& id, const std::string& payload) const;
    Decision claim(const std::string& worker, std::uint64_t duration, std::uint64_t now) const;
    Decision complete(const std::string& id, std::uint64_t generation, const std::string& result, std::uint64_t now) const;
    Decision query(const std::string& id, std::uint64_t now) const;
};

} // namespace pqrt
