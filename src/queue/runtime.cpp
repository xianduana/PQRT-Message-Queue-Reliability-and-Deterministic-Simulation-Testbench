#include "runtime.hpp"
#include "core.hpp"
#include "../common/protocol.hpp"

#include <istream>
#include <limits>
#include <ostream>
#include <utility>

namespace pqrt {

// 输入增量，溢出时返回 false 并保留原时间。
bool LogicalClock::advance(std::uint64_t delta) {
    if (delta > std::numeric_limits<std::uint64_t>::max() - time_) return false;
    time_ += delta;
    return true;
}

// 注册一个可执行动作。句柄在调度器生命周期内不重复。
Scheduler::Id SerialScheduler::schedule(Action action) {
    if (!action || next_ == 0) throw Error("invalid scheduler action or exhausted IDs");
    const Id id = next_++;
    actions_.emplace(id, std::move(action));
    return id;
}

// 取消尚未执行的动作，重复调用无副作用。
void SerialScheduler::cancel(Id id) { actions_.erase(id); }

// 返回当前就绪句柄的有序快照。
std::vector<Scheduler::Id> SerialScheduler::ready() const {
    std::vector<Id> ids;
    for (const auto& entry : actions_) ids.push_back(entry.first);
    return ids;
}

// 先移除再执行，避免异常或重入时重复提交。
void SerialScheduler::execute(Id id) {
    auto node = actions_.extract(id);
    if (node.empty()) throw Error("event is not ready");
    node.mapped()();
}

// 从真实管道读取一条完整命令，流结束时停止服务。
bool StreamTransport::receive(std::string& line) {
    return static_cast<bool>(std::getline(input_, line));
}

// 完整输出一行后刷新，交付失败时停止继续处理请求。
void StreamTransport::send(std::string_view response) {
    if (!(output_ << response << '\n' << std::flush)) throw Error("response delivery failed");
}

// 真实串行路径在同步成功后应用候选变更，读取类操作直接返回。
static std::string dispatch(std::string_view line, QueueCore& queue, Clock& clock, EventStore& store) {
    if (line.size() > 200 * 1024) return "INVALID_ARGUMENT";
    const auto fields = split(line);
    if (fields.size() == 2 && fields[0] == "ADVANCE") {
        try {
            if (!clock.advance(parse_int<std::uint64_t>(fields[1]))) return "INVALID_ARGUMENT";
            return "TIME_ADVANCED\t" + std::to_string(clock.now());
        } catch (const Error&) {
            return "INVALID_ARGUMENT";
        }
    }
    auto decision = queue.decide(fields, clock.now());
    if (decision.event) {
        store.append(*decision.event);
        queue.apply_event(*decision.event);
    }
    return decision.response;
}

// 启动先恢复，随后每条请求执行一次。存储结果未知时拒绝后续命令。
int serve(Clock& clock, Scheduler& scheduler, Transport& transport, EventStore& store) {
    auto queue = QueueCore::recover(store.read_events());
    std::string line;
    while (transport.receive(line)) {
        auto id = scheduler.schedule([&] {
            transport.send(dispatch(line, queue, clock, store));
        });
        try {
            scheduler.execute(id);
        } catch (const StorageUncertain&) {
            transport.send("OUTCOME_UNKNOWN");
            return 74;
        }
    }
    return 0;
}

} // namespace pqrt
