#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"

if ! command -v npm >/dev/null 2>&1 && [ -x "$ROOT/.tools/node/bin/npm" ]; then
  export PATH="$ROOT/.tools/node/bin:$PATH"
fi

# 1. Auto-bootstrap Python virtualenv if missing (for fresh clones on a new machine)
if [ ! -x "$ROOT/backend/.venv/bin/python" ]; then
  echo "==> Creating Python virtualenv and installing backend dependencies..."
  python3 -m venv "$ROOT/backend/.venv"
fi
if ! "$ROOT/backend/.venv/bin/python" -c 'import django, rest_framework, corsheaders, dotenv, MySQLdb; from PIL import Image' 2>/dev/null; then
  "$ROOT/backend/.venv/bin/python" -m pip install -r "$ROOT/backend/requirements.txt"
fi

# 2. Auto-install frontend dependencies if missing
if [ ! -d "$ROOT/frontend/node_modules" ]; then
  echo "==> Installing Vue frontend dependencies..."
  (cd "$ROOT/frontend" && npm install)
fi

echo "==> Running Django migrations & idempotent platform bootstrap (empty leaderboards)..."
cd "$ROOT/backend"
.venv/bin/python manage.py migrate --noinput
if [ "${1:-}" = "--with-demo-matches" ] || [ "${2:-}" = "--with-demo-matches" ]; then
  .venv/bin/python manage.py seed_platform
else
  .venv/bin/python manage.py seed_platform --skip-matches
fi

if [ "${1:-}" = "--dev" ]; then
  echo "==> Starting Django (:8000) + Vite dev server (:5173)..."
  .venv/bin/python manage.py runserver 0.0.0.0:8000 &
  BACK_PID=$!
  trap "kill $BACK_PID 2>/dev/null || true" EXIT
  cd "$ROOT/frontend"
  npm run dev -- --host 0.0.0.0
else
  echo "==> Building Vue frontend..."
  (cd "$ROOT/frontend" && npm run build)
  echo "==> Voxel AI Arena ready at http://127.0.0.1:8000"
  .venv/bin/python manage.py runserver 0.0.0.0:8000
fi
