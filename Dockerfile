FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY web web
RUN useradd -r -u 10001 dash && mkdir /data && chown dash /data
USER dash
# Sin registro de accesos: no se guardan direcciones IP en los logs de la aplicación
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log", \
     "--proxy-headers", "--forwarded-allow-ips", "*", "--ws-max-size", "16777216"]
