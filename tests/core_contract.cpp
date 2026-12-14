#include "queue/core.hpp"
#include "queue/runtime.hpp"
#include "common/protocol.hpp"

#include <iostream>
#include <limits>
#include <sstream>
#include <stdexcept>

using namespace pqrt;

// Release 构建也必须执行检查，失败时报告具体契约。
void require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

// 模拟首次持久化失败，检查进程服务不会提前发送成功或继续消费输入。
struct FailingStore final : EventStore {
    std::vector<std::string> read_events() override { return {}; }
    void append(std::string_view) override { throw StorageUncertain("simulated sync error"); }
};

void check_backends() {
    LogicalClock clock;
    constexpr auto limit = std::numeric_limits<std::uint64_t>::max();
    require(clock.advance(limit) && !clock.advance(1) && clock.now() == limit, "clock overflow");
    SerialScheduler scheduler;
    int calls = 0;
    const auto first = scheduler.schedule([&] { ++calls; });
    const auto second = scheduler.schedule([&] { ++calls; });
    require(scheduler.ready() == std::vector<Scheduler::Id>{first, second}, "ready order");
    scheduler.cancel(first);
    scheduler.cancel(first);
    scheduler.execute(second);
    require(calls == 1 && scheduler.ready().empty(), "cancel or execute");

    std::istringstream input("SUBMIT\tQQ==\teA==\nQUERY\tQQ==\n");
    std::ostringstream output;
    StreamTransport transport(input, output);
    FailingStore store;
    require(serve(clock, scheduler, transport, store) == 74, "storage failure exit");
    require(output.str() == "OUTCOME_UNKNOWN\n" && input.peek() == 'Q', "fail-stop response");
}

int main() try {
    check_backends();
    QueueCore queue;
    const auto id = b64_encode("A");
    const auto worker = b64_encode("worker");
    const auto data = b64_encode("payload");
    const std::vector<std::string> query{"QUERY", id};
    const std::vector<std::string> submit{"SUBMIT", id, data};
    const std::vector<std::string> claim{"CLAIM", worker, "2"};
    const std::vector<std::string> complete{"COMPLETE", id, "1", data};

    require(queue.decide(claim, 0).response == "NO_READY_TASK", "empty claim");
    const auto created = queue.decide(submit, 0);
    require(created.event && created.response == "CREATED\t" + id, "submit candidate");
    require(queue.decide(submit, 0).event == created.event, "repeatable candidate");
    require(queue.decide(query, 0).response == "NOT_FOUND", "uncommitted submit visible");
    queue.apply_event(*created.event);
    const auto conflict = queue.decide({"SUBMIT", id, ""}, 0);
    require(!conflict.event && conflict.response == "CONFLICT", "submit conflict");
    const auto leased = queue.decide(claim, 0);
    require(leased.event && queue.decide(query, 0).response.starts_with("FOUND\tREADY\t"), "claim isolation");
    queue.apply_event(*leased.event);
    require(queue.decide(complete, 2).response == "STALE_LEASE", "deadline equality");

    // 用独立的恢复实例检查租约失效和代次延续。
    auto recovered = QueueCore::recover({*created.event, *leased.event});
    require(recovered.decide(complete, 0).response == "STALE_LEASE", "restart fencing");
    require(recovered.decide(claim, 0).response == "CLAIMED\t" + id + "\t" + data + "\t2\t2\t" + worker,
            "recovered generation");

    const auto done = queue.decide(complete, 1);
    require(done.event && queue.decide(query, 1).response.starts_with("FOUND\tLEASED\t"), "complete isolation");
    queue.apply_event(*done.event);
    const auto other = queue.decide({"COMPLETE", id, "1", ""}, 1);
    require(!other.event && other.response == "CONFLICT", "result conflict");
    require(queue.decide(complete, 1).response == "DUPLICATE", "original result lost");
    auto replay = QueueCore::recover({*created.event, *leased.event, *done.event});
    require(replay.decide(query, 0).response == queue.decide(query, 1).response, "replay mismatch");
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
