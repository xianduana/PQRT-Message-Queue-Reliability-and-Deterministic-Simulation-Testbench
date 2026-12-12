#pragma once

#include <filesystem>
#include <string>
#include <vector>

namespace pqrt {

// 根据子命令参数启动队列服务、可靠性场景运行器或 Base64 编码器。
int run_cli(const std::filesystem::path& executable, const std::vector<std::string>& args);

} // namespace pqrt
