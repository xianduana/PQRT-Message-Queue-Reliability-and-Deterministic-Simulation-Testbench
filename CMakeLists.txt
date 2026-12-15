cmake_minimum_required(VERSION 3.24)
project(PQRT VERSION 1.0.18 LANGUAGES CXX)

add_library(pqrt_core STATIC src/common/protocol.cpp src/queue/core.cpp src/queue/runtime.cpp)
target_compile_features(pqrt_core PUBLIC cxx_std_20)
target_include_directories(pqrt_core PUBLIC src)

add_executable(pqrt
  src/main.cpp
  src/app/cli.cpp
  src/common/platform.cpp
  src/queue/server.cpp
  src/sim/scheduler.cpp
  src/sim/transport.cpp
  src/sim/storage.cpp
  src/storage/frames.cpp
  src/sim/broker.cpp
  src/storage/journal.cpp
  src/testbench/runner.cpp
)
target_link_libraries(pqrt PRIVATE pqrt_core)
target_compile_definitions(pqrt PRIVATE PQRT_VERSION="v${PROJECT_VERSION}")
if(MSVC)
  target_compile_options(pqrt_core PRIVATE /W4 /permissive- /EHsc)
  target_compile_options(pqrt PRIVATE /W4 /permissive- /EHsc)
else()
  target_compile_options(pqrt PRIVATE -Wall -Wextra -Wpedantic)
endif()

include(CTest)
if(BUILD_TESTING)
  add_executable(core_contract tests/core_contract.cpp)
  target_link_libraries(core_contract PRIVATE pqrt_core)
  add_test(NAME core.contract COMMAND core_contract)
  add_test(NAME queue.scenarios COMMAND pqrt run --artifacts "${CMAKE_CURRENT_BINARY_DIR}/scenario-results")
  find_package(Python3 3.10 COMPONENTS Interpreter QUIET)
  if(Python3_Interpreter_FOUND)
    add_test(NAME sim.contract COMMAND "${Python3_EXECUTABLE}" -B
      "${CMAKE_CURRENT_SOURCE_DIR}/tests/simulation_contract.py" $<TARGET_FILE:pqrt>)
    add_test(NAME oracle.contract COMMAND "${Python3_EXECUTABLE}" -B
      "${CMAKE_CURRENT_SOURCE_DIR}/tests/oracle_contract.py" $<TARGET_FILE:pqrt>)
    add_test(NAME ui.workbench COMMAND "${Python3_EXECUTABLE}" -B
      "${CMAKE_CURRENT_SOURCE_DIR}/tests/workbench_contract.py" $<TARGET_FILE:pqrt>)
    add_test(NAME ui.pipelines COMMAND "${Python3_EXECUTABLE}" -B
      "${CMAKE_CURRENT_SOURCE_DIR}/tests/pipeline_contract.py" $<TARGET_FILE:pqrt>)
    add_test(NAME queue.recovery COMMAND "${Python3_EXECUTABLE}"
      "${CMAKE_CURRENT_SOURCE_DIR}/tests/recovery_contract.py" $<TARGET_FILE:pqrt>)
  else()
    message(STATUS "Python 3.10+ unavailable, skipping Python contract tests")
  endif()
endif()
