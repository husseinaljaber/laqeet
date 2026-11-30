#!/usr/bin/env bash
# Rebuild webapp/ (the app for iPhone and browsers, served by the site at /app) after changing mobile/.
#   tools/build_webapp.sh
# Needs Flutter on PATH and Python with the «brotli» package (pip install brotli).
set -euo pipefail
cd "$(dirname "$0")/.."
(cd mobile && flutter build web --release --base-href /app/ --no-web-resources-cdn)
rm -rf webapp && cp -r mobile/build/web webapp
cd webapp
# Not needed by the default build: other renderers, debug symbols, source map.
find . -name "*.symbols" -delete
rm -rf canvaskit/skwasm* canvaskit/wimp* canvaskit/webparagraph flutter.js.map .last_build_id
# Compressed once here (Brotli, which every current browser reads) instead of on every request by the slow free
# server; browsers that don't take Brotli get the plain file, gzipped on the fly.
python3 - <<'PY'
import brotli, pathlib
for f in pathlib.Path('.').rglob('*'):
    if f.is_file() and f.suffix in ('.wasm', '.js', '.ttf', '.otf', '.json', '.html') and f.stat().st_size > 4096:
        data = f.read_bytes()
        f.with_name(f.name + '.br').write_bytes(brotli.compress(data, quality=11))
PY
du -sh .
