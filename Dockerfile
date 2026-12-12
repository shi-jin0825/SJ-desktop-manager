# syntax=docker/dockerfile:1.7
#
# 墨墨桌面管理助手 —— Linux 镜像
#
# ⚠️ 先说清一件事：这是个 **Tkinter 图形界面**程序，不是 web 服务。
# 镜像在服务器上的正当用途有三种：
#   1. CI 里跑测试（默认命令就是它）
#   2. 验证这份源码在 Linux 上能装、能导入、测试能过
#   3. 无头冒烟启动（配合已装好的 xvfb）
# 想把界面显示出来，需要 X11 / VNC / Wayland 转发，光靠 `docker run` 是看不到窗口的。
#
# 基础镜像固定 3.11-slim-bookworm：Debian 的 python3-tk 正好对应 3.11，
# 换版本（比如 3.12）后 `_tkinter` 的复制路径就对不上了，务必一起改。
FROM python:3.11-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Shanghai \
    LANG=C.UTF-8

# tkinter 不在 python:slim 里。Debian 的 python3-tk 会把 _tkinter 装进
# /usr/lib/python3.11/lib-dynload，而那不在官方镜像 Python 的 sys.path 上，
# 所以必须复制到 /usr/local/lib/python3.11/lib-dynload。
# 随后的 import 断言是故意的：宁可构建阶段就失败，也不要等运行时才发现。
#
# 中文字体同样必需 —— 缺 fonts-wqy-zenhei 时，界面里的中文标题会变成方块。
# xvfb 供无头环境冒烟启动用（体积很小）。
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      python3-tk \
      fonts-wqy-zenhei \
      fontconfig \
      tzdata \
      xvfb \
 && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime \
 && echo $TZ > /etc/timezone \
 && fc-cache -f \
 && cp /usr/lib/python3.11/lib-dynload/_tkinter*.so \
       /usr/local/lib/python3.11/lib-dynload/ \
 && python -c "import tkinter; print('tkinter', tkinter.TkVersion)" \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 本项目只用标准库（requirements.txt 只有一行注释），所以这一步不会装东西。
# 保留它是为了将来引入依赖时不用改 Dockerfile 结构。
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY . /app

# 构建期只做「装没装对」的轻量自检，不跑全量测试。
# 全量测试交给 CMD 和 CI（.github/workflows/tests.yml 已经在跑）：把它塞进
# 构建期会让 `docker build` 因环境差异（字体、时区、路径）直接失败，
# 而镜像的职责是把环境装好，不是替 CI 判代码。
RUN python -c "import tkinter, core.config, core.ai_client, core.ai_actions, core.ai_history; print('imports ok, tk', tkinter.TkVersion)"

# 非 root 运行：应用会写 config.json 与 logs/，用独立用户更安全。
# 注意 —— 这两个路径建议挂 volume，否则重建容器会丢用户的分类数据。
RUN useradd --create-home --shell /bin/bash momo \
 && mkdir -p /app/logs \
 && chown -R momo:momo /app
USER momo

ARG APP_VERSION=unknown
LABEL org.opencontainers.image.title="墨墨桌面管理助手" \
      org.opencontainers.image.description="桌面整理 / 番茄钟 / 数据统计 / AI 助手（Tkinter GUI）" \
      org.opencontainers.image.version="${APP_VERSION}"

# 容器里没有 X 显示，不能启动主界面；用「导入能否成功」当健康信号，
# 只查 core 层和 tkinter —— gui 模块在无 display 环境下的导入行为不值得赌。
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD python -c "import tkinter, core.config" || exit 1

# 默认跑一次自检，退出码即结果（适合 CI / 一次性任务）
CMD ["python", "-m", "unittest", "discover", "-s", "tests"]
