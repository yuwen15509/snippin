# Snippin

轻量级通用 Ubuntu (GNOME / Wayland & X11) 截图与悬停贴图工具。
后续有需求考虑开发其他操作系统版本

## 特性

- **分辨率与缩放全自适应**：自动识别单屏/多屏、100% / 125% / 150% / 200% / 300% 缩放，按显示器原生 HiDPI 物理像素超清渲染，且兼容 Wayland（PipeWire 持久授权）与 X11 会话。
- **开箱即用**：安装 `.deb` 包后自动注册 GNOME 全局快捷键 `F1` / `F3`、应用菜单图标与开机自启后台服务，无需手动配置。
- **核心功能精简顺手**：
  - **`F1` 截图与直接标注**：全屏定格、拖拽框选（可移动/微调边角）。选区下方直接提供 **`□ 方框`**（按住 `Shift` 画正方形）、**`○ 圆框`**（按住 `Shift` 画正圆）、**`✎ 画笔`**（支持即时选颜色、粗细与 `Ctrl + Z` 撤销），无需悬停即可画和框。按 `Enter` / 双击完成复制，`Ctrl + S` 直接保存，或按 `F3` 带着标注直接悬停。
  - **`F3` 悬停贴图**：无边框置顶悬停（支持多张，**切换工作区/桌面始终跟随显示**），左键按住随意拖动，滚轮缩放，`Ctrl + 滚轮` 调透明度，`Ctrl + 0` 恢复原大小。
  - **右键菜单**：自由切换拖动模式 / `✎ 画笔涂写` / `□ 矩形方框` / `○ 圆形框`（选颜色、粗细、`Ctrl + Z` 撤销、清空）、复制图片 (`Ctrl + C`)、保存图片 (`Ctrl + S`)、销毁贴图 (`Esc`)。

## 安装与卸载（通用 `.deb` 包）

```bash
# 本地构建 .deb 安装包（或从 GitHub Releases 下载）
./build_deb.sh

# 安装或升级（自动补齐依赖、自动绑定 F1/F3，装完即用）
sudo apt install ./dist/snippin_1.2.0_all.deb

# 卸载（自动停止服务并清理快捷键）
sudo apt remove snippin
```

> 提示：在 Wayland 下首次按 `F1` 时，系统会弹出一次“共享屏幕”授权窗口，选中屏幕点击“共享”后会自动记住，之后按 `F1` 直接定格截屏、不再弹窗。如更换显示器需要重新选择，可运行 `snippin reset-permission`。

## 重新打包 `.deb`

```bash
./build_deb.sh
```

生成的安装包位于 `dist/snippin_<version>_all.deb`。

## 常用命令

```bash
snippin status               # 查看快捷键绑定状态
snippin install-shortcuts    # 重新绑定 F1 / F3（支持 --capture-key / --pin-key 自定义）
snippin uninstall-shortcuts  # 移除 GNOME 快捷键
snippin reset-permission     # 重置 Wayland 屏幕共享记忆
snippin quit                 # 退出后台服务
```
