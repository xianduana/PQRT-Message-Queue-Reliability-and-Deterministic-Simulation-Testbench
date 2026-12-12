#include "app/cli.hpp"

#include "common/platform.hpp"
#include "common/protocol.hpp"

#include <exception>
#include <iostream>
#include <string>
#include <vector>

#ifdef _WIN32

// 输入：Windows UTF-16 命令行；输出：进程退出码。只负责参数转码并把执行交给 app 层。
int wmain(int argc, wchar_t** argv) {
    try {
        const auto executable = pqrt::path_from_utf8(pqrt::wide_to_utf8(argv[0]));
        std::vector<std::string> args;
        args.reserve(static_cast<std::size_t>(argc > 1 ? argc - 1 : 0));
        for (int i = 1; i < argc; ++i) args.push_back(pqrt::wide_to_utf8(argv[i]));
        return pqrt::run_cli(executable, args);
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 70;
    }
}

#else

// 输入：操作系统提供的 UTF-8 命令行参数；输出：进程退出码。转换可执行文件路径后，将参数委派给 app 层。
int main(int argc, char** argv) {
    try {
        const auto executable = pqrt::path_from_utf8(argv[0]);
        std::vector<std::string> args;
        args.reserve(static_cast<std::size_t>(argc > 1 ? argc - 1 : 0));
        for (int i = 1; i < argc; ++i) args.emplace_back(argv[i]);
        return pqrt::run_cli(executable, args);
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 70;
    }
}

#endif
