#include "broker.hpp"
#include "common/protocol.hpp"

#include <iostream>
#include <limits>
#include <utility>

namespace pqrt::sim {

// 在当前时刻发送，time 指定请求交付的绝对时刻。超时只结束本次等待。
void Broker::enqueue(Tick time, std::vector<std::string> fields, Tick timeout) {
    if (fields.empty() || (fields[0] != "SUBMIT" && fields[0] != "CLAIM" &&
        fields[0] != "COMPLETE" && fields[0] != "QUERY")) throw Error("invalid operation");
    if (time < timeline_.now() || timeout > std::numeric_limits<Tick>::max() - timeline_.now())
        throw Error("invalid request time");
    const Id id = next_attempt_++;
    Request request{id, epoch_, std::move(fields)};
    timeline_.at(time, "DELIVER", id, [this, request] {
        transport_.route(SimTransport::Direction::Request, request.attempt,
                         [this, request] { deliver(request); });
    });
    if (timeout) {
        timers_[id] = timeline_.at(timeline_.now() + timeout, "TIMEOUT", id, [this, id] {
            timers_.erase(id);
            outcome_ = "TIMED_OUT";
        });
    } else {
        timers_[id] = 0;
    }
    output_ << "SENT\t" << id << '\n';
}

// 旧代次请求不能投递给恢复后的实例；忙碌时后续请求按交付顺序排队。
void Broker::deliver(Request request) {
    if (request.epoch != epoch_ || (state_ != State::Serving && state_ != State::Busy)) {
        outcome_ = "DROPPED";
        return;
    }
    inbox_.push_back(std::move(request));
    process_next();
}

// 所有内部回调都检查原代次和进程状态，崩溃后即使已入队也不能生效。
void Broker::phase(const Request& request, std::string name, Scheduler::Action action) {
    timeline_.at(timeline_.now(), std::move(name), request.attempt,
        [this, epoch = request.epoch, action = std::move(action)] {
            if (epoch != epoch_ || state_ != State::Busy) {
                outcome_ = "INVALIDATED";
                return;
            }
            action();
        });
}

// 串行处理一条请求。同步前候选事件只存在于回调中，同步后才能参与恢复。
void Broker::process_next() {
    if (state_ != State::Serving || inbox_.empty()) return;
    state_ = State::Busy;
    auto request = std::move(inbox_.front());
    inbox_.pop_front();
    phase(request, "DECIDE", [this, request] {
        const auto candidate = core_.decide(request.fields, timeline_.now() - started_);
        if (!candidate.event) {
            respond(request, candidate.response);
            return;
        }
        phase(request, "APPEND", [this, request, candidate] {
            if (storage_.append(request.attempt, *candidate.event) == SimStorage::Result::Crash) {
                crash();
                return;
            }
            phase(request, "SYNC", [this, request, candidate] {
                if (storage_.sync(request.attempt) == SimStorage::Result::SyncError) {
                    crash();
                    send_response(request.attempt, "OUTCOME_UNKNOWN");
                    return;
                }
                phase(request, "APPLY", [this, request, candidate] {
                    core_.apply_event(*candidate.event);
                    respond(request, candidate.response);
                });
            });
        });
    });
}

// 发送后响应归传输层所有，允许跨进程重启交付。迟到响应不得改写超时结果。
void Broker::respond(const Request& request, std::string response) {
    phase(request, "SEND", [this, id = request.attempt, response = std::move(response)] {
        send_response(id, response);
        state_ = State::Serving;
        process_next();
    });
}

// 将业务结果或同步失败通知交给传输层，保留延迟和丢包语义。
void Broker::send_response(Id id, const std::string& response) {
    outcome_ = response;
    if (response_delay_ > std::numeric_limits<Tick>::max() - timeline_.now()) {
        outcome_ = "TIME_OVERFLOW";
    } else {
        timeline_.at(timeline_.now() + response_delay_, "RECEIVE", id, [this, id, response] {
            transport_.route(SimTransport::Direction::Response, id,
                             [this, id, response] { receive(id, response); });
        });
    }
}

// 只有首次及时送达的响应能结束等待，重复及迟到响应仅记录轨迹。
void Broker::receive(Id id, const std::string& response) {
    auto timer = timers_.extract(id);
    if (timer.empty()) {
        outcome_ = "LATE\t" + response;
        return;
    }
    timeline_.cancel(timer.mapped());
    outcome_ = response;
}

// 崩溃只清空易失状态，外部客户端定时器仍由全局时间驱动。
void Broker::crash() {
    if (state_ == State::Down) {
        outcome_ = "ALREADY_DOWN";
        return;
    }
    state_ = State::Down;
    storage_.crash();
    inbox_.clear();
    core_ = QueueCore{};
    outcome_ = "DOWN";
}

// 重启和恢复分为两个事件。仅恢复完成后允许新请求交付。
void Broker::restart() {
    if (state_ != State::Down) {
        outcome_ = "NOT_DOWN";
        return;
    }
    ++epoch_;
    started_ = timeline_.now();
    state_ = State::Recovering;
    timeline_.at(started_, "RECOVER", 0, [this, epoch = epoch_] {
        if (state_ != State::Recovering || epoch != epoch_) {
            outcome_ = "INVALIDATED";
            return;
        }
        try {
            core_ = QueueCore::recover(storage_.recover());
        } catch (const Error& error) {
            state_ = State::RecoveryError;
            outcome_ = error.what();
            return;
        }
        state_ = State::Serving;
        outcome_ = "SERVING";
    });
}

// 以稳定字段输出事件身份、两个计数器及本次业务结果。
void Broker::step(Id id) {
    const auto& event = timeline_.event(id);
    const auto kind = event.kind;
    const auto attempt = event.attempt;
    const auto parent = event.parent;
    outcome_.clear();
    timeline_.execute(id);
    output_ << "EVENT\t" << timeline_.cursor() << '\t' << timeline_.now() << '\t' << id
            << '\t' << kind << '\t' << attempt << '\t' << epoch_ << '\t' << storage_.confirmed_count()
            << '\t' << outcome_ << '\n';
    if (observe_) snapshot(parent);
}

// 统一 STATUS 和快照使用的进程状态名称。
const char* Broker::state_name() const {
    return state_ == State::RecoveryError ? "RECOVERY_ERROR" :
           state_ == State::Down ? "DOWN" : state_ == State::Busy ? "BUSY" :
           state_ == State::Recovering ? "RECOVERING" : "SERVING";
}

// 事件结束后只读采样。任务行再编码，避免内层制表符破坏列边界。
void Broker::snapshot(Id parent) const {
    output_ << "FRAME\t" << timeline_.cursor() << '\t' << parent << '\t' << state_name()
            << '\t' << timeline_.now() - started_ << '\t' << timers_.size();
    output_ << '\t';
    storage_.write_offsets(output_, ',');
    output_ << '\t';
    for (auto id : timeline_.candidates()) {
        const auto& candidate = timeline_.event(id);
        output_ << id << ',' << timeline_.due(id) << ',' << candidate.kind << ',' << candidate.attempt << ';';
    }
    for (const auto& task : core_.snapshot(timeline_.now() - started_))
        output_ << '\t' << b64_encode(task);
    output_ << '\n';
}

// 每条控制命令独占事件循环。RUN 的可选参数是执行前断点的事件名称。
void Broker::control(const std::vector<std::string>& fields) {
    if (fields.empty()) throw Error("missing command");
    const auto& op = fields.front();
    if (op == "OBSERVE" && fields.size() == 1) {
        observe_ = true;
    } else if (op == "STORE_FAULT" && fields.size() == 3) {
        const auto id = parse_int<Id>(fields[1]);
        if (id < next_attempt_) throw Error("attempt already scheduled");
        storage_.configure(id, fields[2]);
    } else if (op == "STORAGE" && fields.size() == 1) {
        storage_.inspect(output_);
    } else if (op == "CORRUPT" && fields.size() == 2) {
        if (state_ != State::Down) throw Error("corruption requires down broker");
        storage_.corrupt(parse_int<std::size_t>(fields[1]));
        output_ << "CORRUPTED\t" << fields[1] << '\n';
    } else if (op == "FAULT") {
        transport_.configure(fields);
    } else if (op == "FAULTS" && fields.size() == 1) {
        transport_.report(storage_.report(output_));
    } else if (op == "RESPONSE_DELAY" && fields.size() == 2) {
        const auto delay = parse_int<Tick>(fields[1]);
        if (delay > std::numeric_limits<Tick>::max() - timeline_.now()) throw Error("invalid response delay");
        response_delay_ = delay;
    } else if (op == "SEND" && fields.size() >= 4) {
        enqueue(parse_int<Tick>(fields[1]), {fields.begin() + 3, fields.end()}, parse_int<Tick>(fields[2]));
    } else if ((op == "CRASH" || op == "RESTART") && fields.size() == 2) {
        timeline_.at(parse_int<Tick>(fields[1]), op, 0, [this, op] {
            if (op == "CRASH") crash();
            else restart();
        });
    } else if (op == "STATUS" && fields.size() == 1) {
        const char* state = state_name();
        output_ << "STATUS\t" << timeline_.cursor() << '\t' << timeline_.now() << '\t'
                << epoch_ << '\t' << state << '\t' << storage_.confirmed_count() << '\t' << timers_.size() << '\n';
        for (auto id : timeline_.candidates()) {
            const auto& event = timeline_.event(id);
            output_ << "NEXT\t" << id << '\t' << timeline_.due(id) << '\t'
                    << event.kind << '\t' << event.attempt << '\n';
        }
    } else if (op == "STEP" && fields.size() <= 2) {
        if (timeline_.empty()) throw Error("no events");
        step(fields.size() == 2 ? parse_int<Id>(fields[1]) : timeline_.first());
    } else if ((op == "RUN" && fields.size() <= 2) || (op == "UNTIL" && fields.size() == 2)) {
        const auto target = op == "UNTIL" ? parse_int<Tick>(fields[1]) : std::numeric_limits<Tick>::max();
        if (target < timeline_.now()) throw Error("time reversal");
        while (!timeline_.empty()) {
            const auto id = timeline_.first();
            if (timeline_.due(id) > target) break;
            if (op == "RUN" && fields.size() == 2 && timeline_.event(id).kind == fields[1]) {
                output_ << "PAUSED\t" << id << '\n';
                return;
            }
            step(id);
        }
        if (op == "UNTIL") timeline_.advance_to(target);
    } else {
        throw Error("invalid control command");
    }
}

// 标准输入逐行控制，END 标记一条命令的输出边界。
int run_simulation() {
    Broker broker(std::cout);
    std::string line;
    bool first_line = true;
    while (std::getline(std::cin, line)) {
        // PowerShell 管道可能在首条命令前附加 UTF-8 BOM。
        if (first_line && line.starts_with("\xEF\xBB\xBF")) line.erase(0, 3);
        first_line = false;
        if (line.ends_with('\r')) line.pop_back();
        try {
            broker.control(split(line));
        } catch (const Error& error) {
            std::cout << "ERROR\t" << error.what() << '\n';
        }
        std::cout << "END\n" << std::flush;
    }
    return 0;
}

} // namespace pqrt::sim
