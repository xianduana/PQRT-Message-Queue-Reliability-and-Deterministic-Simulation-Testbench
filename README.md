# PQRT · 消息队列可靠性与确定性仿真测试台

**Persistent Queue Reliability Testbench（PQRT）** 是项目原有英文名与缩写。英文展示名为 **PQRT · Message Queue Reliability and Deterministic Simulation Testbench**。

## 当前阶段

当前真实队列模式已具备九条可编辑测试路线、进程故障注入、二维任务画布和历史回放。版本记录见 [CHANGELOG](docs/CHANGELOG.md)，首版覆盖缺口见 [MVP 规格第 7.1 节](docs/MVP-spec.md#71-当前实现验证状态)。

v1.0.18 的[命令行仿真](#命令行仿真)支持单 Broker 事件调度、超时、崩溃恢复和请求/响应的丢弃、延迟、复制，也支持字节级存储故障、[串行场景独立判定](#串行场景独立判定)和[多客户端竞争](#多客户端竞争)。命令行支持[按记录重执行](#批内崩溃与按记录重执行)。启动服务后打开[仿真工作台](http://127.0.0.1:8765/sim)，可编辑 13 条预设并逐事件观察队列。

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

### 复现两种提交超时

在 PowerShell 中运行以下对照实验。第一次丢弃请求，第二次丢弃响应。观察 RECOVER 的已同步记录数、TIMEOUT 时刻与重试的 RECEIVE 行。

```powershell
foreach ($side in 'REQUEST','RESPONSE') {
    @(
        "FAULT loss $side 1 1 DROP 0 REQUIRED"
        "RESPONSE_DELAY 1"
        "SEND 1 5 SUBMIT QQ== cGF5bG9hZA=="
        "CRASH 3"
        "RESTART 4"
        "UNTIL 5"
        "RESPONSE_DELAY 0"
        "SEND 6 5 SUBMIT QQ== cGF5bG9hZA=="
        "RUN"
        "FAULTS"
    ) -replace ' ', "`t" | .\build\Release\pqrt.exe simulate
}
```

FAULT 参数依次为唯一规则名、方向、尝试 ID、投递序号、动作、延迟量和 REQUIRED 或 OPTIONAL。DROP 的延迟量为 0，DELAY 为正整数，COPY 为副本的非负延迟。RESPONSE_DELAY 设定之后生成的响应的基础交付延迟。FAULTS 查看必需规则的命中情况。示例中的超时都发生在 t=5，重试应依次返回 CREATED 和 DUPLICATE。

### 对照实验 · 同步失败后任务还在吗

在项目根目录运行以下 PowerShell。每轮使用独立的仿真进程，先提交任务 A，再重启、查询并重试。

```powershell
foreach ($mode in "SYNC_ERROR_KEEP", "SYNC_ERROR_DROP") {
    @(
        "STORE_FAULT 1 $mode"
        "SEND 0 0 SUBMIT QQ== eA=="
        "RUN"
        "RESTART 0"
        "RUN"
        "STORAGE"
        "SEND 0 0 QUERY QQ=="
        "RUN"
        "SEND 0 0 SUBMIT QQ== eA=="
        "RUN"
        "FAULTS"
    ) | ForEach-Object { $_ -replace " ", "`t" } | .\build\Release\pqrt.exe simulate
}
```

看 RECEIVE 行。两轮首次都返回 OUTCOME_UNKNOWN。KEEP 保留完整尾帧，后续返回 FOUND、DUPLICATE。DROP 丢弃尾帧，后续返回 NOT_FOUND、CREATED。

- STORE_FAULT 在 SEND 之前绑定尝试编号，每次尝试最多一条规则。还可选择 PARTIAL_CRASH（半帧）、CRASH_KEEP 或 CRASH_DROP（完整帧同步前崩溃）。
- STORAGE 输出可见、保留、已同步及最近一次恢复截断的字节数。FAULTS 汇总传输和存储规则命中情况。
- 停机时可用 CORRUPT 1 翻转第一帧正文的一位，再重启检查 RECOVERY_ERROR。记录从 1 开始编号。

### 串行场景独立判定

在项目根目录使用 Python 3.10+ 执行。每次使用新目录，保留上一次的证据。

```powershell
$out = "artifacts/oracle-$(Get-Date -Format yyyyMMdd-HHmmss-fff)"
python -B src/testbench/oracle.py examples/oracle.json --exe build/Release/pqrt.exe --out $out
python -B src/testbench/oracle.py "$out/case.json" --trace "$out/trace.tsv" --out "$out-offline"
```

第一条命令运行 Broker，第二条仅核对保存的轨迹。两次预期均为 PASS、43 个事件。输出目录包含场景 case.json、仿真输入 commands.tsv、原始轨迹 trace.tsv 和判定 report.json。退出码 0、1、2 分别表示通过、断言失败、无法判定。

[示例](examples/oracle.json) 每行一步，时间为绝对虚拟时刻，业务参数直接填文本。要测试同步失败，可把场景改成以下两步，判定器将在重启后自动查询 A。

```json
[
  [0, "SUBMIT", "A", "payload", {"fault": "SYNC_ERROR_KEEP"}],
  [1, "RESTART"]
]
```

### 对照实验 · 响应与超时同时发生

```powershell
$out = "artifacts/network-$(Get-Date -Format yyyyMMdd-HHmmss-fff)"
python -B src/testbench/oracle.py examples/network.json --exe build/Release/pqrt.exe --out $out
Get-Content "$out/trace.tsv" | Select-String "TIMEOUT|LATE|PAUSED|RECEIVE_RESUME"
```

[场景](examples/network.json) 先丢弃提交响应并重试，再交换两次查询的同刻执行顺序。预期 PASS，共 27 个事件。第三次尝试超时，迟到响应标为 LATE。第四次先接收，定时器取消。

在业务步骤末尾的 JSON 对象中设置以下选项。

| 字段 | 可选值与含义 |
| --- | --- |
| network | DROP_REQUEST、DROP_RESPONSE、DELAY_RESPONSE 或 COPY_RESPONSE，每次尝试至多一种 |
| timeout | 从本步发送时刻算起，默认 0 关闭。丢包时必须大于 0 |
| delay | 延迟响应时为正整数，复制时为副本延迟，可为 0 |
| first | 只在响应延迟等于正超时时指定，TIMEOUT 默认先超时，RECEIVE 先交付 |

每步排空后才开始下一步，后续时间要计入延迟和超时。
### 多客户端竞争

[示例](examples/competition.json) 先提交 A，再让 W1 和 W2 同时领取。以下命令在项目根目录运行。

```powershell
$out = "artifacts/competition-$(Get-Date -Format yyyyMMdd-HHmmss-fff)"
python -B src/testbench/oracle.py examples/competition.json --exe build/Release/pqrt.exe --out $out
Get-Content "$out/trace.tsv" | Select-String "CLAIMED|NO_READY_TASK|LEASED|SYNC"
```

预期 PASS，共 22 个事件。W2 先交付并取得租约，W1 先收到 NO_READY_TASK。终态查询显示持有者 VzI=（W2），代次 1，截止时刻 11。全程两次同步，分别对应提交和领取。

BATCH 的请求列表至少包含两条业务操作。deliver 和 receive 分别控制交付和接收，取值必须是从 1 开始的完整排列。默认按声明顺序交付，默认按交付顺序接收。把示例的 deliver 改成 [1, 2]，领取者应变成 W1。仅交换 receive 不改变领取者。每条请求可独立配置 network、timeout、delay。丢包要求正超时。批内同刻超时优先，不接受 first 或存储故障，可在批次之间重启，或使用下文的同步后崩溃点。

### 竞争与故障组合验证

在项目根目录运行[组合场景](examples/cross-layer.json)，再离线核对同一份轨迹。

```powershell
$out = "artifacts/cross-layer-$(Get-Date -Format yyyyMMdd-HHmmss-fff)"
python -B src/testbench/oracle.py examples/cross-layer.json --exe build/Release/pqrt.exe --out $out
python -B src/testbench/oracle.py "$out/case.json" --trace "$out/trace.tsv" --out "$out-offline"
Get-Content "$out/trace.tsv" | Select-String "DROPPED|TIMED_OUT|FOUND|STALE_LEASE|STORAGE"
```

两轮预期均为 PASS、55 个事件。先看游标 23，W1 已超时，A 仍为 LEASED。游标 30 显示重启后 A 恢复 READY。W2 重领后，测试台主动注入旧代次请求，游标 41 应返回 STALE_LEASE。游标 55 验证第二次重启后仍为 DONE、代次 2、结果 ZG9uZQ==（done）。

### 批内崩溃与按记录重执行

重新编译后，在项目根目录运行 [inflight.json](examples/inflight.json)。批内 crash_after_sync 选中第 2 条请求，在 B 已同步但尚未应用时模拟崩溃，并在同一虚拟时刻重启。D 通过 deliver_after 延迟到重启后交付。

```powershell
$out = "artifacts/inflight-$(Get-Date -Format yyyyMMdd-HHmmss-fff)"
python -B src/testbench/oracle.py examples/inflight.json --exe build/Release/pqrt.exe --out $out
python -B src/testbench/oracle.py "$out/replay.json" --exe build/Release/pqrt.exe --out "$out-rerun"
Get-Content "$out-rerun/alignment.json"
Get-Content "$out/trace.tsv" | Select-String "INVALIDATED|DROPPED|LATE|RECOVER"
```

预期两次 PASS，各 63 个事件，match 为 true。游标 21 恢复 A、B，22 旧回调失效，24 旧请求丢弃，28 收到迟到的旧响应。timeline.json 包含每个事件后的实际快照，report.json 给出判定。只读查看历史无需启动 Broker。用 replay.json 和 --exe 会新建进程重执行，用 case.json 和 --trace 仅离线核对原轨迹。复现包包含任务内容和结果，请按原始数据管理。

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

### 仿真工作台快速体验

保持上面的 Python 服务运行，进入 [仿真工作台](http://127.0.0.1:8765/sim)。选择 SIM-02，点击「创建运行」，保留默认的「同步确认 后」断点。

1. 点击「运行到断点」。游标 4 已同步一条记录，A 尚未出现在任务表。
2. 点击「下一事件」。游标 5 执行 APPLY，A 进入待领取区。
3. 将目标时刻设为 2，点击「推进至 t」。游标 7 响应丢失。切换到客户端视图，首次请求仍在等待。
4. 点击「运行到底」。检查重试返回 DUPLICATE，最终判定 PASS。拖动历史进度条可查看旧快照。导出复现包再导入会新建进程并对齐轨迹。

SIM-03 先点「下一步」完成提交，再在候选区选择先交付者。SIM-08 故意设置错误预期，点击首差异后可复制编辑，把重试预期改为 DUPLICATE 再运行。SIM-08B 的必需故障未命中，应为 INCONCLUSIVE。

日常使用只需已有的 Python 和编译产物。可选浏览器回归使用 Edge 和 Python Playwright，安装后执行 `python -B tests/workbench_browser.py`。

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

PQRT 已支持请求与响应丢失对照实验、批内重启和命令行确定性重执行。后续可基于复现包自动删减与失败无关的操作，将最短已知失败序列固化为回归用例。
