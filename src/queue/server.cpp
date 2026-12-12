#include "server.hpp"

#include "../common/errors.hpp"
#include "../common/protocol.hpp"
#include "../storage/journal.hpp"

#include <iostream>
#include <limits>
#include <map>
#include <string_view>
#include <utility>
#include <vector>

namespace pqrt {
namespace {

enum class State { Ready, Leased, Done };

struct Task {
    std::string id;
    std::string payload;
    State state{State::Ready};
    std::uint64_t generation{0};
    std::string owner;
    std::uint64_t deadline{0};
    std::string done_result;
    std::uint64_t done_generation{0};
};

// 队列的进程内状态机。变更先交给 Journal 持久化，再更新内存状态。
class Queue {
public:
    // 输入：日志路径和故障钩子；输出：从日志恢复后的队列。恢复失败会抛 Error 并拒绝启动。
    explicit Queue(std::filesystem::path log_path, std::string crash_at, std::string crash_on)
        : journal_(std::move(log_path), std::move(crash_at), std::move(crash_on)) { recover(); }

    // 输入：拆分后的请求字段；输出：对应 API 响应。分派命令并将格式错误收敛为 INVALID_ARGUMENT。
    std::string handle(const std::vector<std::string>& fields) {
        if (fields.empty()) return "INVALID_ARGUMENT";
        const auto& op = fields[0];
        try {
            if (op == "SUBMIT" && fields.size() == 3)
                return submit(decode_limited(fields[1], kMaxIdBytes), decode_limited(fields[2], kMaxDataBytes));
            if (op == "CLAIM" && fields.size() == 3)
                return claim(decode_limited(fields[1], kMaxIdBytes), parse_int<std::uint64_t>(fields[2]));
            if (op == "COMPLETE" && fields.size() == 4)
                return complete(decode_limited(fields[1], kMaxIdBytes), parse_int<std::uint64_t>(fields[2]), decode_limited(fields[3], kMaxDataBytes));
            if (op == "ADVANCE" && fields.size() == 2) return advance(parse_int<std::uint64_t>(fields[1]));
            if (op == "QUERY" && fields.size() == 2) return query(decode_limited(fields[1], kMaxIdBytes));
        } catch (const Error&) { return "INVALID_ARGUMENT"; }
        return "INVALID_ARGUMENT";
    }

private:
    storage::Journal journal_;
    std::uint64_t now_{0};
    std::map<std::string, Task, std::less<>> tasks_;

    // 输入：任务或工作者 ID；输出：非空、字节长度受限且 UTF-8 合法时为 true。
    static bool valid_id(std::string_view id) { return !id.empty() && id.size() <= kMaxIdBytes && valid_utf8(id); }

    // 输入：payload/result；输出：字节数不超过协议限制时为 true。内容按不透明字节处理。
    static bool valid_data(std::string_view data) { return data.size() <= kMaxDataBytes; }

    // 输入：任务 ID；输出：可变任务指针，找不到时为 nullptr。
    Task* find(std::string_view id) {
        auto it = tasks_.find(id);
        return it == tasks_.end() ? nullptr : &it->second;
    }

    // 输入：任务和当前逻辑时间；输出：任务是否 Ready 或租约已到期。
    bool is_ready(const Task& task) const {
        return task.state == State::Ready || (task.state == State::Leased && now_ >= task.deadline);
    }

    // 输入：一条日志事件；输出：无。校验事件字段及状态转换前置条件，然后重放到内存状态。
    void apply_event(std::string_view event) {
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
            auto* task = find(id);
            if (!task || task->state == State::Done || task->generation == std::numeric_limits<std::uint64_t>::max() ||
                generation != task->generation + 1 || !valid_id(owner)) throw Error("invalid claim event");
            task->generation = generation; task->owner = owner; task->deadline = deadline; task->state = State::Leased;
            return;
        }
        if (fields[0] == "F" && fields.size() == 4) {
            const auto id = b64_decode(fields[1]);
            const auto generation = parse_int<std::uint64_t>(fields[2]);
            const auto result = b64_decode(fields[3]);
            auto* task = find(id);
            if (!task || task->state != State::Leased || generation != task->generation || !valid_data(result))
                throw Error("invalid complete event");
            task->state = State::Done; task->done_generation = generation; task->done_result = result; task->owner.clear();
            return;
        }
        throw Error("unknown log event");
    }

    // 输入：无；输出：无。按顺序应用校验后的日志事件；进程重启后将未完成租约重置为 Ready，但保留代次用于 fencing。
    void recover() {
        try {
            for (const auto& event : journal_.read_events()) apply_event(event);
        } catch (const Error& e) {
            const std::string message = e.what();
            if (message.rfind("RECOVERY_ERROR:", 0) == 0) throw;
            throw Error("RECOVERY_ERROR: " + message);
        } catch (const std::exception& e) {
            throw Error(std::string("RECOVERY_ERROR: ") + e.what());
        }
        for (auto& [_, task] : tasks_) {
            if (task.state == State::Leased) { task.state = State::Ready; task.owner.clear(); }
        }
    }

    // 输入：任务 ID 和 payload；输出：CREATED/DUPLICATE/CONFLICT/INVALID_ARGUMENT。新任务先写日志并同步，随后更新内存表。
    std::string submit(const std::string& id, const std::string& payload) {
        if (!valid_id(id) || !valid_data(payload)) return "INVALID_ARGUMENT";
        if (auto* old = find(id)) return old->payload == payload ? "DUPLICATE\t" + b64_encode(id) : "CONFLICT";
        journal_.append(make_event('S', {b64_encode(id), b64_encode(payload)}));
        Task task; task.id = id; task.payload = payload; tasks_.emplace(id, std::move(task));
        return "CREATED\t" + b64_encode(id);
    }

    // 输入：worker ID 和正租期；输出：领取信息或 NO_READY_TASK/错误类别。确定性选择 map 中首个可领任务，代次递增后先持久化。
    std::string claim(const std::string& worker, std::uint64_t duration) {
        if (!valid_id(worker) || duration == 0 || duration > std::numeric_limits<std::uint64_t>::max() - now_)
            return "INVALID_ARGUMENT";
        Task* chosen = nullptr;
        for (auto& [_, task] : tasks_) if (is_ready(task)) { chosen = &task; break; }
        if (!chosen) return "NO_READY_TASK";
        if (chosen->generation == std::numeric_limits<std::uint64_t>::max()) return "INVALID_ARGUMENT";
        const auto generation = chosen->generation + 1;
        const auto deadline = now_ + duration;
        journal_.append(make_event('C', {b64_encode(chosen->id), b64_encode(worker), std::to_string(generation), std::to_string(deadline)}));
        chosen->generation = generation; chosen->owner = worker; chosen->deadline = deadline; chosen->state = State::Leased;
        return "CLAIMED\t" + b64_encode(chosen->id) + "\t" + b64_encode(chosen->payload) + "\t" +
               std::to_string(generation) + "\t" + std::to_string(deadline) + "\t" + b64_encode(worker);
    }

    // 输入：任务 ID、租约代次、结果字节串；输出：完成/幂等/冲突/过期等类别。仅当前且未过期的令牌可完成，成功记录先持久化。
    std::string complete(const std::string& id, std::uint64_t generation, const std::string& result) {
        if (!valid_id(id) || !valid_data(result)) return "INVALID_ARGUMENT";
        auto* task = find(id);
        if (!task) return "NOT_FOUND";
        if (task->state == State::Done) {
            if (generation != task->done_generation) return "STALE_LEASE";
            return result == task->done_result ? "DUPLICATE" : "CONFLICT";
        }
        if (task->state != State::Leased || now_ >= task->deadline || generation != task->generation) return "STALE_LEASE";
        journal_.append(make_event('F', {b64_encode(id), std::to_string(generation), b64_encode(result)}));
        task->state = State::Done; task->done_generation = generation; task->done_result = result; task->owner.clear();
        return "COMPLETED";
    }

    // 输入：非负逻辑时间增量；输出：新时间或 INVALID_ARGUMENT。检查加法溢出，只修改测试逻辑时钟、不写持久化日志。
    std::string advance(std::uint64_t delta) {
        if (delta > std::numeric_limits<std::uint64_t>::max() - now_) return "INVALID_ARGUMENT";
        now_ += delta;
        return "TIME_ADVANCED\t" + std::to_string(now_);
    }

    // 输入：任务 ID；输出：任务状态摘要或 NOT_FOUND/INVALID_ARGUMENT。查询不落盘，过期租约按 Ready 状态返回。
    std::string query(const std::string& id) {
        if (!valid_id(id)) return "INVALID_ARGUMENT";
        const auto* task = find(id);
        if (!task) return "NOT_FOUND";
        State state = task->state;
        if (state == State::Leased && now_ >= task->deadline) state = State::Ready;
        const char* name = state == State::Ready ? "READY" : state == State::Leased ? "LEASED" : "DONE";
        return "FOUND\t" + std::string(name) + "\t" + b64_encode(task->id) + "\t" + b64_encode(task->payload) + "\t" +
               std::to_string(task->generation) + "\t" + (state == State::Leased ? b64_encode(task->owner) : "-") + "\t" +
               (state == State::Leased ? std::to_string(task->deadline) : "-") + "\t" +
               (state == State::Done ? b64_encode(task->done_result) : "-");
    }
};

} // namespace

// 输入：日志路径及可选故障钩子；输出：服务进程退出码。逐行处理命令；存储结果未知时返回 OUTCOME_UNKNOWN 并 fail-stop。
int run_server(const std::filesystem::path& log, std::string crash_at, std::string crash_on) {
    try {
        Queue queue(log, std::move(crash_at), std::move(crash_on));
        std::string line;
        while (std::getline(std::cin, line)) {
            if (line.size() > 200 * 1024) { std::cout << "INVALID_ARGUMENT\n" << std::flush; continue; }
            std::string response;
            try { response = queue.handle(split(line)); }
            catch (const StorageUncertain&) {
                std::cout << "OUTCOME_UNKNOWN\n" << std::flush;
                return 74;
            }
            std::cout << response << '\n' << std::flush;
            if (response == "OUTCOME_UNKNOWN") return 74;
        }
        return 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 70;
    }
}

} // namespace pqrt
