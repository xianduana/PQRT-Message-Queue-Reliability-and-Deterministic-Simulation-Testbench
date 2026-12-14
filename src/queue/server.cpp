#include "server.hpp"
#include "runtime.hpp"
#include "../storage/journal.hpp"

#include <iostream>
#include <utility>

namespace pqrt {

// 每个真实进程拥有独立的逻辑时钟、串行调度器和文件日志。
int run_server(const std::filesystem::path& log, std::string crash_at, std::string crash_on) {
    try {
        storage::Journal journal(log, std::move(crash_at), std::move(crash_on));
        LogicalClock clock;
        SerialScheduler scheduler;
        StreamTransport transport(std::cin, std::cout);
        return serve(clock, scheduler, transport, journal);
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 70;
    }
}

} // namespace pqrt
