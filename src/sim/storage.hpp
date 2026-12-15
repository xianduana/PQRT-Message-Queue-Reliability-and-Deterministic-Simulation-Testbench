#pragma once

#include <cstdint>
#include <map>
#include <ostream>
#include <string>
#include <string_view>
#include <vector>

namespace pqrt::sim {

// 每个 Broker 串行写入，任一时刻最多有一帧尚未确认。
class SimStorage {
public:
    using Id = std::uint64_t;
    enum class Result { Ok, Crash, SyncError };

    void configure(Id attempt, const std::string& action);
    Result append(Id attempt, std::string_view event);
    Result sync(Id attempt);
    void crash();
    void corrupt(std::size_t record);
    std::vector<std::string> recover();
    std::size_t confirmed_count() const { return confirmed_count_; }
    void inspect(std::ostream& output) const;
    // 顺序与 STORAGE 相同，帧内用逗号分隔四个字节边界。
    void write_offsets(std::ostream& output, char separator) const;
    bool report(std::ostream& output) const;

private:
    struct Rule {
        std::string action;
        bool hit{false};
    };
    std::map<Id, Rule> rules_;
    std::string bytes_;
    std::size_t retained_{0};
    std::size_t confirmed_{0};
    std::size_t confirmed_count_{0};
    std::size_t record_count_{0};
    std::size_t last_truncated_{0};
};

} // namespace pqrt::sim
