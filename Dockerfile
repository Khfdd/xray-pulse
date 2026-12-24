FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:${PATH}"
RUN pip install --no-cache-dir uv==0.14.0
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
COPY xray-bins/ /app/xray-bins/
RUN python - <<'PY'
import hashlib, io, platform, urllib.request, zipfile, pathlib
root = pathlib.Path('/app/xray-bins')
if any(root.glob('*/xray')):
    for binary in root.glob('*/xray'):
        binary.chmod(0o755)
    raise SystemExit(0)
destination = root / '26.11.9'
arch, digest = {
    'x86_64': ('64','b651f7e1d9966ee2c1b1ee1bf8b52c72771824d3065dce96bbc8bcc19ed95f82'),
    'aarch64': ('arm64-v8a','64ed6858982a7f5eb85d88b811089063bd4f17561f4c8f44e0f1dc8e6f6430be'),
}[platform.machine()]
url = f'https://github.com/XTLS/Xray-core/releases/download/v26.11.9/Xray-linux-{arch}.zip'
data = urllib.request.urlopen(url,timeout=120).read()
if hashlib.sha256(data).hexdigest()!=digest:
    raise ValueError('Xray checksum mismatch')
with zipfile.ZipFile(io.BytesIO(data)) as archive:
    for name in ['xray','geoip.dat','geosite.dat']:
        archive.extract(name,destination)
(destination / 'xray').chmod(0o755)
PY
RUN useradd --create-home --uid 10001 pulse
COPY --chown=pulse:pulse config/ config/
COPY --chown=pulse:pulse monitor/ monitor/
COPY --chown=pulse:pulse services/ services/
COPY --chown=pulse:pulse tests/ tests/
COPY manage.py .
RUN chmod -R a+rX /app/xray-bins
USER pulse
CMD ["gunicorn","config.wsgi","-b","0.0.0.0:8000","-w","2","--threads","4"]
