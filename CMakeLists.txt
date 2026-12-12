cmake_minimum_required(VERSION 3.24)
project(PQRT VERSION 1.0.6 LANGUAGES CXX)

add_executable(pqrt
  src/main.cpp
  src/app/cli.cpp
  src/common/platform.cpp
  src/common/protocol.cpp
  src/queue/server.cpp
  src/storage/journal.cpp
  src/testbench/runner.cpp
)
target_compile_features(pqrt PRIVATE cxx_std_20)
target_compile_definitions(pqrt PRIVATE PQRT_VERSION="v${PROJECT_VERSION}")
if(MSVC)
  target_compile_options(pqrt PRIVATE /W4 /permissive- /EHsc)
else()
  target_compile_options(pqrt PRIVATE -Wall -Wextra -Wpedantic)
endif()
