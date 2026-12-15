#include "scheduler.hpp"
#include "common/errors.hpp"

namespace pqrt::sim {

// 时间为第一排序键，注册序号为第二排序键。同刻事件默认按注册顺序执行。
Scheduler::Id Timeline::at(Tick time, std::string kind, Id attempt, Action action) {
    if (time < now_ || !action || next_ == 0) throw Error("invalid event");
    const auto id = next_++;
    events_.emplace(Key{time, id}, Event{std::move(kind), attempt, std::move(action), current_});
    times_.emplace(id, time);
    return id;
}

Scheduler::Id Timeline::schedule(Action action) {
    return at(now_, "ACTION", 0, std::move(action));
}

// 取消定时器时同时清除两个索引，重复取消无副作用。
void Timeline::cancel(Id id) {
    auto it = times_.find(id);
    if (it == times_.end()) return;
    events_.erase({it->second, id});
    times_.erase(it);
}

Timeline::Tick Timeline::due(Id id) const {
    auto it = times_.find(id);
    if (it == times_.end()) throw Error("unknown event");
    return it->second;
}

const Timeline::Event& Timeline::event(Id id) const {
    return events_.at({due(id), id});
}

// 默认调度只取首项，避免同刻大量事件时重复构造候选列表。
Scheduler::Id Timeline::first() const {
    if (empty()) throw Error("no events");
    return events_.begin()->first.second;
}

// 返回最早时间片内所有可选事件，保持稳定顺序。
std::vector<Scheduler::Id> Timeline::candidates() const {
    std::vector<Id> ids;
    for (const auto& entry : events_) {
        if (entry.first.first != events_.begin()->first.first) break;
        ids.push_back(entry.first.second);
    }
    return ids;
}

std::vector<Scheduler::Id> Timeline::ready() const {
    if (empty() || events_.begin()->first.first != now_) return {};
    return candidates();
}

// 拒绝倒退和跳过更早的事件。失败时不改变游标与时间。
void Timeline::advance_to(Tick target) {
    if (target < now_ || (!empty() && target > events_.begin()->first.first))
        throw Error("invalid time jump");
    now_ = target;
}

// 单步允许跳到最早时间片，先摘除当前事件再派生后继。
void Timeline::execute(Id id) {
    const auto time = due(id);
    advance_to(time);
    auto node = events_.extract({time, id});
    times_.erase(id);
    ++cursor_;
    // 外部命令注册的事件没有父事件。回调内派生的事件记录当前注册号。
    current_ = id;
    try {
        node.mapped().action();
    } catch (...) {
        current_ = 0;
        throw;
    }
    current_ = 0;
}

} // namespace pqrt::sim
