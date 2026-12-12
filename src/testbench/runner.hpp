#pragma once

#include <filesystem>

namespace pqrt {

// 运行确定性场景并将轨迹与 JSON 判定报告写入工件目录。
int run_harness(const std::filesystem::path& executable, std::filesystem::path artifacts);

} // namespace pqrt
