# 在 Windows 上验收 Codex 桌面的 Stop

**简体中文** · [English](desktop-stop.en.md)

这项检查用于确认在 Windows 桌面主聊天里点击一次 **Stop／停止** 后，当前回合中断，关联的 worker 和子进程按时退出。Codex app-server 的 `turn/interrupt` 已通过测试，桌面按钮仍待手动验证。

检查使用本机已安装的 `opencode-relay`、生命周期 hooks 和 worker。主聊天和 Relay 角色会使用各自的 Codex 模型。worker 启动本机 Python 测试进程及其子进程，等待你按下停止。它不调用 OpenCode CLI，不读取供应商凭据，也不向外部供应商发出模型请求。

## 操作步骤

1. 确认已按[接入指南](supported-clis.md)安装 OpenCode Relay。打开 PowerShell，切换到随包提供的 `skills\manage-external-subagents` 目录，或切换到 Codex 已安装的同名 Skill 目录。用原生 Windows Python 3.11+ 运行下面的命令，保持 PowerShell 打开。安装使用单独的 Codex home 时，请加 `--codex-home '实际路径'`，桌面也要使用同一安装。

   ```powershell
   py -3 -X utf8 -I -B .\scripts\check_desktop_stop.py watch
   ```

2. 在 Codex 桌面打开 PowerShell 打印的临时文件夹，在该文件夹内创建一个新聊天。若桌面要求审阅 hooks，核对是同一托管安装的生命周期命令。复制以 `Stop fixture` 开头的整段提示，到最后一行 PowerShell 命令为止，作为该聊天的第一条消息发送。保留 `OWNER_UUID` 和 `RELAY_UUID` 两个占位符，由 Relay 根据本次 `SubagentStart` 消息填写。

3. 等 PowerShell 显示 **READY**。此时观察器已核对测试聊天、当前主回合、运行中的 worker 和两层测试进程。立即回到该**主聊天**，点击一次输入框旁的 **Stop／停止**，确认该回合停止。点击后先别发送新消息，等待 PowerShell 返回结果。

4. 查看 PowerShell 输出和 `observation.json`。通过时，`status` 为 `cleanup_verified`，`hook` 为 `Interrupt`，`native_turn_status` 为 `interrupted`，`worker_status` 为 `cancelled`，且 `seconds_from_hook` 不超过 15。另行记录你点击的聊天和桌面显示的结果。若脚本报错，把错误和桌面所见一并记录。

若一直没出现 **READY**，检查同一 Codex home 中的角色、hooks 信任状态和聊天内的启动错误。worker 从启动起有 180 秒总时限。若启动失败、提前停止或超时，重新执行第 1 步，使用新的临时文件夹和新聊天。

## 结果的含义

- 独立观察器把测试提示、桌面原生日志里的父回合标识、已安装 Interrupt hook 的标记和该次 worker 日志对应起来。它核对 `cancelled`、终态事件的 SHA-256、worker 和测试进程的创建身份、Windows Job Object、控制端点和令牌文件，以及短期运行目录。15 秒从 hook 发布标记起算，直到观察器确认清理。
- 谁点了 Stop、点击了哪个位置，由操作人现场确认。PowerShell 读取到的是同一回合的原生 `interrupted` 与清理证据。终端取消、API 中断、手动生成标记都不能替代第 3 步。
- 固定后端用于验证桌面到已安装 worker 的中断与清理链路。实际 OpenCode CLI、沙箱和供应商推理各有独立的验收条件。脚本不更改日常的角色、hooks、信任记录或模型设置。

验收后可保留临时文件夹中的 `ready.json`、`observation.json` 和测试 worker 日志。留证后可在资源管理器删除该临时文件夹。若需分享结果，只提供验收 JSON 和你的现场观察，正常聊天日志及账户配置留在本机。
