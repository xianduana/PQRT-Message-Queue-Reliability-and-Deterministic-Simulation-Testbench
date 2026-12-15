# 实现迭代记录

仅记录 coding 阶段已实际完成的 update / fix；需求讨论和计划不记入本文件。

## 版本与迭代规则

- 首个 coding 迭代记为 `v1.0.1`；之后每次完成并核验一个 coding 迭代，依次递增 patch 版本：`v1.0.2`、`v1.0.3`……
- 每个版本只列实际变更点，按 `Added`（新增）、`Changed`（修改）、`Fixed`（修复）分组；没有对应变更类型时省略该组。
- 每条只描述用户可检查的变更，并链接相关文件或测试/验证证据；不把计划、未完成工作或未实测结果写成已完成。

## 更新列表

### v1.0.18

#### Added

- [仿真工作台](../src/ui/static/sim.html) 提供 13 条预设、表单编排、断点、同刻竞争选择、四泳道事件时间线、任务画布、只读回放、首差异定位和复现包导入导出。
- [HTTP 桥接](../src/ui/simulation.py) 管理独立仿真进程，按运行 ID 和执行游标拒绝过期操作。新增 [HTTP 契约](../tests/workbench_contract.py) 与 [Edge 验收](../tests/workbench_browser.py)。

#### Changed

- 参考模型支持丢包等待期间重启、指定损坏帧及客户端预期断言。复现包仍使用模型兼容标识 1.0.17。

### v1.0.17

#### Added

- [批内重启场景](../examples/inflight.json) 覆盖同步后应用前崩溃、旧回调失效、收件箱清空、跨代请求丢弃与旧响应迟到。
- [Broker 采样](../src/sim/broker.cpp) 与[事件调度](../src/sim/scheduler.cpp) 输出逐事件任务、存储、候选及父事件证据。
- [时间线和复现包](../src/testbench/artifacts.py) 支持版本、摘要及调度校验，重新执行后输出对齐结果和首差异。

#### Changed

- [独立判定](../src/testbench/oracle.py) 逐帧检查可见任务和本地时间。[契约测试](../tests/oracle_contract.py) 增加跨代恢复、导入拒绝和快照篡改验证。

### v1.0.16

#### Added

- [组合场景](../examples/cross-layer.json) 串联领取竞争、响应丢失、客户端超时、两次崩溃恢复、重领和旧代次拒绝。
- [契约测试](../tests/oracle_contract.py) 核对四次同步、三处篡改定位、跨客户端超时顺序和批次时间边界。

#### Changed

- [参考模型](../src/testbench/reference.py) 支持每条批内请求独立配置传输规则与超时，按虚拟时刻和注册号处理延迟续投、响应副本和超时。

### v1.0.15

#### Added

- [参考模型](../src/testbench/reference.py) 支持同刻 BATCH，独立指定请求交付和响应接收顺序，按尝试核对响应、同步计数和终态。
- 新增[竞争示例](../examples/competition.json)与[自动验收](../tests/oracle_contract.py)，覆盖双人四种排列、三人争两项、旧代次拒绝、错误轨迹和无效排列。

### v1.0.14

#### Added

- [传输参考模型](../src/testbench/network.py) 支持请求和响应丢失、延迟响应、复制响应、超时及同刻先后选择。
- 新增[同刻调度示例](../examples/network.json)与[离线篡改、重试、跨层故障测试](../tests/oracle_contract.py)。

#### Changed

- [场景编译器](../src/testbench/reference.py) 分别跟踪注册号和执行游标。[判定器](../src/testbench/oracle.py) 核对传输规则、暂停位置及迟到响应字段。

### v1.0.13

#### Added

- [串行参考模型](../src/testbench/reference.py) 独立推导任务状态、租约、预期响应和存储边界，运行结束自动补充查询。
- [判定器](../src/testbench/oracle.py) 支持实际运行和离线核对，输出场景、命令、轨迹与报告。失败时定位首个可证实的字段差异。
- [契约测试](../tests/oracle_contract.py) 覆盖错误结果、缺失证据、五种存储故障、租约截止点、重启恢复与终态校验。

### v1.0.12

#### Added

- [仿真存储](../src/sim/storage.cpp) 支持半帧崩溃、未同步尾帧保留或丢弃、同步失败和完整帧损坏，提供字节边界及规则命中查询。
- [仿真契约测试](../tests/simulation_contract.py) 增加残尾修复、恢复后重试、损坏偏移和未命中规则校验。

#### Changed

- [真实日志](../src/storage/journal.cpp) 与仿真模式共用[帧编码及恢复校验](../src/storage/frames.cpp)。[Broker](../src/sim/broker.cpp) 在同步失败时停止服务并通过传输层反馈结果未知。

### v1.0.11

#### Added

- [仿真传输层](../src/sim/transport.cpp) 支持按尝试与投递序号丢弃、延迟和复制请求或响应。新增基础响应延迟、故障命中轨迹和规则检查。
- 主规格第 4 节补充传输实现图，UI 规格同步事件含义。README 提供两种提交超时的复现命令。

#### Verified

- Windows MSVC Release 下 CTest 五组通过。SIM-01 与 SIM-02 均在 t=5 超时，重试分别返回 CREATED 与 DUPLICATE，最终结果均为 done。另验证副本延迟、跨重启迟到、重复响应和规则冲突。

### v1.0.10

#### Added

- 新增 [命令行仿真](../README.md#命令行仿真) 与单 Broker 事件循环，支持同刻改选、单步、断点、虚拟时间推进、客户端超时、模拟崩溃及恢复。
- 主规格第 2、3 节补充真实队列和仿真路径的开发架构图。

#### Verified

- MSVC Release 下 CTest 五组通过。[仿真契约测试](../tests/simulation_contract.py) 验证两个工作者交换交付顺序、每种顺序三次轨迹一致、同步前后恢复差异、迟到响应及非法调度拒绝。

### v1.0.9

#### Changed

- 抽出 [QueueCore](../src/queue/core.cpp)，命令判定生成候选事件，实时提交和恢复共用事件应用规则。
- [真实队列运行层](../src/queue/runtime.cpp) 通过时钟、串行调度、行传输和事件存储接口处理请求。日志目录创建失败时返回 OUTCOME_UNKNOWN 并停止服务。

#### Added

- 新增 [核心契约](../tests/core_contract.cpp)、[日志恢复](../tests/recovery_contract.py) 和 [流水线回归](../tests/pipeline_contract.py)，与原 CLI 场景统一由 CTest 调用。

#### Verified

- Windows MSVC Release 下 CTest 4/4 通过，含 CLI 9/9 和 UI 流水线后端 9/9。重构前生成的八份日志与新版本逐字节相同，副本连续恢复两次保持一致。写入前崩溃场景未创建日志文件。

### v1.0.8

#### Added

- 流水线画板改为二维任务画布。任务用标记表示，可按查询确认的状态在入口、待领取队列、工作区、完成区之间移动。
- 新增单步及整条路线的回放，支持暂停、逐帧、进度拖动和调速。将实际查询快照关联到事件，用于还原进程退出前后的任务位置。[UI 需求设计](UI-spec.md#92-执行和查看证据)

#### Verified

- 九条预设均通过真实队列验证。使用 Edge 验证入队动画、领取和完成、逐帧与连续回放、暂停及崩溃后的快照恢复，并检查回放期间没有发送队列请求。

### v1.0.7

#### Added

- 新增流水线测试工作台。提供九条可编辑预设，可自行组合队列操作和断言，支持单步、连续运行及暂停。
- 流程图节点可查看当步的任务画板、断言差异、进程退出和原始响应。每次运行使用独立日志，草稿保存在本地浏览器。[UI 需求设计](UI-spec.md#9-流水线测试)

#### Verified

- 九条流水线预设和原有九条 CLI 场景均在本机 MSVC Release 队列上通过。使用 Edge 验证自定义多任务路线、单步和暂停、故障恢复快照、失败断言及手动演示隔离。

### v1.0.6

#### Added

- 交互演示台新增多任务画板，按 Ready、Leased、Done 展示任务。点击卡片切换详情和操作字段，执行轨迹可按任务筛选。[UI 需求设计](UI-spec.md)

#### Changed

- 推进逻辑时间和重启后批量查询当前会话的已知任务，更新画板。队列退出时把已有状态标记为上次查询结果。

#### Verified

- MSVC Release 构建通过，原有 CLI 场景 9/9 通过。Edge 无头浏览器验证 4 条界面流程，包括三列同时展示、卡片切换、轨迹筛选、重复提交、多个租约到期、重启刷新、新会话隔离及原有租约和故障流程。

### v1.0.5

#### Added

- 在 [`src/ui/`](../src/ui/) 增加本地交互演示台，通过 Python 标准库控制真实 PQRT 子进程，展示任务状态、响应原文、执行轨迹及场景判定。
- 增加自由操作、租约到期与旧代次拒绝、提交故障与恢复场景。提交故障场景可选择五个窗口，并在重启后用原参数重试。[UI 需求设计](UI-spec.md)

#### Changed

- README 补充演示台启动方式和代码目录，本地 Python 缓存加入 Git 忽略规则。[README](../README.md#交互演示台)

#### Verified

- Windows 下 MSVC Release 构建通过。真实队列 HTTP 集成验证通过 7 组场景，包括正常流转和重启、租约边界、五个故障窗口。
- Edge 无头浏览器通过 3 条界面流程，包括正常流转和刷新、到期后旧代次拒绝、同步后响应前退出并恢复及重试。

### v1.0.4

#### Changed

- 场景前缀断言现在保留完整实际响应到轨迹中，避免恢复查询结果被截断；报告证据更完整。[`runner.cpp`](../src/testbench/runner.cpp)
- 根据本次运行更新 MVP 规格、README 和场景报告链接，并记录尚未覆盖的验收项。[`MVP-spec.md`](MVP-spec.md)、[`README.md`](../README.md)

#### Verified

- MSVC Release 编译通过；场景编排器 9 个场景通过、0 个失败。机器报告和轨迹保存在本地 `docs/reports/run-v1.0.4/`，按项目约定不纳入 Git。

### v1.0.3

#### Changed

- 将原先集中在单个 `src/main.cpp` 的实现按职责拆分至 `app/`、`common/`、`queue/`、`storage/`、`testbench/`；`main.cpp` 现在只做参数转码和命令分发入口。[`src/`](../src/)
- 将日志帧追加、同步、校验和不完整尾部修复封装为 `storage::Journal`，队列状态机通过该接口读写事件。[`src/storage/journal.hpp`](../src/storage/journal.hpp)、[`src/queue/server.cpp`](../src/queue/server.cpp)
- 更新 CMake 源文件清单、README 项目结构及实现决策记录，项目版本更新为 `1.0.3`。[`CMakeLists.txt`](../CMakeLists.txt)、[`README.md`](../README.md)、[`0001-implementation-baseline.md`](decisions/0001-implementation-baseline.md)

#### Fixed

- 避免日志恢复错误被重复添加 `RECOVERY_ERROR` 前缀，保留单一、稳定的启动错误类别。[`src/queue/server.cpp`](../src/queue/server.cpp)

#### Verified

- 使用本机 MSVC/CMake 完成 Release 编译；随后运行场景编排器得到 9 个场景通过、0 个失败。运行产物只保存在本地，不纳入 Git；完整场景摘要与边界见当前 [`MVP 需求规格`](MVP-spec.md) 第 7.1 节。

### v1.0.2

#### Changed

- 为 `src/main.cpp` 的队列、日志、编码、子进程控制及场景编排等函数补充中文注释，说明输入、输出和关键处理逻辑；CRC32、UTF-8 校验、Base64 和日志帧格式等算法也标明了核心步骤。
- 将 CMake 项目版本更新为 `1.0.2`，构建报告会随版本配置输出对应版本号。

### v1.0.1

#### Added

- 新增 C++20 队列进程：支持任务提交、租约领取、逻辑时间推进、完成提交、查询，以及长度和 CRC32 校验的追加日志恢复。[`server.cpp`](../src/queue/server.cpp)、[`journal.cpp`](../src/storage/journal.cpp)
- 新增独立进程场景编排器，覆盖基础契约、租约代次 fencing、进程重启和持久化故障注入；支持输出 JSON 报告和可读重放轨迹。[`runner.cpp`](../src/testbench/runner.cpp)
- 新增 CMake 构建配置与实现决策记录。[`CMakeLists.txt`](../CMakeLists.txt)、[`0001-implementation-baseline.md`](decisions/0001-implementation-baseline.md)

#### Changed

- 更新 README，记录当前实现状态、构建方式和场景运行入口。[`README.md`](../README.md)

#### Fixed

- 修正“同步后、响应前”故障场景的目标操作，使场景在 Submit 的持久化同步点触发进程退出。[`runner.cpp`](../src/testbench/runner.cpp)

#### Verified

- 使用本机 MSVC 和 CMake 完成编译；尚未运行场景编排器，因此不记录任何场景测试结论。
