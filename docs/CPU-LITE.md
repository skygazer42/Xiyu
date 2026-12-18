# CPU 轻量部署

`docker compose -f compose.cpu.yml up -d --build`

前端保留仓库原有 React 页面、品牌图标、上传区、转写结果、导出与浏览器本地历史记录，不新增独立页面。CPU 构建通过 VITE_CPU_LITE 禁用当前未部署的高级入口；后端仍强制限制单文件和高级参数。只使用项目原有 WhisperBackend：多语言 Whisper base、CPU INT8、2 线程、单 worker、单请求推理。没有 PyTorch、CUDA、说话人分离、降噪、LLM、实时语音和管理配置入口。此配置独立于原来的完整部署，不改变完整版本。

打开 `http://127.0.0.1:8014/`。公网请使用已有 nginx 统一代理，勿直接开放端口。代理 `/xiyu/` 时使用 `proxy_pass http://127.0.0.1:8014/;`（尾部斜杠移除路径前缀），`/xiyu` 重定向到 `/xiyu/`，设置 `client_max_body_size 26m`、`proxy_read_timeout 600s`，对 `/xiyu/api/v1/transcribe` 请求限制每 IP 每分钟 2 次。Vite 资源路径、React Router basename 和 API 基址均配置为 `/xiyu/`。转写使用原有 `/api/v1/transcribe` 合约，状态与监控使用 `/health`、`/api/v1/backend` 和 `/metrics`。

单文件最大 25 MiB、音频最长 300 秒。ffmpeg 最多解码 301 秒、执行最多 45 秒；拒绝远程播放列表和高级选项；并发请求返回 429。录音与解码文件在临时目录，处理完成自动删除，服务端不保存转写历史，原前端会将历史保存在当前浏览器，可在界面清除。首次启动从 Hugging Face 下载 base 模型到 models 卷，后续复用。`/health` 在模型成功加载后才返回 200，包含 busy 状态。

容器以非 root 运行，只读文件系统，96 MiB 临时目录，内存上限 1536 MiB、CPU 上限 2 核。请保留单 uvicorn worker；多个 worker 会突破单推理约束。轻量模型准确率有限，中文重要内容需要人工核对。推理在独立线程运行，没有强行中断模型；输入和容器资源上限约束负载，客户端断开后仍完成当前推理并清理。

验证（使用 CPU 依赖，不需要下载模型）：

```sh
pip install httpx
python -m unittest discover -s tests -p test_cpu_lite.py -v
python -m compileall -q src/lite.py tests/test_cpu_lite.py
pip check
```

公开上传接口无账户隔离，请勿上传敏感录音。有明确访问范围要求时，应在已有网关配置访问策略。
