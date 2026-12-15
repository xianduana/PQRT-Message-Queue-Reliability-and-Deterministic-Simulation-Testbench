#include "transport.hpp"
#include "common/protocol.hpp"

#include <limits>

namespace pqrt::sim {

// FAULT 规则名 方向 尝试ID 投递序号 动作 延迟 必需性。无效计划不改变已注册规则。
void SimTransport::configure(const std::vector<std::string>& fields) {
    if (fields.size() != 8 || fields[1].empty()) throw Error("invalid fault rule");
    const auto& name = fields[1];
    const auto& direction = fields[2];
    const auto attempt = parse_int<Id>(fields[3]);
    const auto occurrence = parse_int<Id>(fields[4]);
    const auto& action = fields[5];
    const auto delay = parse_int<Tick>(fields[6]);
    if (direction != "REQUEST" && direction != "RESPONSE") throw Error("invalid direction");
    if (!attempt || !occurrence) throw Error("attempt and occurrence start at 1");
    if (action != "DROP" && action != "DELAY" && action != "COPY") throw Error("invalid fault action");
    if ((action == "DROP" && delay) || (action == "DELAY" && !delay)) throw Error("invalid delay");
    if (fields[7] != "REQUIRED" && fields[7] != "OPTIONAL") throw Error("invalid fault policy");
    for (const auto& rule : rules_) {
        if (rule.name == name) throw Error("duplicate rule name");
    }
    const auto side = direction == "REQUEST" ? Direction::Request : Direction::Response;
    const auto it = counts_.find({side, attempt});
    if (it != counts_.end() && it->second >= occurrence) throw Error("delivery already processed");
    rules_.push_back({name, side, attempt, occurrence, action, delay, fields[7] == "REQUIRED"});
}

// 复制产生独立投递，延迟续投只完成原投递，避免同一条延迟规则反复触发。
void SimTransport::route(Direction direction, Id attempt, Scheduler::Action deliver) {
    const auto ordinal = ++counts_[{direction, attempt}];
    Rule* matched = nullptr;
    for (auto& rule : rules_) {
        if (rule.direction != direction || rule.attempt != attempt || rule.occurrence != ordinal) continue;
        if (matched) rule.status = "SHADOWED";
        else matched = &rule;
    }
    if (!matched) {
        deliver();
        return;
    }

    auto& rule = *matched;
    const auto time = timeline_.now();
    if (rule.delay > std::numeric_limits<Tick>::max() - time) {
        rule.status = "TIME_OVERFLOW";
        outcome_ = "TIME_OVERFLOW";
        return;
    }
    rule.status = "HIT";
    output_ << "FAULT\t" << rule.name << '\t' << timeline_.cursor() << '\t' << time << '\t'
            << (direction == Direction::Request ? "REQUEST" : "RESPONSE") << '\t'
            << attempt << '\t' << ordinal << '\t' << rule.action << '\t' << rule.delay << '\n';
    if (rule.action == "DROP") {
        outcome_ = "DROPPED";
        return;
    }
    const std::string kind = direction == Direction::Request ? "DELIVER" : "RECEIVE";
    if (rule.action == "DELAY") {
        outcome_ = "DELAYED";
        timeline_.at(time + rule.delay, kind + "_RESUME", attempt, std::move(deliver));
        return;
    }
    timeline_.at(time + rule.delay, kind, attempt, [this, direction, attempt, deliver] {
        route(direction, attempt, deliver);
    });
    deliver();
}

// 仅评价故障计划的命中情况，业务断言单独检查。
void SimTransport::report(bool complete) const {
    for (const auto& rule : rules_) {
        output_ << "RULE\t" << rule.name << '\t' << rule.status << '\n';
        if (rule.status == "TIME_OVERFLOW" || (rule.required && rule.status != "HIT")) complete = false;
    }
    output_ << "FAULTS\t" << (complete ? "SATISFIED" : "INCONCLUSIVE") << '\n';
}

} // namespace pqrt::sim
