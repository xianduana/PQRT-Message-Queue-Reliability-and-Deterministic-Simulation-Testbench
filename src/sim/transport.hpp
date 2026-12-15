#pragma once

#include "scheduler.hpp"

#include <ostream>
#include <string>
#include <vector>

namespace pqrt::sim {

// 传输层只控制投递。客户端等待与 Broker 处理仍由各自的回调维护。
class SimTransport {
public:
    using Id = Scheduler::Id;
    using Tick = Timeline::Tick;
    enum class Direction { Request, Response };

    SimTransport(Timeline& timeline, std::ostream& output, std::string& outcome)
        : timeline_(timeline), output_(output), outcome_(outcome) {}
    void configure(const std::vector<std::string>& fields);
    void route(Direction direction, Id attempt, Scheduler::Action deliver);
    void report(bool complete) const;

private:
    struct Rule {
        std::string name;
        Direction direction;
        Id attempt;
        Id occurrence;
        std::string action;
        Tick delay;
        bool required;
        std::string status{"PENDING"};
    };

    Timeline& timeline_;
    std::ostream& output_;
    std::string& outcome_;
    std::vector<Rule> rules_;
    std::map<std::pair<Direction, Id>, Id> counts_;
};

} // namespace pqrt::sim
