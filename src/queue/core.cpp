#include "core.hpp"
#include "../common/protocol.hpp"

#include <limits>
#include <utility>

namespace pqrt {
namespace {

// 输入：任务或工作者 ID；输出：非空、字节长度受限且 UTF-8 合法时为 true。
static bool valid_id(std::string_view id) { return !id.empty() && id.size() <= kMaxIdBytes && valid_utf8(id); }

// 输入：payload/result；输出：字节数不超过协议限制时为 true。内容按不透明字节处理。
static bool valid_data(std::string_view data) { return data.size() <= kMaxDataBytes; }

} // namespace

// 输入：拆分后的请求字段；输出：对应 API 响应。分派命令并将格式错误收敛为 INVALID_ARGUMENT。
Decision QueueCore::decide(const std::vector<std::string>& fields, std::uint64_t now) const {
    if (fields.empty()) return {"INVALID_ARGUMENT"};
    const auto& op = fields[0];
    try {
        if (op == "SUBMIT" && fields.size() == 3)
            return submit(decode_limited(fields[1], kMaxIdBytes), decode_limited(fields[2], kMaxDataBytes));
        if (op == "CLAIM" && fields.size() == 3)
            return claim(decode_limited(fields[1], kMaxIdBytes), parse_int<std::uint64_t>(fields[2]), now);
        if (op == "COMPLETE" && fields.size() == 4)
            return complete(decode_limited(fields[1], kMaxIdBytes), parse_int<std::uint64_t>(fields[2]), decode_limited(fields[3], kMaxDataBytes), now);
        if (op == "QUERY" && fields.size() == 2) return query(decode_limited(fields[1], kMaxIdBytes), now);
    } catch (const Error&) { return {"INVALID_ARGUMENT"}; }
    return {"INVALID_ARGUMENT"};
}

// 输入：任务和当前逻辑时间；输出：任务是否 Ready 或租约已到期。
bool QueueCore::is_ready(const Task& task, std::uint64_t now) {
    return task.state == State::Ready || (task.state == State::Leased && now >= task.deadline);
}

// 输入：一条日志事件；输出：无。校验事件字段及状态转换前置条件，然后重放到内存状态。
void QueueCore::apply_event(std::string_view event) {
    const auto fields = split(event);
    if (fields.empty()) throw Error("empty log event");
    if (fields[0] == "S" && fields.size() == 3) {
        const auto id = b64_decode(fields[1]);
        const auto payload = b64_decode(fields[2]);
        if (!valid_id(id) || !valid_data(payload) || tasks_.contains(id)) throw Error("invalid submit event");
        Task task; task.id = id; task.payload = payload;
        tasks_.emplace(id, std::move(task));
        return;
    }
    if (fields[0] == "C" && fields.size() == 5) {
        const auto id = b64_decode(fields[1]);
        const auto owner = b64_decode(fields[2]);
        const auto generation = parse_int<std::uint64_t>(fields[3]);
        const auto deadline = parse_int<std::uint64_t>(fields[4]);
        auto it = tasks_.find(id);
        auto* task = it == tasks_.end() ? nullptr : &it->second;
        if (!task || task->state == State::Done || task->generation == std::numeric_limits<std::uint64_t>::max() ||
            generation != task->generation + 1 || !valid_id(owner)) throw Error("invalid claim event");
        task->generation = generation; task->owner = owner; task->deadline = deadline; task->state = State::Leased;
        return;
    }
    if (fields[0] == "F" && fields.size() == 4) {
        const auto id = b64_decode(fields[1]);
        const auto generation = parse_int<std::uint64_t>(fields[2]);
        const auto result = b64_decode(fields[3]);
        auto it = tasks_.find(id);
        auto* task = it == tasks_.end() ? nullptr : &it->second;
        if (!task || task->state != State::Leased || generation != task->generation || !valid_data(result))
            throw Error("invalid complete event");
        task->state = State::Done; task->done_result = result; task->owner.clear();
        return;
    }
    throw Error("unknown log event");
}

// 输入按日志顺序排列的记录，输出恢复后的新队列。失败时丢弃整个临时实例。
QueueCore QueueCore::recover(const std::vector<std::string>& events) {
    QueueCore core;
    try {
        for (const auto& event : events) core.apply_event(event);
    } catch (const Error& error) {
        throw Error(std::string("RECOVERY_ERROR: ") + error.what());
    }
    for (auto& [_, task] : core.tasks_) {
        if (task.state == State::Leased) {
            task.state = State::Ready;
            task.owner.clear();
            task.deadline = 0;
        }
    }
    return core;
}

// 按任务 ID 和内容识别重复与冲突，仅首次提交生成 S 事件。
Decision QueueCore::submit(const std::string& id, const std::string& payload) const {
    if (!valid_id(id) || !valid_data(payload)) return {"INVALID_ARGUMENT"};
    const auto key = b64_encode(id);
    if (auto it = tasks_.find(id); it != tasks_.end()) {
        return {it->second.payload == payload ? "DUPLICATE\t" + key : "CONFLICT"};
    }
    return {"CREATED\t" + key, make_event('S', {key, b64_encode(payload)})};
}

// 按 ID 顺序选取首个可领任务，按处理时刻计算新租约。
Decision QueueCore::claim(const std::string& worker, std::uint64_t duration, std::uint64_t now) const {
    constexpr auto limit = std::numeric_limits<std::uint64_t>::max();
    if (!valid_id(worker) || duration == 0 || duration > limit - now) return {"INVALID_ARGUMENT"};
    for (const auto& [id, task] : tasks_) {
        if (!is_ready(task, now)) continue;
        if (task.generation == limit) return {"INVALID_ARGUMENT"};
        const auto key = b64_encode(id);
        const auto owner = b64_encode(worker);
        const auto generation = std::to_string(task.generation + 1);
        const auto deadline = std::to_string(now + duration);
        return {"CLAIMED\t" + key + "\t" + b64_encode(task.payload) + "\t" +
                    generation + "\t" + deadline + "\t" + owner,
                make_event('C', {key, owner, generation, deadline})};
    }
    return {"NO_READY_TASK"};
}

// 已完成任务先核对代次与结果，未完成任务只接受有效租约。
Decision QueueCore::complete(const std::string& id, std::uint64_t generation,
                             const std::string& result, std::uint64_t now) const {
    if (!valid_id(id) || !valid_data(result)) return {"INVALID_ARGUMENT"};
    const auto it = tasks_.find(id);
    if (it == tasks_.end()) return {"NOT_FOUND"};
    const auto& task = it->second;
    if (generation != task.generation) return {"STALE_LEASE"};
    if (task.state == State::Done) return {result == task.done_result ? "DUPLICATE" : "CONFLICT"};
    if (task.state != State::Leased || now >= task.deadline) return {"STALE_LEASE"};
    return {"COMPLETED", make_event('F', {b64_encode(id), std::to_string(generation), b64_encode(result)})};
}

// 输入：任务 ID；输出：任务状态摘要或 NOT_FOUND/INVALID_ARGUMENT。查询不落盘，过期租约按 Ready 状态返回。
Decision QueueCore::query(const std::string& id, std::uint64_t now) const {
    if (!valid_id(id)) return {"INVALID_ARGUMENT"};
    const auto it = tasks_.find(id);
    const auto* task = it == tasks_.end() ? nullptr : &it->second;
    if (!task) return {"NOT_FOUND"};
    State state = task->state;
    if (state == State::Leased && now >= task->deadline) state = State::Ready;
    const char* name = state == State::Ready ? "READY" : state == State::Leased ? "LEASED" : "DONE";
    return {"FOUND\t" + std::string(name) + "\t" + b64_encode(task->id) + "\t" + b64_encode(task->payload) + "\t" +
           std::to_string(task->generation) + "\t" + (state == State::Leased ? b64_encode(task->owner) : "-") + "\t" +
           (state == State::Leased ? std::to_string(task->deadline) : "-") + "\t" +
           (state == State::Done ? b64_encode(task->done_result) : "-")};
}

// 复用查询的到期规则，不生成日志或推动时钟。
std::vector<std::string> QueueCore::snapshot(std::uint64_t now) const {
    std::vector<std::string> rows;
    rows.reserve(tasks_.size());
    for (const auto& entry : tasks_) rows.push_back(query(entry.first, now).response);
    return rows;
}

} // namespace pqrt
