# 室内设计助理 v1.1

[中文使用手册](使用手册.md) · [工作流图](docs/workflow-v1.1.png) · [MIT 许可证](LICENSE)

面向室内设计团队的 Windows 网页工作台。设计师可以上传底图、整理需求、生成和修改平面方案、确认草图，并用 AutoCAD 2025 简体中文版生成和复核可编辑 DWG。完整阶段说明见同目录的《室内平面设计Agent框架完整方案_v1.1.txt》。

## 在工作站启动

1. 安装 AutoCAD 2025 简体中文版，用运行工作台的 Windows 账号启动一次，确认公制模板可用。方案生成需要本机可用且已登录的 Codex CLI。底图预览和跨工作区客户端使用 Microsoft Edge。
2. 安装 Python 依赖。启动器优先使用 Codex 自带的 Python，可在仓库目录打开 PowerShell 执行下列命令。如果启动器使用系统 Python，请使用 `py -3 -m pip install -r requirements.txt`。

   ```powershell
   & "$env:USERPROFILE\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -m pip install -r requirements.txt
   ```

3. 将 `codex-skills` 下各目录的内容合并到当前用户的 `%USERPROFILE%\.codex\skills` 同名目录。设置了 `CODEX_HOME` 时使用该目录下的 `skills`。其中 `pingmiansheji-1` 目录提供工作台使用的两份制图校核资料。
4. 双击「启动绘图工作台.cmd」，在本机打开 `http://127.0.0.1:8765/`，注册自己的账号。需要管理成员时，在主机上运行「设置工作台管理员.cmd」。

同事从办公局域网访问时，按「同事接入/局域网接入说明.txt」操作，使用该工作站生成的地址和证书。GitHub 仓库用于保存源码和版本，网页服务运行在工作站上。

## 版本与测试

### 入口通行检查

在「设计方案 → 比较与修改方案 → 调整方案落位」中选择「入口与直通道」。依次点选门铰、关闭时的门端、通道尽端两侧墙面，并输入门扇厚度及本项目的净宽目标。用「固定障碍」标柱等固定物，用「矩形家具」画鞋柜等家具。两种矩形均按一对对角定位。点击「试算入口」查看门扇开启过程及整段直通道的净宽，保存圈画并采用方案后可在「校审出图」中复算、定位。

计算适用于单扇内开 90°、两侧平行的直通道及已标记的矩形外廓。没有尺寸校准时显示待核实。案例中的 1000 mm 是测试项目输入值。运行 `python -m unittest test_entry_clearance test_entry_browser test_team_access` 可验证几何计算、网页编辑、保存与校审流程。

版本标签为 `v1.1`。在仓库目录用工作台的 Python 运行 `python -m unittest test_team_access`，可检查账号与项目访问边界。
