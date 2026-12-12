#pragma once

#include <filesystem>
#include <string>

namespace pqrt {

// 队列服务进程入口：从 stdin 读取命令，以 stdout 返回结果。
int run_server(const std::filesystem::path& log, std::string crash_at, std::string crash_on);

} // namespace pqrt
