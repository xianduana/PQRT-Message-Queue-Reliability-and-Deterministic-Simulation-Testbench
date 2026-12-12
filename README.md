# 持久化队列可靠性测试台

**英文名称：**Persistent Queue Reliability Testbench  
**英文缩写：**PQRT

本项目的首版范围称为 MVP（Minimum Viable Product，最小可行产品）；MVP 是阶段/范围名称，不是项目名称。MVP 与小型 Demo 有交集，但不等同：MVP 要以最小范围验证完整的核心使用价值；Demo 主要用于展示功能或概念。

构建一个最小的持久化任务队列，并围绕投递、租约、结果幂等和崩溃恢复设计可判定、可复现的可靠性测试。

## 当前阶段

首轮实现和验证正在进行。v1.0.4 已通过 MSVC Release 编译，当前已实现的 9 个确定性场景全部通过；规格仍有未覆盖验收项，不能据此宣称 MVP 全部完成。详见 [`MVP 需求规格`](docs/MVP-spec.md) 第 7.1 节。场景报告保存在本地 `docs/reports/` 目录，不纳入 Git。

v1.0.5 增加 [交互演示台](#交互演示台)。界面调用真实队列，可逐步查看任务状态和故障恢复证据。

v1.0.6 增加多任务画板，按状态展示同一会话里的任务，点击卡片可查看详情及相关轨迹。

## 目标

- 被测对象足够小：提交任务、领取带租约的任务、提交完成结果。
- 核心测试闭环：规格定义、确定性轨迹、故障注入、独立判定、失败复现和回归固化；随机生成与反例缩减列为后续增强项。
- 每个结论都能由事件轨迹或重放证据支持。

## 初步边界

- 单机、单写者队列 MVP；测试器和被测队列分属两个进程，同时最多运行一个队列进程。不实现集群、副本、多写者并发、权限或吞吐基准。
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

下一步优先补齐 [MVP 需求规格第 7.1 节](docs/MVP-spec.md#71-当前实现验证状态) 中尚未覆盖的场景，验证队列能否拒绝同一任务 ID 下的不同提交内容，以及同一租约下相互冲突的完成结果。日志恢复测试还需验证两种不同的处理方式。若最后一条记录写入中断，队列应截断残缺部分并恢复此前的任务。若一条完整记录校验失败，队列应拒绝启动并报告错误。

后续可以用固定随机种子生成可复现的操作序列，组合任务领取、租约到期、进程退出和重启等事件，由独立的参考状态机逐步核对队列响应。发现偏差后，测试台可自动删减无关步骤，将仍能复现问题的短序列保存为回归用例。多任务画板也可增加逐步回放功能，标出实际状态首次偏离预期的任务和操作，方便定位问题。
