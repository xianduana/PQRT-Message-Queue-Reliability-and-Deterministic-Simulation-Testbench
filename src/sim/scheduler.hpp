#pragma once

#include "queue/backends.hpp"
#include <map>
#include <optional>

namespace pqrt::sim {

// 时间只由调度器推进，外部不能越过尚未执行的事件。
class Timeline final : public Scheduler {
public:
    using Tick = std::uint64_t;
    struct Event {
        std::string kind;
        Id attempt;
        Action action;
        Id parent;
    };

    Tick now() const { return now_; }
    Id cursor() const { return cursor_; }
    Id at(Tick time, std::string kind, Id attempt, Action action);
    Id schedule(Action action) override;
    void cancel(Id id) override;
    std::vector<Id> ready() const override;
    void execute(Id id) override;

    // 返回下一个候选时刻的事件。仅查看，不推进时钟。
    std::vector<Id> candidates() const;
    Id first() const;
    const Event& event(Id id) const;
    Tick due(Id id) const;
    bool empty() const { return events_.empty(); }
    void advance_to(Tick target);

private:
    using Key = std::pair<Tick, Id>;
    std::map<Key, Event> events_;
    std::map<Id, Tick> times_;
    Tick now_{0};
    Id cursor_{0};
    Id next_{1};
    Id current_{0};
};

} // namespace pqrt::sim
