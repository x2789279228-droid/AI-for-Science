# 科研助手 Agent API（SQLite 单机栈：compose 仅需 api + web 两服务）
# 说明：MinerU 不进镜像（torch 过重）——MINERU_ENABLED=off 时解析路由自动走
# PyMuPDF 兜底 + 扫描件 VLM 通道（dashscope/vlm key 可用）；MinerU 为宿主机增强通道。
#
# 生产构建为纯离线安装：构建期不执行 apt / pip 网络访问。
# 构建上下文需准备（见 deploy/prepare-offline-wheels.sh）：
#   requirements-prod.txt  —— 由 uv.lock 导出的 Linux cp312 全量锁定依赖
#   wheelhouse/            —— 对应版本的全部 manylinux/py3 wheel
#   vendor/fonts/*.deb     —— fonts-dejavu-core + fonts-wqy-microhei 离线包
FROM python:3.12-slim

# DejaVu（拉丁）+ WenQuanYi（CJK）：容器内 PDF 渲染/画布/matplotlib PNG 缺字防线——
# 无 CJK 字体时中文渲染为方框（评测报告/拓扑图/沙箱出图均受影响）。
# 用随上下文分发的 .deb 离线安装，不访问 apt 源。
COPY vendor/fonts/ /tmp/fonts/
RUN dpkg -i /tmp/fonts/*.deb && rm -rf /tmp/fonts

WORKDIR /app

# 先装依赖再拷代码（层缓存友好）；--no-index 强制只从本地 wheelhouse 解析，零网络依赖。
COPY requirements-prod.txt /tmp/requirements-prod.txt
COPY wheelhouse/ /tmp/wheelhouse/
RUN pip install --no-cache-dir --disable-pip-version-check \
        --no-index --find-links=/tmp/wheelhouse -r /tmp/requirements-prod.txt \
    && rm -rf /tmp/wheelhouse /tmp/requirements-prod.txt

COPY app ./app
COPY scripts ./scripts

ENV SCHOLAR_DATA_DIR=/app/data \
    MINERU_ENABLED=off \
    PYTHONUNBUFFERED=1
VOLUME ["/app/data"]
EXPOSE 8100
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8100"]
