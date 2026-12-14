#pragma once

#include "backends.hpp"

#include <iosfwd>
#include <map>

namespace pqrt {

class LogicalClock final : public Clock {
public:
    std::uint64_t now() const override { return time_; }
    bool advance(std::uint64_t delta) override;

private:
    std::uint64_t time_{0};
};

// 真实命令到达即就绪，按注册顺序返回稳定的句柄。
class SerialScheduler final : public Scheduler {
public:
    Id schedule(Action action) override;
    void cancel(Id id) override;
    std::vector<Id> ready() const override;
    void execute(Id id) override;

private:
    Id next_{1};
    std::map<Id, Action> actions_;
};

class StreamTransport final : public Transport {
public:
    StreamTransport(std::istream& input, std::ostream& output) : input_(input), output_(output) {}
    bool receive(std::string& line) override;
    void send(std::string_view response) override;

private:
    std::istream& input_;
    std::ostream& output_;
};

int serve(Clock& clock, Scheduler& scheduler, Transport& transport, EventStore& store);

} // namespace pqrt
