#pragma once

#include <cstdint>
#include <functional>
#include <string>
#include <string_view>
#include <vector>

namespace pqrt {

struct Clock {
    virtual ~Clock() = default;
    virtual std::uint64_t now() const = 0;
    virtual bool advance(std::uint64_t delta) = 0;
};

struct Scheduler {
    using Id = std::uint64_t;
    using Action = std::function<void()>;
    virtual ~Scheduler() = default;
    virtual Id schedule(Action action) = 0;
    virtual void cancel(Id id) = 0;
    virtual std::vector<Id> ready() const = 0;
    virtual void execute(Id id) = 0;
};

struct Transport {
    virtual ~Transport() = default;
    virtual bool receive(std::string& line) = 0;
    virtual void send(std::string_view response) = 0;
};

struct EventStore {
    virtual ~EventStore() = default;
    virtual std::vector<std::string> read_events() = 0;
    // 返回时事件必须已经持久确认。无法确认时抛出 StorageUncertain。
    virtual void append(std::string_view event) = 0;
};

} // namespace pqrt
