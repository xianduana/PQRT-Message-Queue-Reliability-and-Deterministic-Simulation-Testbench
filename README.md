# PQRT · 消息队列可靠性与确定性仿真测试台

**Persistent Queue Reliability Testbench（PQRT）** 是项目原有英文名与缩写。英文展示名为 **PQRT · Message Queue Reliability and Deterministic Simulation Testbench**。

## 当前阶段

当前真实队列模式已具备九条可编辑测试路线、进程故障注入、二维任务画布和历史回放。版本记录见 [CHANGELOG](docs/CHANGELOG.md)，首版覆盖缺口见 [MVP 规格第 7.1 节](docs/MVP-spec.md#71-当前实现验证状态)。

v1.0.10 已接入[命令行仿真](#命令行仿真)，可控制单 Broker 的事件顺序、超时、崩溃与恢复。跨层故障规则、按记录重执行与网页仿真控制仍在规划中。

- [主需求与验收](docs/MVP-spec.md#10-消息代理与确定性仿真) 说明两个客户端超时路径为何产生不同重试结果。
- [仿真工作台](docs/UI-spec.md#10-仿真工作台) 包含界面示意、控制状态和交互验收。
- [当前版本操作教程](docs/UI-guide.md) 提供真实队列手动用例。运行产物存放在本地。

## 技术栈与开发环境

| 层次 | 选型 | 作用与范围 |
| --- | --- | --- |
| 队列与仿真 | C++20 标准库 | 复用状态机与日志编解码，计划增加单线程离散事件调度、内存传输与存储模型 |
| 真实持久化 | Windows SDK、Windows API | 文件追加与同步，真实进程恢复验证 |
| 构建与回归 | MSVC x64、CMake 3.24+、CTest | 编译当前程序，计划用 CTest 组织真实与仿真回归 |
| 本机桥接 | Python 3.10+ 标准库 | HTTP、JSON、子进程控制与本地复现包读写。事件选择与虚拟时间由 C++ 管理 |
| Web 界面 | HTML、CSS、原生 JavaScript、浏览器 Web Animations API | 流水线、任务移动与回放。计划用浏览器原生 SVG 绘制时间线和因果连线 |
| 场景与证据 | JSON、UTF-8、现有逐行进程协议 | 计划由桥接处理 JSON，仿真命令另设带版本的消息类型，原队列命令继续兼容 |
| 浏览器 | Microsoft Edge | 交互与无头浏览器验收 |

本地开发沿用 Visual Studio 的「使用 C++ 的桌面开发」工作负载、Windows SDK、CMake 工具、Python 和 Edge。仿真模式的网络与磁盘故障由进程内模型控制，无需额外部署消息服务或数据库。

## 目标

- 被测对象足够小：提交任务、领取带租约的任务、提交完成结果。
- 核心测试闭环：规格定义、确定性轨迹、故障注入、独立判定、失败复现和回归固化；随机生成与反例缩减列为后续增强项。
- 每个结论都能由事件轨迹或重放证据支持。

## 真实模式边界

- 单机、单写者队列 MVP；测试器和被测队列分属两个进程，每次运行使用独立日志与单个队列进程。不实现集群、副本、多写者并发、权限或吞吐基准。
- 使用 C++20、CMake 和带长度/校验值的追加写日志；持久化同步按平台实现。
- 目标表述为“至少一次投递 + 队列内结果幂等写”，不承诺外部业务副作用恰好执行一次（exactly-once）。
- 进程崩溃与掉电不是同一个故障模型；结论需说明故障边界。
- 所有指标在实际运行后再记录，不把计划值写成成绩。

## 当前规格要点

1. 已确认但未完成的任务，故障恢复后最终可再次领取。
2. 同一任务的重复完成请求不会改变队列中首次接受的完成结果；不据此承诺外部业务效果只发生一次。
3. 租约代次单调递增，过期代次不能覆盖新结果。
4. 只有明确达到持久化边界的完成提交，才承诺重启后可见。
5. 日志重复重放不改变最终状态。

完整状态机、接口结果类别和验收条件见 `docs/MVP-spec.md`。实现迭代记录见 `docs/CHANGELOG.md`。

## 构建

需要 C++20 编译器和 CMake 3.24 或更高版本。Windows 下可使用 Visual Studio 的 MSVC 工具链：

```powershell
cmake -S . -B build
cmake --build build --config Release
```

构建产物位于 `build/Release/pqrt.exe`。要生成场景报告，可执行：

```powershell
build\Release\pqrt.exe run --artifacts artifacts\local-run
```

该命令会实际启动子进程并执行可靠性场景；每次运行会写入 `report.json` 与 `replay.txt`。如需保留报告供本地检查，可放在 `docs/reports/`；该目录已加入 Git 忽略规则。

### 运行回归测试

构建 Release 后在项目根目录执行以下命令。完整回归需要在 CMake 配置时可找到 Python 3.10 或更高版本。

```powershell
ctest --test-dir build -C Release --output-on-failure
```

五组测试覆盖共享核心、CLI 场景、仿真调度、UI 流水线后端和日志恢复。命令行报告在 `build/scenario-results/report.json`，流水线记录在 `build/pipeline-results.json`。

### 命令行仿真

在 PowerShell 运行下例。先提交任务 A，再让 W1 和 W2 在时刻 1 同时领取。字段由制表符分隔，文本沿用队列的 Base64 编码。

```powershell
@(
    "SEND 0 0 SUBMIT QQ== eA=="
    "RUN"
    "SEND 1 0 CLAIM VzE= 10"
    "SEND 1 0 CLAIM VzI= 10"
    "STATUS"
    "STEP 9"
    "RUN"
) -replace ' ', "`t" | .\build\Release\pqrt.exe simulate
```

本例 STATUS 列出 8 和 9 两个交付事件。STEP 9 让 W2 先领取，改为 STEP 8 则 W1 先领取。RECEIVE 行展示客户端结果。ID 由注册顺序决定，修改脚本后以 NEXT 为准。

| 命令 | 说明 |
| --- | --- |
| SEND 交付时刻 超时增量 队列命令及参数 | 从现在发送，指定绝对交付时刻。超时 0 表示关闭定时器 |
| STATUS | 输出游标、全局时间、代次、进程状态、已同步记录数、等待数，以及最早时间片的候选事件 |
| STEP [事件ID] | 执行一个候选事件，省略 ID 时选最早注册的候选项 |
| RUN [事件名] | 运行至事件耗尽或指定类型执行前。暂停后用 STEP 放行 |
| UNTIL 目标时刻 | 执行到目标时刻，包含同刻派生事件 |
| CRASH 时刻 / RESTART 时刻 | 安排模拟崩溃或重启，时刻为绝对虚拟时间 |

每条控制命令以 END 收尾。EVENT 行按顺序记录游标、时间、事件 ID、类型、尝试 ID、Broker 代次、已同步记录数与结果。退出程序后仿真数据释放。

## 交互演示台

### 启动

先按上面的[构建步骤](#构建)生成 `build/Release/pqrt.exe`。在仓库根目录打开 PowerShell，启动后端并保留这个窗口。

```powershell
python src/ui/server.py
```

后端启动后，在另一个 PowerShell 窗口运行下面的命令打开前端，或直接访问 [本地演示台](http://127.0.0.1:8765/)。

```powershell
Start-Process 'http://127.0.0.1:8765/'
```

静态前端由 Python 后端一并提供。进页面后，点「启动队列」，后端会启动 `pqrt.exe` 子进程。默认会话是自由操作。要切换预设场景，先选场景，再点「新建演示」和「启动队列」。

如果默认端口已被其他程序使用，可以在后端启动命令后加 `--port 8876`，浏览器对应打开 `http://127.0.0.1:8876/`。如需使用其他位置的队列程序，可加 `--pqrt "D:\path\pqrt.exe"`。

### 关闭

| 要关闭的部分 | 操作 |
| --- | --- |
| 前端页面 | 在浏览器当前标签页按 `Ctrl+W`。后端和当前队列会话仍在运行，重新打开地址可继续查看。 |
| Python 后端和队列子进程 | 回到执行 `python src/ui/server.py` 的 PowerShell 窗口按 `Ctrl+C`，让服务回收自己启动的队列子进程。终端回到提示符后即已退出。 |

如果找不到原来的终端，页面仍可访问时先点一次「新建演示」，让后端回收旧队列。然后在 PowerShell 里按监听端口确认后端进程，再结束它。若用了其他端口，请替换第一行的值。

```powershell
$pqrtPort = 8765
$pqrtListener = Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort $pqrtPort -State Listen -ErrorAction SilentlyContinue
if ($pqrtListener) {
    $pqrtBridge = Get-CimInstance Win32_Process -Filter "ProcessId = $($pqrtListener.OwningProcess)"
    if ($pqrtBridge.CommandLine -match 'src[\\/]ui[\\/]server\.py') {
        Stop-Process -Id $pqrtBridge.ProcessId -Confirm
    }
}
```

会话日志保存在本地 `artifacts/ui/`。第一次使用建议从 [操作教程与手动测试用例](docs/UI-guide.md) 开始，页面功能与验收范围见 [UI 需求设计](docs/UI-spec.md)。

## 目录

- `docs/`：规格、故障模型、设计决策与实验报告
- `src/main.cpp`：进程入口和命令行转发
- `src/app/`：子命令解析与应用分发
- `src/common/`：协议编码、通用错误和平台文本转换
- `src/queue/`：任务状态机与队列服务
- `src/storage/`：持久化日志帧、追加同步和恢复读取
- `src/testbench/`：子进程控制、确定性场景和报告生成
- `src/ui/`：本地 Python 桥接、演示会话和浏览器前端

## 后续展望

PQRT 优先交付请求丢失与响应丢失的对照实验，再扩展到重启、调度改选和确定性重执行。后续可基于复现包自动删减与失败无关的操作，将最短已知失败序列固化为回归用例。
