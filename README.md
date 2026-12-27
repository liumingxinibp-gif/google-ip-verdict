# 为什么连了代理，Antigravity 还是用不了？你的节点有没有被 Google 标记为 CN？

**Google IP 判定检测器**

先查当前代理出口有没有「送中」信号：工具通过你的节点请求 Google，查看最终落地地址。如果跳到 `google.com.hk`，就标为 **CN（送中）**，便于你对比不同节点。

这里的 **CN 是根据 Google 网页响应推断的标签**，不是 Google 官方给出的 IP 分类，也不代表 Antigravity 的账号或地区资格。

## 下载

| 系统 | 下载 | 使用方式 |
| --- | --- | --- |
| Windows x64 · v0.5.4 | [便携 EXE](https://github.com/liumingxinibp-gif/google-ip-verdict/releases/download/v0.5.4/google-ip-verdict-v0.5.4-windows-x64.exe) · [ZIP](https://github.com/liumingxinibp-gif/google-ip-verdict/releases/download/v0.5.4/google-ip-verdict-v0.5.4-windows-x64.zip) | 直接运行 EXE，或解压 ZIP 后运行 |
| macOS · Apple 芯片 | [v0.5.3 arm64 ZIP](https://github.com/liumingxinibp-gif/google-ip-verdict/releases/download/v0.5.3/google-ip-verdict-v0.5.3-macos-arm64.zip) | 暂未提供 v0.5.4 原生包 |
| macOS · Intel · v0.5.4 | [x86_64 ZIP](https://github.com/liumingxinibp-gif/google-ip-verdict/releases/download/v0.5.4/google-ip-verdict-v0.5.4-macos-x86_64.zip) | 解压后打开 .app |

[v0.5.4 发布说明](https://github.com/liumingxinibp-gif/google-ip-verdict/releases/tag/v0.5.4) · [v0.5.4 SHA-256 校验清单](https://github.com/liumingxinibp-gif/google-ip-verdict/releases/download/v0.5.4/SHA256SUMS.txt)

[v0.5.3 校验清单](https://github.com/liumingxinibp-gif/google-ip-verdict/releases/download/v0.5.3/SHA256SUMS.txt)

三个版本都保留「支持作者」入口。macOS 版未使用 Apple Developer ID 签名或公证。

![Windows 浅色界面，离线示例](docs/demo-light.png)

<details>
<summary>查看深色界面</summary>

![Windows 深色界面，离线示例](docs/demo-dark.png)

</details>

## 怎么用

1. 只想看当前出口，点「检测出口」（F5）。通用端口模式支持本地 HTTP / SOCKS5 代理。填写本机监听端口，不是远程节点的端口；此模式不读取节点列表。
2. 要比较多个节点，使用本地 Clash 配置和 mihomo 内核，点「开始扫描」。按名称搜索、按判定筛选、按耗时排序，可将当前视图导出为 CSV。
3. Windows 最小化到托盘；在托盘菜单选「打开窗口」或「退出」。窗口右上角 × 退出。

本工具仅在你发起检测时访问相应服务。自动切换默认关闭，手动切换需确认。

## 切换订阅后如何重新识别

v0.5.3会在扫描、检测出口和切换节点前检查配置。先在客户端应用新订阅，再点「重新扫描」。自动模式优先选最近写入、含 `proxies` 或 `proxy-providers` 的常见本地配置。若同时运行多个客户端，或曾手动指定旧文件，请在设置里选择正在使用的配置，或恢复自动检测。

- 支持 Clash / mihomo 的 YAML 和同结构 JSON，含 UTF-8 BOM、带 BOM 的 UTF-16、转义字符和嵌套选择组。切换后会清除旧结果。
- 支持内联 `payload` 和配置目录内的相对路径 YAML / JSON 提供器缓存，可附加名称前后缀。不会下载订阅。缺少缓存、有额外筛选或其他覆盖规则时会提示，请在客户端更新缓存或导出含 `proxies` 的完整配置。原始分享链接、Base64 订阅和其他客户端专用格式需先由客户端转换。
- 只有本地端口时可以检测当前出口，不能列出全部节点。端口自动检测会尝试不同的 HTTP 和 SOCKS5 端口。代理失败会提示，直连对照单独显示。

## TLS 故障怎么排查

从 v0.5.4 开始，探针使用 Python 的默认 TLS 客户端配置和 certifi 根证书，校验证书链和主机名。

- **TLS 连接意外中断 (EOF)** 表示对端或中间链路提前关闭了连接。仅凭这一条无法判断是哪个环节关闭。
- **TLS 证书或主机名验证失败** 表示证书校验未通过。请检查系统时间、证书链和代理的 HTTPS 设置，保持校验开启。
- 先在「检测出口」里确认当前代理，再比较批量扫描结果。批量扫描使用独立的临时 mihomo 实例，两条路径可能不同。探针仅在 HTTP CONNECT 未收到有效协议响应且本地 SOCKS5 握手成功后尝试 SOCKS5。TLS 错误不会触发协议切换或自动直连。

## 怎么读结果

| 判定 | 检测器观察到的响应 |
| --- | --- |
| 可用 | 最终访问 www.google.com，返回 HTTP 200 |
| CN（送中） | Google 请求最终落到 `google.com.hk`。这是重定向信号，不是 IP 地理定位。 |
| 限流 | HTTP 429 或落到验证页面 |
| 不通 | 请求失败或超时 |
| 其他 | 返回了其他状态码或落地地址 |

可选的 Gemini 检测仅记录后端 HTTP 响应，不验证登录或模型权限。

**首页响应、客户端连接、账户资格是三件事。** 如果 Antigravity 无法登录或加载，按实际报错查看 [Antigravity 应用排查](https://antigravity.google/docs/troubleshooting/)。账户类型、所在地区、套餐和额度请查 [Antigravity 官方 FAQ](https://antigravity.google/docs/faq/)

## 从源码运行

需要 Python 3.10+ 和 Tk。

```console
python -m pip install -r requirements.txt
python run.py --demo
python run.py
```

```console
python run.py --version
python run.py --smoke-test
python -m pip install "trustme>=1.2,<2"
python -B -m unittest discover -s tests -v
```

`--demo` 使用虚构结果，`--smoke-test` 核对窗口和资源，不需要连接代理。命令行模式 `python run.py --cli [--limit N] [--api] [--port N]` 会执行实际检测并写入本地 `latest-results.json`。

## 构建

- **Windows x64**：安装 `pyinstaller>=6,<7` 后运行 `build.bat`，产物为 `dist/google-ip-verdict.exe`。使用 `build.bat --release` 同时生成版本化 EXE、ZIP 和 SHA-256 清单。
- **macOS**：在目标架构上运行 `bash build_macos.sh`，产物为 `dist/google-ip-verdict.app`。Apple Silicon 与 Intel 包均已在对应架构的 macOS 15 runner 上解压并通过启动自检。

[开发与测试](docs/development.md) · [MIT License](LICENSE)

## 历史下载

- [v0.5.3 Windows 和 macOS](https://github.com/liumingxinibp-gif/google-ip-verdict/releases/tag/v0.5.3)

- **macOS**：[v0.5.2 下载](https://github.com/liumingxinibp-gif/google-ip-verdict/releases/tag/v0.5.1-macos)。Apple Silicon 选 `arm64`，Intel 选 `x86_64`。解压后打开 `.app`；未经过 Apple 公证。
- **Windows x64**：[下载 v0.5.2 EXE](https://github.com/liumingxinibp-gif/google-ip-verdict/releases/download/v0.5.1/google-ip-verdict-v0.5.1-windows-x64.exe)。便携版，无需安装。

