#pragma once

#include "queue/core.hpp"
#include "scheduler.hpp"
#include "transport.hpp"
#include "storage.hpp"
#include <deque>
#include <ostream>

namespace pqrt::sim {

// 一次隔离运行。全局时间和已同步日志在 Broker 重启时保留。
class Broker {
public:
    using Id = Scheduler::Id;
    using Tick = Timeline::Tick;
    explicit Broker(std::ostream& output) : transport_(timeline_, output, outcome_), output_(output) {}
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
    enum class State { Serving, Busy, Down, Recovering, RecoveryError };
    State state_{State::Serving};
    bool observe_{false};
    const char* state_name() const;
    void snapshot(Id parent) const;
    Id epoch_{1};
    Tick started_{0};
    Id next_attempt_{1};
    Timeline timeline_;
    std::string outcome_;
    SimTransport transport_;
    Tick response_delay_{0};
    QueueCore core_;
    std::deque<Request> inbox_;
    SimStorage storage_;
    std::map<Id, Id> timers_;
    std::ostream& output_;

    void enqueue(Tick time, std::vector<std::string> fields, Tick timeout);
    void deliver(Request request);
    void process_next();
    void phase(const Request& request, std::string name, Scheduler::Action action);
    void respond(const Request& request, std::string response);
    void send_response(Id id, const std::string& response);
    void receive(Id attempt, const std::string& response);
    void crash();
    void restart();
    void step(Id id);
};

int run_simulation();

} // namespace pqrt::sim
