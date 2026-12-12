#include "runner.hpp"

#include "../common/errors.hpp"
#include "../common/protocol.hpp"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#ifdef _WIN32
#define NOMINMAX
#include <Windows.h>
#else
#include <signal.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>
#endif

#ifndef PQRT_VERSION
#define PQRT_VERSION "v0.0.0-dev"
#endif

namespace pqrt {
namespace fs = std::filesystem;
constexpr std::uint32_t kMaxRecordBytes = 2 * 1024 * 1024;

std::wstring quote_arg(std::wstring_view value) {
    std::wstring out = L"\"";
    std::size_t slashes = 0;
    for (wchar_t c : value) {
        if (c == L'\\') { ++slashes; continue; }
        if (c == L'"') { out.append(slashes * 2 + 1, L'\\'); out.push_back(c); slashes = 0; continue; }
        out.append(slashes, L'\\'); slashes = 0; out.push_back(c);
    }
    out.append(slashes * 2, L'\\'); out.push_back(L'"');
    return out;
}

class ChildProcess {
public:
    // 输入：可执行文件、日志路径及可选故障点；输出：启动后的子进程控制对象。创建双向管道并启动 queue 模式进程；平台分别使用 CreateProcessW 或 fork/exec。
    ChildProcess(const fs::path& exe, const fs::path& log, std::string crash = {}, std::string crash_on = {}) {
#ifdef _WIN32
        SECURITY_ATTRIBUTES sa{sizeof(SECURITY_ATTRIBUTES), nullptr, TRUE};
        HANDLE child_stdin_read = nullptr, parent_stdin_write = nullptr;
        HANDLE parent_stdout_read = nullptr, child_stdout_write = nullptr;
        if (!CreatePipe(&child_stdin_read, &parent_stdin_write, &sa, 0) ||
            !SetHandleInformation(parent_stdin_write, HANDLE_FLAG_INHERIT, 0) ||
            !CreatePipe(&parent_stdout_read, &child_stdout_write, &sa, 0) ||
            !SetHandleInformation(parent_stdout_read, HANDLE_FLAG_INHERIT, 0))
            throw Error("cannot create child process pipes");
        STARTUPINFOW si{}; si.cb = sizeof(si); si.dwFlags = STARTF_USESTDHANDLES;
        si.hStdInput = child_stdin_read; si.hStdOutput = child_stdout_write; si.hStdError = GetStdHandle(STD_ERROR_HANDLE);
        PROCESS_INFORMATION pi{};
        std::wstring command = quote_arg(exe.wstring()) + L" queue --log " + quote_arg(log.wstring());
        if (!crash.empty()) command += L" --crash-at " + quote_arg(std::wstring(crash.begin(), crash.end()));
        if (!crash_on.empty()) command += L" --crash-on " + quote_arg(std::wstring(crash_on.begin(), crash_on.end()));
        std::vector<wchar_t> writable(command.begin(), command.end()); writable.push_back(L'\0');
        const BOOL ok = CreateProcessW(exe.c_str(), writable.data(), nullptr, nullptr, TRUE,
                                       CREATE_NO_WINDOW, nullptr, nullptr, &si, &pi);
        CloseHandle(child_stdin_read); CloseHandle(child_stdout_write);
        if (!ok) { CloseHandle(parent_stdin_write); CloseHandle(parent_stdout_read); throw Error("cannot start queue process"); }
        input_ = parent_stdin_write; output_ = parent_stdout_read; process_ = pi.hProcess; thread_ = pi.hThread;
#else
        int to_child[2]{}, from_child[2]{};
        if (::pipe(to_child) != 0 || ::pipe(from_child) != 0) throw Error("cannot create child process pipes");
        pid_ = ::fork();
        if (pid_ < 0) throw Error("cannot fork queue process");
        if (pid_ == 0) {
            (void)::dup2(to_child[0], STDIN_FILENO); (void)::dup2(from_child[1], STDOUT_FILENO);
            ::close(to_child[0]); ::close(to_child[1]); ::close(from_child[0]); ::close(from_child[1]);
            if (crash.empty()) ::execl(exe.c_str(), exe.c_str(), "queue", "--log", log.c_str(), static_cast<char*>(nullptr));
            else if (crash_on.empty()) ::execl(exe.c_str(), exe.c_str(), "queue", "--log", log.c_str(), "--crash-at", crash.c_str(), static_cast<char*>(nullptr));
            else ::execl(exe.c_str(), exe.c_str(), "queue", "--log", log.c_str(), "--crash-at", crash.c_str(), "--crash-on", crash_on.c_str(), static_cast<char*>(nullptr));
            _exit(127);
        }
        ::close(to_child[0]); ::close(from_child[1]); input_ = to_child[1]; output_ = from_child[0];
#endif
    }

    ChildProcess(const ChildProcess&) = delete;
    ChildProcess& operator=(const ChildProcess&) = delete;
    // 输入：无；输出：无。释放父进程持有的子进程输入/输出管道句柄。
    ~ChildProcess() { close_input(); close_output(); }

    // 输入：一行队列请求；输出：无。追加换行符并循环写入管道，直到请求发完；管道关闭或写入失败时抛 Error。
    void send(std::string_view line) {
        std::string bytes(line); bytes.push_back('\n');
#ifdef _WIN32
        std::size_t offset = 0;
        while (offset < bytes.size()) {
            DWORD written = 0;
            if (!WriteFile(static_cast<HANDLE>(input_), bytes.data() + offset,
                           static_cast<DWORD>(bytes.size() - offset), &written, nullptr) || written == 0)
                throw Error("queue process closed its input");
            offset += written;
        }
#else
        std::size_t offset = 0;
        while (offset < bytes.size()) {
            const auto n = ::write(static_cast<int>(input_), bytes.data() + offset, bytes.size() - offset);
            if (n <= 0) throw Error("queue process closed its input");
            offset += static_cast<std::size_t>(n);
        }
#endif
    }

    // 输入：无；输出：一行响应，或子进程关闭输出时返回 nullopt。逐字节读取至换行，忽略 CR，并限制响应最大长度。
    std::optional<std::string> receive() {
        std::string line;
        for (;;) {
            char c{};
#ifdef _WIN32
            DWORD got = 0;
            if (!ReadFile(static_cast<HANDLE>(output_), &c, 1, &got, nullptr) || got == 0) return std::nullopt;
#else
            const auto got = ::read(static_cast<int>(output_), &c, 1);
            if (got <= 0) return std::nullopt;
#endif
            if (c == '\n') return line;
            if (c != '\r') line.push_back(c);
            if (line.size() > 2 * kMaxRecordBytes) throw Error("oversized queue response");
        }
    }

    // 输入：无；输出：子进程退出码。等待子进程结束、读取退出状态并释放进程与管道资源；重复调用返回已保存的退出码。
    int wait() {
#ifdef _WIN32
        if (!process_) return exit_code_;
        WaitForSingleObject(static_cast<HANDLE>(process_), INFINITE);
        DWORD code = 0; GetExitCodeProcess(static_cast<HANDLE>(process_), &code); exit_code_ = static_cast<int>(code);
        CloseHandle(static_cast<HANDLE>(process_)); process_ = nullptr;
        if (thread_) { CloseHandle(static_cast<HANDLE>(thread_)); thread_ = nullptr; }
        close_input(); close_output(); return exit_code_;
#else
        if (pid_ <= 0) return exit_code_;
        int status = 0; (void)::waitpid(pid_, &status, 0);
        exit_code_ = WIFEXITED(status) ? WEXITSTATUS(status) : WIFSIGNALED(status) ? 128 + WTERMSIG(status) : -1;
        pid_ = -1; close_input(); close_output(); return exit_code_;
#endif
    }

    // 输入：无；输出：被终止进程的退出码。强制终止子进程后复用 wait 回收进程资源。
    int terminate() {
#ifdef _WIN32
        if (process_) (void)TerminateProcess(static_cast<HANDLE>(process_), 87);
#else
        if (pid_ > 0) (void)::kill(pid_, SIGKILL);
#endif
        return wait();
    }

    // 输入：无；输出：无。关闭父进程写入子进程 stdin 的管道端，并将句柄重置为无效值。
    void close_input() {
#ifdef _WIN32
        if (input_) { CloseHandle(static_cast<HANDLE>(input_)); input_ = nullptr; }
#else
        if (static_cast<int>(input_) >= 0) { ::close(static_cast<int>(input_)); input_ = -1; }
#endif
    }
    // 输入：无；输出：无。关闭父进程读取子进程 stdout 的管道端，并将句柄重置为无效值。
    void close_output() {
#ifdef _WIN32
        if (output_) { CloseHandle(static_cast<HANDLE>(output_)); output_ = nullptr; }
#else
        if (static_cast<int>(output_) >= 0) { ::close(static_cast<int>(output_)); output_ = -1; }
#endif
    }

private:
#ifdef _WIN32
    void* input_{}; void* output_{}; void* process_{}; void* thread_{};
#else
    int input_{-1}; int output_{-1}; pid_t pid_{-1};
#endif
    int exit_code_{-1};
};

struct RunCase {
    std::string name;
    std::string verdict{"PASS"};
    std::vector<std::string> trace;
    std::vector<std::string> failures;
    // 输入：检查名称、实际值和期望值；输出：无。将比较写入轨迹；不相等时把用例标为 FAIL 并保存差异。
    void expect(std::string label, std::string actual, std::string expected) {
        trace.push_back(label + " => " + actual);
        if (actual != expected) { verdict = "FAIL"; failures.push_back(label + ": expected " + expected + ", got " + actual); }
    }

    // 输入：检查名称、完整实际响应和期望前缀；输出：无。轨迹保存完整响应，判定只要求响应以指定前缀开始。
    void expect_prefix(std::string label, std::string actual, std::string expected_prefix) {
        trace.push_back(label + " => " + actual);
        if (actual.rfind(expected_prefix, 0) != 0) {
            verdict = "FAIL";
            failures.push_back(label + ": expected prefix " + expected_prefix + ", got " + actual);
        }
    }
};

// 输入：任意文本；输出：JSON 字符串内部可安全使用的转义文本（不含外围双引号）。转义引号、反斜线、控制字符。
std::string json_escape(std::string_view s) {
    std::string out;
    for (unsigned char c : s) {
        switch (c) {
        case '"': out += "\\\""; break; case '\\': out += "\\\\"; break;
        case '\n': out += "\\n"; break; case '\r': out += "\\r"; break; case '\t': out += "\\t"; break;
        default: if (c < 0x20) { const char* hex = "0123456789abcdef"; out += "\\u00"; out.push_back(hex[c >> 4]); out.push_back(hex[c & 15]); }
                 else out.push_back(static_cast<char>(c));
        }
    }
    return out;
}

// 输入：操作名和字段列表；输出：用制表符连接的一行协议请求，不含结尾换行符。
std::string request(std::string_view op, std::initializer_list<std::string> fields) {
    std::string line(op);
    for (const auto& f : fields) { line.push_back('\t'); line += f; }
    return line;
}

// 输入：子进程对象和请求行；输出：子进程响应行，若无响应则返回显式占位字符串。内部依次调用 send 与 receive。
std::string ask(ChildProcess& child, std::string command) {
    child.send(command);
    const auto answer = child.receive();
    return answer ? *answer : "<NO_RESPONSE>";
}

// 输入：子进程、当前用例和任务 ID；输出：无。向队列提交固定 payload，并将是否返回预期 CREATED 响应记入用例判定。
void prepare_task(ChildProcess& child, RunCase& c, std::string_view id) {
    c.expect("submit", ask(child, request("SUBMIT", {b64_encode(id), b64_encode("payload")})), "CREATED\t" + b64_encode(id));
}

// 输入：工件目录和用例名称；输出：该用例专属的日志文件路径。
fs::path case_log(const fs::path& root, std::string_view name) { return root / (std::string(name) + ".log"); }

// 输入：待清理的日志路径；输出：无。尽力删除旧日志，忽略删除失败错误码，确保场景从空日志开始。
void clean_log(const fs::path& p) { std::error_code ec; fs::remove(p, ec); }

// 输入：当前可执行文件路径和报告工件目录；输出：多个 RunCase 场景结果。每个场景独立建日志/启动队列进程，执行确定性请求、恢复检查与故障注入。
std::vector<RunCase> run_scenarios(const fs::path& exe, const fs::path& artifacts) {
    fs::create_directories(artifacts);
    std::vector<RunCase> cases;

    {
        RunCase c{"functional_contract"}; const auto log = case_log(artifacts, c.name); clean_log(log);
        ChildProcess child(exe, log);
        prepare_task(child, c, "task-a");
        c.expect("duplicate submit", ask(child, request("SUBMIT", {b64_encode("task-a"), b64_encode("payload")})), "DUPLICATE\t" + b64_encode("task-a"));
        const auto claim = ask(child, request("CLAIM", {b64_encode("worker-a"), "10"}));
        c.trace.push_back("claim => " + claim);
        c.expect("claim category", claim.substr(0, claim.find('\t')), "CLAIMED");
        c.expect("complete", ask(child, request("COMPLETE", {b64_encode("task-a"), "1", b64_encode("done")})), "COMPLETED");
        c.expect("repeat complete", ask(child, request("COMPLETE", {b64_encode("task-a"), "1", b64_encode("done")})), "DUPLICATE");
        c.expect("query", ask(child, request("QUERY", {b64_encode("task-a")})).substr(0, 10), "FOUND\tDONE");
        child.close_input(); (void)child.wait(); cases.push_back(std::move(c));
    }

    {
        RunCase c{"lease_expiry_and_fencing"}; const auto log = case_log(artifacts, c.name); clean_log(log);
        ChildProcess child(exe, log); prepare_task(child, c, "task-b");
        const auto first = ask(child, request("CLAIM", {b64_encode("worker-a"), "2"})); c.trace.push_back("claim 1 => " + first);
        c.expect("advance to deadline", ask(child, request("ADVANCE", {"2"})), "TIME_ADVANCED\t2");
        c.expect("complete at deadline", ask(child, request("COMPLETE", {b64_encode("task-b"), "1", b64_encode("old")})), "STALE_LEASE");
        const auto second = ask(child, request("CLAIM", {b64_encode("worker-b"), "5"})); c.trace.push_back("claim 2 => " + second);
        c.expect("old generation fenced", ask(child, request("COMPLETE", {b64_encode("task-b"), "1", b64_encode("old")})), "STALE_LEASE");
        c.expect("new generation completes", ask(child, request("COMPLETE", {b64_encode("task-b"), "2", b64_encode("new")})), "COMPLETED");
        child.close_input(); (void)child.wait(); cases.push_back(std::move(c));
    }

    {
        RunCase c{"restart_invalidates_lease"}; const auto log = case_log(artifacts, c.name); clean_log(log);
        {
            ChildProcess child(exe, log); prepare_task(child, c, "task-c");
            c.expect("first claim category", ask(child, request("CLAIM", {b64_encode("worker-a"), "10"})).substr(0, 7), "CLAIMED");
            child.close_input(); (void)child.wait();
        }
        ChildProcess child(exe, log);
        c.expect_prefix("state after restart", ask(child, request("QUERY", {b64_encode("task-c")})), "FOUND\tREADY\t");
        const auto claim = ask(child, request("CLAIM", {b64_encode("worker-b"), "10"})); c.trace.push_back("claim after restart => " + claim);
        c.expect("generation increments after restart", claim.find("\t2\t") != std::string::npos ? "generation=2" : "generation!=2", "generation=2");
        child.close_input(); (void)child.wait(); cases.push_back(std::move(c));
    }

    for (const std::string hook : {"before_append", "mid_append", "after_append_before_sync"}) {
        RunCase c{"crash_" + hook}; const auto log = case_log(artifacts, c.name); clean_log(log);
        {
            ChildProcess child(exe, log, hook);
            try { child.send(request("SUBMIT", {b64_encode("fault-task"), b64_encode("payload")})); }
            catch (...) { }
            const auto maybe = child.receive();
            c.expect("no success before durable confirmation", maybe ? *maybe : "<NO_RESPONSE>", "<NO_RESPONSE>");
            c.expect("hook exit", std::to_string(child.wait()), "86");
        }
        ChildProcess recovered(exe, log);
        const auto state = ask(recovered, request("QUERY", {b64_encode("fault-task")}));
        c.trace.push_back("recovered query => " + state);
        if (hook == "before_append" || hook == "mid_append") {
            if (state != "NOT_FOUND") { c.verdict = "FAIL"; c.failures.push_back("unconfirmed partial operation must not create a task"); }
        } else if (state != "NOT_FOUND" && state.find("FOUND\tREADY\t") != 0) {
            c.verdict = "FAIL"; c.failures.push_back("recovered state is neither absent nor a valid ready task");
        }
        recovered.close_input(); (void)recovered.wait(); cases.push_back(std::move(c));
    }

    {
        RunCase c{"crash_after_sync_before_response"}; const auto log = case_log(artifacts, c.name); clean_log(log);
        {
            ChildProcess child(exe, log, "after_sync_before_response", "SUBMIT");
            try { child.send(request("SUBMIT", {b64_encode("durable-task"), b64_encode("payload")})); } catch (...) { }
            const auto maybe = child.receive();
            c.expect("no response at injected point", maybe ? *maybe : "<NO_RESPONSE>", "<NO_RESPONSE>");
            c.expect("hook exit", std::to_string(child.wait()), "86");
        }
        ChildProcess recovered(exe, log);
        c.expect_prefix("durable task recovered", ask(recovered, request("QUERY", {b64_encode("durable-task")})), "FOUND\tREADY\t");
        recovered.close_input(); (void)recovered.wait(); cases.push_back(std::move(c));
    }

    {
        RunCase c{"crash_after_response"}; const auto log = case_log(artifacts, c.name); clean_log(log);
        {
            ChildProcess child(exe, log); prepare_task(child, c, "response-task"); (void)child.terminate();
        }
        ChildProcess recovered(exe, log);
        c.expect_prefix("acknowledged task recovered", ask(recovered, request("QUERY", {b64_encode("response-task")})), "FOUND\tREADY\t");
        recovered.close_input(); (void)recovered.wait(); cases.push_back(std::move(c));
    }

    {
        RunCase c{"complete_recovered_after_sync"}; const auto log = case_log(artifacts, c.name); clean_log(log);
        {
            ChildProcess child(exe, log, "after_sync_before_response", "COMPLETE");
            prepare_task(child, c, "complete-task");
            c.expect("claim for completion", ask(child, request("CLAIM", {b64_encode("worker-a"), "10"})).substr(0, 7), "CLAIMED");
            try { child.send(request("COMPLETE", {b64_encode("complete-task"), "1", b64_encode("done")})); } catch (...) { }
            const auto maybe = child.receive();
            c.expect("completion response absent", maybe ? *maybe : "<NO_RESPONSE>", "<NO_RESPONSE>");
            c.expect("hook exit", std::to_string(child.wait()), "86");
        }
        ChildProcess recovered(exe, log);
        c.expect_prefix("completion recovered", ask(recovered, request("QUERY", {b64_encode("complete-task")})), "FOUND\tDONE");
        recovered.close_input(); (void)recovered.wait(); cases.push_back(std::move(c));
    }

    return cases;
}

// 输入：可执行文件路径和可选工件目录；输出：运行器退出码。执行场景，生成 JSON 报告与文本重放轨迹，并根据失败用例数量返回成功/失败。
int run_harness(const fs::path& exe, fs::path artifacts) {
    if (artifacts.empty()) {
        const auto stamp = std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::system_clock::now().time_since_epoch()).count();
        artifacts = fs::current_path() / "artifacts" / ("run-" + std::to_string(stamp));
    }
    std::vector<RunCase> cases;
    try { cases = run_scenarios(exe, artifacts); }
    catch (const std::exception& e) { std::cerr << "HARNESS_ERROR: " << e.what() << '\n'; return 70; }
    const auto report_path = artifacts / "report.json";
    std::ofstream report(report_path, std::ios::binary | std::ios::trunc);
    std::ofstream replay(artifacts / "replay.txt", std::ios::binary | std::ios::trunc);
    if (!report || !replay) { std::cerr << "cannot create report artifacts\n"; return 74; }
    report << "{\n  \"project\": \"PQRT\",\n  \"project_version\": \"" << PQRT_VERSION
           << "\",\n  \"spec_version\": \"MVP-spec-v1\",\n  \"cases\": [\n";
    for (std::size_t i = 0; i < cases.size(); ++i) {
        const auto& c = cases[i];
        report << "    {\"name\":\"" << json_escape(c.name) << "\",\"verdict\":\"" << c.verdict << "\",\"trace\":[";
        for (std::size_t j = 0; j < c.trace.size(); ++j) report << (j ? "," : "") << "\"" << json_escape(c.trace[j]) << "\"";
        report << "],\"failures\":[";
        for (std::size_t j = 0; j < c.failures.size(); ++j) report << (j ? "," : "") << "\"" << json_escape(c.failures[j]) << "\"";
        report << "]}" << (i + 1 == cases.size() ? "\n" : ",\n");
        replay << "[" << c.verdict << "] " << c.name << '\n';
        for (const auto& t : c.trace) replay << "  " << t << '\n';
        for (const auto& f : c.failures) replay << "  FAILURE: " << f << '\n';
    }
    report << "  ]\n}\n";
    report.close(); replay.close();
    const auto failed = std::count_if(cases.begin(), cases.end(), [](const RunCase& c) { return c.verdict == "FAIL"; });
    std::cout << "cases=" << cases.size() << " failed=" << failed << " report=" << report_path.string() << '\n';
    for (const auto& c : cases) std::cout << c.verdict << '\t' << c.name << '\n';
    return failed == 0 ? 0 : 1;
}

// 输入：无；输出：无。向标准错误打印队列服务、场景运行器及编码命令的用法和协议格式。

} // namespace pqrt
