#include "storage.hpp"
#include "../storage/frames.hpp"
#include "../common/errors.hpp"

namespace pqrt::sim {

// 一个尝试绑定一个一次性存储故障，重复投递不重复注入。
void SimStorage::configure(Id attempt, const std::string& action) {
    if (!attempt || (action != "PARTIAL_CRASH" && action != "CRASH_KEEP" && action != "CRASH_DROP" &&
                     action != "SYNC_ERROR_KEEP" && action != "SYNC_ERROR_DROP"))
        throw Error("invalid storage rule");
    if (!rules_.emplace(attempt, Rule{action}).second) throw Error("duplicate storage rule");
}

// APPEND 只增加可见字节。半帧故障强制保留残尾，供重启截断验证。
SimStorage::Result SimStorage::append(Id attempt, std::string_view event) {
    const auto frame = storage::encode_frame(event);
    auto it = rules_.find(attempt);
    if (it == rules_.end() || it->second.hit || it->second.action.starts_with("SYNC_ERROR")) {
        bytes_.append(frame);
        return Result::Ok;
    }
    auto& rule = it->second;
    rule.hit = true;
    bytes_.append(frame, 0, rule.action == "PARTIAL_CRASH" ? frame.size() / 2 : frame.size());
    if (rule.action != "CRASH_DROP") retained_ = bytes_.size();
    return Result::Crash;
}

// 同步失败可以保留字节，但不能推进已确认边界。
SimStorage::Result SimStorage::sync(Id attempt) {
    auto it = rules_.find(attempt);
    if (it != rules_.end() && !it->second.hit && it->second.action.starts_with("SYNC_ERROR")) {
        it->second.hit = true;
        if (it->second.action == "SYNC_ERROR_KEEP") retained_ = bytes_.size();
        return Result::SyncError;
    }
    confirmed_ = retained_ = bytes_.size();
    confirmed_count_ = ++record_count_;
    return Result::Ok;
}

// 普通崩溃丢弃尚未被选为保留前缀的字节。
void SimStorage::crash() {
    bytes_.resize(retained_);
}

// 按从 1 开始的记录号翻转正文首字节，保留帧长度和原 CRC。
void SimStorage::corrupt(std::size_t record) {
    const auto log = storage::decode_frames(bytes_);
    if (record == 0 || record > log.events.size()) throw Error("invalid record index");
    std::size_t offset = 0;
    for (std::size_t i = 0; i + 1 < record; ++i) offset += 8 + log.events[i].size();
    bytes_[offset + 8] ^= 1;
}

// 恢复仅修复残缺尾帧。保留的完整帧可被读取，但不追认之前的同步成功。
std::vector<std::string> SimStorage::recover() {
    auto log = storage::decode_frames(bytes_);
    last_truncated_ = bytes_.size() - log.valid_bytes;
    retained_ = log.valid_bytes;
    bytes_.resize(retained_);
    record_count_ = log.events.size();
    return std::move(log.events);
}

// 输出可见、保留、已同步字节数，以及最近恢复时截断的字节数。
void SimStorage::inspect(std::ostream& output) const {
    output << "STORAGE\t";
    write_offsets(output, '\t');
    output << '\n';
}

// 供独立查询和逐事件采样复用，避免两种证据使用不同边界。
void SimStorage::write_offsets(std::ostream& output, char separator) const {
    output << bytes_.size() << separator << retained_ << separator << confirmed_
           << separator << last_truncated_;
}

// 存储规则默认必需。未触发时不能仅凭业务响应判定故障已覆盖。
bool SimStorage::report(std::ostream& output) const {
    bool complete = true;
    for (const auto& [id, rule] : rules_) {
        output << "STORE_RULE\t" << id << '\t' << rule.action << '\t'
               << (rule.hit ? "HIT" : "PENDING") << '\n';
        complete = complete && rule.hit;
    }
    return complete;
}

} // namespace pqrt::sim
