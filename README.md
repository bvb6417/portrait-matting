# portrait-matting（人像抠图）

本地离线人像抠图工作台与命令行工具：基于 **MODNet** 人像分割模型，结合 **RGB 局部发丝通道精修** 与 **彩色底片发丝去溢色（Despill）**，默认保留原始分辨率并按 EXIF 方向校正后输出直通透明 PNG，同时支持交互式画笔修补、换底预览与批量导出。

- **在线体验版**：[tinkerself.com/tools/matting](https://tinkerself.com/tools/matting)（无需安装，打开浏览器即可使用）
- **桌面离线版**：前往 [Releases](https://github.com/bvb6417/portrait-matting/releases) 下载 Windows 独立可执行文件，双击即用，不依赖网络与 Photoshop

## 核心特性

- **五种抠图方案**：覆盖普通人像、杂乱外景、红/蓝/白底证件照与已抠 PNG 二次去白边
- **发丝通道精修**：借用 Photoshop 通道抠图思路，在轮廓内外局部取样并优选高反差、低噪声通道估算半透明发丝，白底飞发附带亮度约束
- **彩底发丝去色**：针对红底、蓝底及渐变背景证件照，按头顶与鬓角附近的原背景自动取样修正发丝偏色，并抑制发束间隙的背景透出；也支持手动指定原底色或 `Ctrl + 单击` 吸管取样
- **现代桌面工作台 + CLI 双入口**：基于 [`tkwebui`](https://github.com/bvb6417/tkwebui) 构建桌面端（支持拖拽加载、多选批量导出、滚轮缩放、`保留 / 擦除` 画笔与 `Ctrl+Z` 撤销）；命令行输出逐行 JSON，方便脚本与 AI 工作流调用
- **完全离线、原尺寸输出**：内置轻量 `modnet.onnx`（CPU 推理），输出直通 Alpha（Straight-Alpha）透明 PNG，重名自动编号，可选同时导出灰度蒙版与换底图

## 抠图方案说明

| 方案 | CLI 参数 | 适用场景 |
|---|---|---|
| 智能精修 | `auto` | 默认方案。不透明照片走人像模型 + 发丝局部通道精修；已有透明区域的 PNG 自动切换为原蒙版修边。 |
| 人像模型 | `modnet` | 户外树影、复杂杂乱背景或发色与背景相近时，可与发丝通道方案对照选用。 |
| 发丝通道 | `channel` | 先以模型定位人像，再在边缘按 RGB 局部反差估算透明度，支持手动指定红 / 绿 / 蓝通道。 |
| 纯色背景 | `color` | 从顶部两角采样背景色，仅去除与顶边或侧边连通的相近色块，保护前景内部封闭亮区。 |
| 原蒙版修边 | `alpha` | 针对已有透明底的 PNG 进一步减轻白边与边缘残色（原图已删去的发丝无法凭空补回）。 |

## 彩色底片的发丝修正

默认开启「自动取色」，建议从「智能精修」+「去边色 75」起步：

- **自动取色（`--spill auto`）**：程序自动在头顶和鬓角附近的可见背景取样，对照内侧发色修正半透明发丝偏色，适用于红底、蓝底等彩色证件照与渐变背景。
- **指定原底色（`--spill RRGGBB`）**：若原背景极浅或输入是已抠过的透明 PNG，可在界面选择「指定底色…」，或切到「原图」按住 `Ctrl` 单击背景取色。
- **关闭修正（`--spill off`）**：仅关闭彩色发丝专项修正，常规边缘去边色仍生效；将去边色设为 `0` 可同时关闭两项。

## 快速开始

### 方式一：下载 Windows 预打包版（推荐）

前往 [Releases](https://github.com/bvb6417/portrait-matting/releases) 下载：

- **单文件版（`portrait-matting-v1.0.0-windows-x64.exe`）**：单文件即下即用，启动时向系统临时目录释放运行环境。
- **便携目录版（`portrait-matting-v1.0.0-windows-x64-portable.zip`）**：解压后直接运行目录内 `人像抠图.exe`，启动更快，适合临时目录受限环境（移动时请连同同级 `_internal` 文件夹一起复制）。

### 方式二：源码运行

需要 Python 3.10+（已在 Python 3.11 / 3.12 验证）：

```powershell
git clone https://github.com/bvb6417/portrait-matting.git
cd portrait-matting
python -m pip install -r requirements.txt
python main.py
```

无参数运行或双击 `main.py` 直接进入桌面工作台；传入图片路径或文件夹时进入命令行模式（加 `--gui` 可打开界面并自动载入指定文件）。

## 桌面端常用操作

1. **导入与切换**：拖入照片或文件夹，或按 `Ctrl+O` 选择文件；列表支持 `Ctrl` / `Shift` 多选、`Ctrl+A` 全选、双击系统默认查看器打开原图、右键移除（仅移出列表不删源文件）。
2. **视图与底色**：顶部切换「原图 / 结果 / 蒙版」，滚轮以光标为中心缩放，拖拽平移，「适应」复位；预览底色内置白色 `#FFFFFF`、蓝色 `#438EDB`、红色 `#D82424`、淡蓝 `#E5ECF2` 以及自定义十六进制色号（如 `21344C` 深色便于检查白边）。
3. **精细调参**：有白边先提高「去边色」，仍有粗边再将「收缩 / 扩展」调至 `-1 px`；头发发薄时调低「通道强度」。羽化与画笔直径均按原图像素计算。
4. **手工修补**：在结果或蒙版视图用「保留」恢复原图像素、「擦除」清空透明度，`Ctrl+Z` 撤销一笔；笔迹按图片保存在当前会话内，导出时自动合并。
5. **导出与取消**：`Ctrl+S` 导出当前，或点击「导出所选 / 导出全部」批量处理；默认输出到程序同级 `导出/` 目录，重名自动编号，勾选可同时保存灰度 `蒙版/` 与 `换底/` 图。按 `Esc` 或「取消」中止当前任务。

## 命令行用法

支持传入多个文件或目录（目录仅处理本层，路径含空格请加引号），命令行模式不加载 GUI 依赖：

```powershell
# 批量抠图，同时导出灰度蒙版与指定底色图
python main.py "photos" -o "output" --mask --bg E5ECF2

# 指定发丝通道方案与参数
python main.py "photos/portrait.jpg" -m channel --channel auto --strength 85 --despill 80 --mask

# 指定原背景红底色去溢色，并另存浅蓝换底图
python main.py "photos/id_red.jpg" --spill C13C3F --despill 75 --bg E5ECF2 -o "output"

# 纯色背景与已抠 PNG 二次修边
python main.py "photos/solid.jpg" -m color --tolerance 28
python main.py "photos/cutout.png" -m alpha --despill 90

# 单图配合灰度提示蒙版（0-5 擦除，250-255 保留，其余沿用算法结果）
python main.py "photos/portrait.jpg" --trimap "hint.png" --shift -1 --feather 0.6

# 启动桌面界面并预载目录
python main.py --gui "photos"

# 查看全部参数
python main.py --help
```

每张图片在标准输出打印一行 JSON（包含 `input`、`output`、`method`、`size`，失败行包含 `error`）。退出码：`0` 全部成功、`1` 存在失败项、`2` 参数错误。

## 项目结构

```text
portrait-matting/
├── main.py             # 统一入口（无参数启动 GUI，传路径运行 CLI）
├── matte.py            # 核心抠图引擎（MODNet 推理、发丝通道、彩底去溢色、笔迹合成与导出）
├── studio.py           # Tkinter / tkwebui 桌面工作台
├── modnet.onnx         # MODNet 人像分割 ONNX 模型（Apache 2.0）
├── MODNet-LICENSE.txt  # MODNet Apache 2.0 许可文本
├── requirements.txt    # Python 运行依赖
├── 人像抠图.ico         # 应用图标（ICO）
├── 人像抠图.png         # 应用图标（PNG）
├── LICENSE             # MIT License
└── README.md
```

## 模型与致谢

- 人像分割模型来自 [MODNet](https://github.com/ZHKKKe/MODNet) 的 [Xenova ONNX 转换版](https://huggingface.co/Xenova/modnet/tree/fa2fa546052fba4c08921230a26cc69a333fca12/onnx)，采用 **Apache License 2.0** 协议，许可全文见 [`MODNet-LICENSE.txt`](MODNet-LICENSE.txt)。
- 本地模型文件 `modnet.onnx` 的 SHA-256 校验值：`07c308cf0fc7e6e8b2065a12ed7fc07e1de8febb7dc7839d7b7f15dd66584df9`。

## License

本项目源码采用 [MIT License](LICENSE) 开源；附带模型 `modnet.onnx` 遵循其原始 [Apache-2.0 License](MODNet-LICENSE.txt)。
