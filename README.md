# ScopeLab 1.1.5 · Python 3.12 版

## 1.1.5 实时绘图与性能

支持 DSO-X 3034A、DPO4104B、DPO3034。版本升级保留原有仪器驱动、积分公式和文件布局。**首次使用选 CPU、30 FPS，默认启用高负载降帧**。在操作按钮下方可随时选择 OpenGL 并设置 1–120 FPS。绘图与采集独立，完整记录逐条积分、报警并按设置保存。真实漏触发率仍需用实机核验。

Ubuntu 若已用 pyenv 安装 3.12.5，请解压到独立目录后在该目录运行以下命令。

```bash
PYENV_VERSION=3.12.5 bash install_linux.sh
bash start_linux.sh
```

也可激活已有的 Python 3.12 环境运行 `python -m pip install -r requirements.txt` 和 `python main.py`。首次验证可执行 `python check_display.py`，启动时需要强制切回 CPU 可执行 `python main.py --cpu`。软件不需要 uv、CUDA 或 PyOpenGL。

- [绘图与性能、检测显卡和降帧核验](docs/绘图与性能.md)
- [测试记录与未验证项](docs/验证记录.md)
- [软件使用说明](docs/软件使用说明.md)

## 1.1.4 长记录显示优化

全景显示按时间分段保留原始极值和首尾点。积分、游标数值和原始数据导出仍使用完整采样。缩放停止后在后台更新可见段。Ubuntu 可执行 `PYENV_VERSION=3.12.5 bash install_linux.sh`，然后用 `.venv/bin/python probe_visa.py --backend @py` 搜索。USB 需安装 libusb-1.0-0 并有设备权限。

实机复测请比较触发后界面上的四通道读取耗时，移动游标，放大窄脉冲并恢复全景，再核对同一记录的积分和导出点数。此版本未验证实机 USB 速度或触发错误 -222。

## 1.1.3 各通道独立时间轴

同一次冻结采集的各路按自身前导生成时间轴和电压，允许点数、采样间隔和起点不同。各路保留原始采样点，不重采样，不平移。仍验证数据长度、时间递增、共同时间段和读前读后冻结状态。积分窗口必须完整落在对应通道记录内。手动采集后查看运行日志中的 N、dt 和 t0，页面点数和采样率对应触发通道。

如果 AER=0 且未见 Wait Trig，识别为 2.60 及以上固件时，手动模式通过 :RSTate? 复核单次采集 SING 到 STOP 的变化（官方编程指南第 233 页）。早期固件或没有可靠状态依据时仍拒绝可疑记录。请独占控制，采集时不要在面板按停止。初次使用请分别改变输入幅度或脉宽，验证两次波形均与屏幕相符，检查各路时间标记。手动强制不能替代硬件边沿同步精度验证。

出现通信错误时请保留报错及附近的命令、通道、数据长度和固件版本。异常组不参与积分，不跨重连拼接数据。Linux 下仅做软件与模拟测试，USB 实机及 Windows 待测。
Python 版对 DSO-X USB 使用 64 KiB 分块读取。

## 1.1.2 强制采集完成判断

DSO-X 3034A 在本轮运行且已布防时，若上位机发送强制指令后仪器未报错，随后 RUN 位清零，即使 TER=0 也进入四路回读。普通单次和连续仍要求 TER=1。未就绪时提前发出的请求不能单独作为完成证据。每次布防清除上轮标志，读取前后仍检查运行状态和新触发。日志和 measurement.json 的 completion 字段记录判定依据。

这是基于状态的判断，没有唯一硬件记录号。请独占仪器，采集时勿按面板停止或用第二个程序控制。首次测试用两种不同的已知低压信号分别手动强制，对照面板确认第二次记录随输入改变，检查历史中出现两条对应的新事件。已在 Linux 用模拟应答复现并验证，仍需本机实测。

## 1.1.1 手动强制等待修复

先停止采集，确认连接的型号和序列号，再点一次 **手动强制**。在 DSO-X 3034A 上，软件接受 AER 事件或 OPER 的 Wait Trig 位。在仍处于 RUN 且 350 ms 未见就绪时尝试发送一次强制指令。若首次请求早于就绪且随后才观察到就绪，允许再发一次。不会重复布防。每次发出后检查仪器错误队列。单次和连续模式均不自动强制。

查看 **运行日志** 中的 OPER、AER、发送次数和仪器错误。等待上限取 10 秒和 I/O 超时设置中的较大值，在每次轮询返回时检查。长时基可调大 I/O 超时后重连。超时不写入旧波形。已在 Linux 下做模拟验证，真实仪器和 Windows 待测。

支持 Agilent / Keysight **DSO-X 3034A** 和 Tektronix **DPO4104B、DPO3034**。保留四路同步采集、三路积分、历史、报警和数据导出。

**3034A 快速连接**　具备 DSOXLAN 网口时，选 **DSO-X LAN · 5025**，填示波器 IP 后点 **连接**。USB 请接后面板 USB Device，选 **VISA · LAN / USB**。两种连接均可直接获取 PNG。详见[DSO-X 3034A 的 IP 设置、USB 连接和实机验收](docs/DSOX3034A.md)。

本包提供源码与构建脚本。已完成 Linux 模拟和回环测试，尚未连接真实仪器，未在 Windows 上构建或验证。

## 快速开始

| 环境 | 安装 | 启动 |
| --- | --- | --- |
| Windows 10/11 | 安装 64 位 Python 3.12，双击 `install_windows.bat` | 双击 `start_windows.bat` |
| Linux 桌面 | 准备 Python 3.12 和 venv，执行 `bash install_linux.sh` | `bash start_linux.sh` |

也可以在已激活的 Python 3.12 虚拟环境中直接运行以下命令。测试需要改装 `requirements-dev.txt`。

```bash
python -m pip install -r requirements.txt
python main.py
```

首次启动默认连接模拟示波器。点击 **单次触发**，检查 CH2、CH3、CH4 的波形与积分。点击 **历史 · 趋势 · 报警 → 查询** 查看保存的结果。

- [中文使用说明](docs/软件使用说明.md)
- [LAN、USB 连接与实机验收](docs/仪器连接与实机验收.md)
- [架构、积分定义与测试范围](docs/开发与验证.md)

Windows 双击 `build_windows.bat` 可生成 `dist\DPOScopeLab\DPOScopeLab.exe`。分发时保留整个 `DPOScopeLab` 文件夹。有需要时在目标机安装系统 VISA 驱动。
