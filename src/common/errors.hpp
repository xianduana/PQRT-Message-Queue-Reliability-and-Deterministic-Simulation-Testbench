#pragma once

#include <stdexcept>

namespace pqrt {

// 通用协议、日志或启动错误；上层可捕获后转换为响应或启动失败。
struct Error : std::runtime_error { using std::runtime_error::runtime_error; };

// 写入/同步期间状态可能已落盘也可能未落盘；队列必须 fail-stop。
struct StorageUncertain : std::runtime_error { using std::runtime_error::runtime_error; };

} // namespace pqrt
