#include "journal.hpp"

#include "../common/errors.hpp"
#include "../common/protocol.hpp"

#include <algorithm>
#include <cstdlib>
#include <fstream>
#include <iterator>

#ifdef _WIN32
#define NOMINMAX
#include <Windows.h>
#else
#include <fcntl.h>
#include <unistd.h>
#endif

namespace pqrt::storage {
namespace {

constexpr std::uint32_t kMaxRecordBytes = 2 * 1024 * 1024;

// 输入：文件句柄和字节片段；输出：无。处理系统允许的部分写入，直至数据全部落入文件缓存。
#ifdef _WIN32
void write_all(HANDLE file, std::string_view bytes) {
    std::size_t offset = 0;
    while (offset < bytes.size()) {
        DWORD written = 0;
        const auto amount = static_cast<DWORD>(std::min<std::size_t>(bytes.size() - offset, 1U << 20));
        if (!WriteFile(file, bytes.data() + offset, amount, &written, nullptr) || written == 0)
            throw StorageUncertain("log write failed");
        offset += written;
    }
}
#else
void write_all(int file, std::string_view bytes) {
    std::size_t offset = 0;
    while (offset < bytes.size()) {
        const auto n = ::write(file, bytes.data() + offset, bytes.size() - offset);
        if (n <= 0) throw StorageUncertain("log write failed");
        offset += static_cast<std::size_t>(n);
    }
}
#endif

// 输入：日志路径和保留长度；输出：无。截去不完整尾部并刷新截断操作，失败时抛 Error。
void truncate_file(const std::filesystem::path& path, std::uint64_t length) {
#ifdef _WIN32
    HANDLE file = CreateFileW(path.c_str(), GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE,
                              nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) throw Error("cannot truncate incomplete log tail");
    LARGE_INTEGER pos{}; pos.QuadPart = static_cast<LONGLONG>(length);
    const bool ok = SetFilePointerEx(file, pos, nullptr, FILE_BEGIN) && SetEndOfFile(file) && FlushFileBuffers(file);
    CloseHandle(file);
    if (!ok) throw Error("cannot truncate incomplete log tail");
#else
    if (::truncate(path.c_str(), static_cast<off_t>(length)) != 0) throw Error("cannot truncate incomplete log tail");
    const auto parent = path.parent_path().empty() ? std::filesystem::path(".") : path.parent_path();
    const int fd = ::open(parent.c_str(), O_RDONLY);
    if (fd >= 0) { (void)::fsync(fd); ::close(fd); }
#endif
}

} // namespace

// 输入：日志文件路径和可选故障注入配置；输出：已保存配置的 Journal 对象。
Journal::Journal(std::filesystem::path path, std::string crash_at, std::string crash_on)
    : path_(std::move(path)), crash_at_(std::move(crash_at)), crash_on_(std::move(crash_on)) {}

// 输入：故障阶段和事件类型；输出：无。将事件类型映射到 API 名称后匹配配置，匹配则退出码 86 终止。
void Journal::crash_if(std::string_view stage, char event_kind) const {
    const std::string_view operation = event_kind == 'S' ? "SUBMIT" : event_kind == 'C' ? "CLAIM" : "COMPLETE";
    if (crash_at_ == stage && (crash_on_.empty() || crash_on_ == operation)) {
#ifdef _WIN32
        _Exit(86);
#else
        _exit(86);
#endif
    }
}

// 输入：一条业务事件；输出：无。帧格式为 little-endian length、little-endian CRC32、事件 UTF-8 文本。
// 写入流程：阶段钩子 → 完整追加 → FlushFileBuffers/fsync → 同步后钩子；任一写入/同步错误抛 StorageUncertain。
void Journal::append(std::string_view event) {
    if (event.empty() || event.size() > kMaxRecordBytes) throw StorageUncertain("record exceeds maximum size");
    std::string frame;
    const auto length = static_cast<std::uint32_t>(event.size());
    const auto checksum = crc32(event);
    for (int i = 0; i < 4; ++i) frame.push_back(static_cast<char>((length >> (i * 8)) & 0xff));
    for (int i = 0; i < 4; ++i) frame.push_back(static_cast<char>((checksum >> (i * 8)) & 0xff));
    frame.append(event);
    std::error_code directory_error;
    if (path_.has_parent_path()) std::filesystem::create_directories(path_.parent_path(), directory_error);
    if (directory_error) throw StorageUncertain("cannot create queue log directory");
    crash_if("before_append", event.front());

#ifdef _WIN32
    HANDLE file = CreateFileW(path_.c_str(), FILE_APPEND_DATA | GENERIC_READ, FILE_SHARE_READ,
                              nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) throw StorageUncertain("cannot open queue log");
    try {
        if (crash_at_ == "mid_append" && (crash_on_.empty() || crash_on_ == (event.front() == 'S' ? "SUBMIT" : event.front() == 'C' ? "CLAIM" : "COMPLETE"))) {
            write_all(file, std::string_view(frame).substr(0, std::max<std::size_t>(1, frame.size() / 2)));
            CloseHandle(file); _Exit(86);
        }
        write_all(file, frame);
        if (crash_at_ == "after_append_before_sync" && (crash_on_.empty() || crash_on_ == (event.front() == 'S' ? "SUBMIT" : event.front() == 'C' ? "CLAIM" : "COMPLETE"))) { CloseHandle(file); _Exit(86); }
        if (!FlushFileBuffers(file)) throw StorageUncertain("FlushFileBuffers failed");
        if (crash_at_ == "after_sync_before_response" && (crash_on_.empty() || crash_on_ == (event.front() == 'S' ? "SUBMIT" : event.front() == 'C' ? "CLAIM" : "COMPLETE"))) { CloseHandle(file); _Exit(86); }
        CloseHandle(file);
    } catch (...) { CloseHandle(file); throw; }
#else
    const int file = ::open(path_.c_str(), O_WRONLY | O_CREAT | O_APPEND, 0644);
    if (file < 0) throw StorageUncertain("cannot open queue log");
    try {
        if (crash_at_ == "mid_append" && (crash_on_.empty() || crash_on_ == (event.front() == 'S' ? "SUBMIT" : event.front() == 'C' ? "CLAIM" : "COMPLETE"))) {
            write_all(file, std::string_view(frame).substr(0, std::max<std::size_t>(1, frame.size() / 2)));
            ::close(file); _exit(86);
        }
        write_all(file, frame);
        if (crash_at_ == "after_append_before_sync" && (crash_on_.empty() || crash_on_ == (event.front() == 'S' ? "SUBMIT" : event.front() == 'C' ? "CLAIM" : "COMPLETE"))) { ::close(file); _exit(86); }
        if (::fsync(file) != 0) throw StorageUncertain("fsync failed");
        if (crash_at_ == "after_sync_before_response" && (crash_on_.empty() || crash_on_ == (event.front() == 'S' ? "SUBMIT" : event.front() == 'C' ? "CLAIM" : "COMPLETE"))) { ::close(file); _exit(86); }
        ::close(file);
    } catch (...) { ::close(file); throw; }
#endif
}

// 输入：当前日志文件；输出：校验通过的事件列表。逐帧读取小端长度和 CRC32；不完整尾帧截断，完整损坏帧抛 RECOVERY_ERROR。
std::vector<std::string> Journal::read_events() {
    if (!std::filesystem::exists(path_)) return {};
    std::ifstream in(path_, std::ios::binary);
    if (!in) throw Error("RECOVERY_ERROR: cannot open log");
    const std::string bytes((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    std::vector<std::string> events;
    std::size_t offset = 0;
    while (offset < bytes.size()) {
        const auto remaining = bytes.size() - offset;
        if (remaining < 8) { truncate_file(path_, offset); break; }
        // 输入：帧内偏移；输出：该位置的 4 字节小端整数，用于解出记录长度或校验值。
        auto read32 = [&](std::size_t pos) {
            std::uint32_t value = 0;
            for (int i = 0; i < 4; ++i)
                value |= static_cast<std::uint32_t>(static_cast<unsigned char>(bytes[pos + i])) << (i * 8);
            return value;
        };
        const auto length = read32(offset);
        const auto checksum = read32(offset + 4);
        if (length == 0 || length > kMaxRecordBytes) throw Error("RECOVERY_ERROR: invalid record length");
        if (remaining - 8 < length) { truncate_file(path_, offset); break; }
        const std::string_view event(bytes.data() + offset + 8, length);
        if (crc32(event) != checksum) throw Error("RECOVERY_ERROR: checksum mismatch");
        events.emplace_back(event);
        offset += 8 + length;
    }
    return events;
}

} // namespace pqrt::storage
