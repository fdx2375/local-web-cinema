# 本地 Web 影院播放器

在本地或局域网里用浏览器看硬盘上的视频。一个 Python 标准库写成的单文件服务 + 一个单页播放器，不依赖任何第三方库，不联网、不转码、不上传。

- **媒体库 / 播放两页式界面**，自动从文件名识别剧名与集数
- **局域网播放**：手机、平板、电视盒子都能看，`host` 设为 `0.0.0.0` 即可
- **续播**：记住每集看到哪里，下次点开接着看
- **预览图**：自动从视频里截一帧做海报，可指定截取秒数
- **自动连播 + 选集进度条**
- **Windows 服务化**：一条命令装成开机自启的 Windows 服务（NSSM），也有 Linux systemd 脚本
- **多目录**：`config.json` 里可配置任意多个媒体根目录
- **碎 mdat 的 MP4 修复**：部分合成工具导出的 MP4 内部是上千个零碎 `mdat` 盒，浏览器会等整集下完才起播。服务端会按需重封装成单个 `mdat` 并缓存，从而支持边下边播与拖动进度条

## 环境要求

- Python 3.8+（Windows / Linux / macOS 均可，只用标准库）
- 浏览器：Chrome / Edge / Firefox / Safari 任一现代版本

## 快速开始

1. 把 `config.example.json` 复制为 `config.json`，把 `roots` 改成你自己的视频目录：

   ```json
   {
     "roots": ["D:\\Videos", "E:\\电影"],
     "port": 8765,
     "host": "0.0.0.0"
   }
   ```

   | 字段 | 说明 |
   | --- | --- |
   | `roots` | 视频根目录列表，每项是一个绝对路径；目录下可以有子文件夹 |
   | `port` | 监听端口，默认 `8765` |
   | `host` | `127.0.0.1` 只允许本机访问；`0.0.0.0` 允许局域网设备访问 |

2. 启动：

   ```bash
   python server.py
   ```

   Windows 也可以直接双击 `启动影院.bat`。

3. 浏览器打开 <http://127.0.0.1:8765/>。局域网设备用 `http://<本机局域网IP>:8765/`。

支持的视频格式：`.mp4` `.m4v` `.webm`（浏览器能直接解码的容器；`.avi` / `.mkv` / `.rmvb` 需先转封装）。

## 装成开机自启的服务

### Windows（NSSM）

1. 到 <https://nssm.cc/download> 下载 NSSM，把 `win64\nssm.exe` 放到本目录的 `tools\` 下。
2. 双击 `安装服务.bat`（会请求管理员权限）。服务名 `LocalCinema`，显示名「本地影院」，开机自动启动。
3. 卸载：双击 `卸载服务.bat`，或在管理员命令行执行 `sc delete LocalCinema`。

服务跑起来后不需要再点 `启动影院.bat`；改完 `config.json` 用 `Restart-Service LocalCinema` 让配置生效。

### Linux（systemd）

```bash
sudo ./install_service.sh      # 安装并启用 local-cinema.service
sudo ./uninstall_service.sh   # 卸载
```

## 说明

- 海报与播放位置等运行时数据写在 `covers/`、`logs/`、`stream_cache/`，都已在 `.gitignore` 中排除。
- `stream_cache/` 用于存放重封装后的 MP4，默认上限 6000MB（`server.py` 里的 `MAX_STREAM_CACHE_MB`），可随时清空。
- 公网暴露前请自行加反向代理与访问控制，本服务不带鉴权。

## 许可

MIT