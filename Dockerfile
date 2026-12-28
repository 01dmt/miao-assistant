FROM python:3.12-slim

ENV TZ=Asia/Shanghai \
    LANG=zh_CN.UTF-8 \
    LC_ALL=zh_CN.UTF-8 \
    PYTHONUTF8=1 \
    PYTHONIOENCODING=utf-8 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
      tzdata locales curl bash ca-certificates unzip procps \
      libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 \
      libdbus-1-3 libxkbcommon0 libxcomposite1 libxdamage1 libxfixes3 \
      libxrandr2 libgbm1 libegl1 libegl-mesa0 libpango-1.0-0 libcairo2 libglib2.0-0 \
      fonts-wqy-zenhei tigervnc-standalone-server novnc websockify openbox \
    && (apt-get install -y --no-install-recommends libasound2t64 || apt-get install -y --no-install-recommends libasound2) \
    && sed -i 's/^# *zh_CN.UTF-8 UTF-8/zh_CN.UTF-8 UTF-8/' /etc/locale.gen \
    && locale-gen zh_CN.UTF-8 \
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
