#pragma once

#include "queue/core.hpp"
#include "scheduler.hpp"
#include <deque>
#include <ostream>

namespace pqrt::sim {

// 一次隔离运行。全局时间和已同步日志在 Broker 重启时保留。
class Broker {
public:
    using Id = Scheduler::Id;
    using Tick = Timeline::Tick;
    explicit Broker(std::ostream& output) : output_(output) {}
    Broker(const Broker&) = delete;
    Broker& operator=(const Broker&) = delete;

    // 输入制表符分隔的控制命令。输出事件轨迹及控制结果。
    void control(const std::vector<std::string>& fields);

private:
    struct Request {
        Id attempt;
        Id epoch;
        std::vector<std::string> fields;
    };
    enum class State { Serving, Busy, Down, Recovering };
    State state_{State::Serving};
    Id epoch_{1};
    Tick started_{0};
    Id next_attempt_{1};
    Timeline timeline_;
    QueueCore core_;
    std::deque<Request> inbox_;
    std::vector<std::string> durable_;
    std::map<Id, Id> timers_;
    std::ostream& output_;
    std::string outcome_;

    void enqueue(Tick time, std::vector<std::string> fields, Tick timeout);
    void deliver(Request request);
    void process_next();
    void phase(const Request& request, std::string name, Scheduler::Action action);
    void respond(const Request& request, std::string response);
    void crash();
    void restart();
    void step(Id id);
};

int run_simulation();

} // namespace pqrt::sim
