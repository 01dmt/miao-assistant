FROM python:3.12-slim

ENV TZ=Asia/Shanghai \
    PYTHONUTF8=1 \
    PYTHONIOENCODING=utf-8 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
      tzdata curl bash ca-certificates \
    && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple \
      browser-cookie3>=0.20 \
      curl-cffi>=0.7 \
      websocket-client>=1.8 \
      "mcp~=2.3" \
      openpyxl>=3.1 \
      'xlrd>=2.0,<3' \
      Pillow>=10.0 \
      jinja2>=3.1

WORKDIR /app/miao-assistant
ENV PYTHONPATH=/app/miao-assistant \
    MIAO_HOST=0.0.0.0 \
    MIAO_PORT=4320 \
    MIAO_ALIMAMA_ROOT=/app/alimama \
    MIAO_SYCM_ROOT=/app/sycm-cli \
    MIAO_ENABLE_HOURLY_SCHEDULER=1

CMD ["python3", "-m", "miao.server", "--host", "0.0.0.0", "--port", "4320"]
