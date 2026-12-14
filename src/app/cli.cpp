#include "cli.hpp"

#include "../common/errors.hpp"
#include "../common/protocol.hpp"
#include "../queue/server.hpp"
#include "../sim/broker.hpp"
#include "../testbench/runner.hpp"

#include <iostream>
#include <string_view>
#include <utility>

namespace pqrt {
namespace {

// 输入：无；输出：无。将可用命令、参数和队列行协议写到标准错误。
void print_usage() {
    std::cerr << "Usage:\n  pqrt queue --log <path> [--crash-at <stage>] [--crash-on SUBMIT|CLAIM|COMPLETE]\n"
                 "  pqrt run [--artifacts <directory>]\n"
                 "  pqrt simulate\n"
                 "  pqrt encode <text>\n"
                 "Commands are tab-separated: SUBMIT <id-b64> <payload-b64>; CLAIM <worker-b64> <duration>;\n"
                 "COMPLETE <id-b64> <generation> <result-b64>; ADVANCE <delta>; QUERY <id-b64>.\n";
}

} // namespace

// 输入：当前可执行文件路径和不含程序名的 UTF-8 参数；输出：子命令退出码。校验选项后委派给服务、测试台或编码器。
int run_cli(const std::filesystem::path& executable, const std::vector<std::string>& args) {
    if (args.size() == 1 && args[0] == "simulate") return sim::run_simulation();
    if (!args.empty() && args[0] == "queue") {
        std::filesystem::path log;
        std::string crash_at, crash_on;
        for (std::size_t i = 1; i < args.size(); ++i) {
            if (args[i] == "--log" && i + 1 < args.size()) log = path_from_utf8(args[++i]);
            else if (args[i] == "--crash-at" && i + 1 < args.size()) crash_at = args[++i];
            else if (args[i] == "--crash-on" && i + 1 < args.size()) crash_on = args[++i];
            else { print_usage(); return 64; }
        }
        if (log.empty()) { print_usage(); return 64; }
        return run_server(log, std::move(crash_at), std::move(crash_on));
    }
    if (!args.empty() && args[0] == "run") {
        std::filesystem::path artifacts;
        for (std::size_t i = 1; i < args.size(); ++i) {
            if (args[i] == "--artifacts" && i + 1 < args.size()) artifacts = path_from_utf8(args[++i]);
            else { print_usage(); return 64; }
        }
        return run_harness(std::filesystem::absolute(executable), std::move(artifacts));
    }
    if (args.size() == 2 && args[0] == "encode") {
        std::cout << b64_encode(args[1]) << '\n';
        return 0;
    }
    print_usage();
    return 64;
}

} // namespace pqrt
