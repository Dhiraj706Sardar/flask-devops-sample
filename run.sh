#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

VENV_DIR="$SCRIPT_DIR/.venv"
STAMP_FILE="$VENV_DIR/.deps_installed"
IMAGE_NAME="flask-devops-app:1.0"
CONTAINER_NAME="flask-app"

MODE="local"
PORT="5000"

usage() {
  cat <<'EOF'
Usage: ./run.sh [OPTIONS]

Run the Flask DevOps sample application.

Options:
  --local          Run locally with Python/Flask (default, port 5000)
  --gunicorn       Run locally with Gunicorn
  --docker         Build and run inside a Docker container
  -p, --port PORT  Port to bind for --gunicorn or --docker (default: 5000)
  -h, --help       Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --local)
      MODE="local"
      shift
      ;;
    --gunicorn)
      MODE="gunicorn"
      shift
      ;;
    --docker)
      MODE="docker"
      shift
      ;;
    -p|--port)
      if [[ $# -lt 2 || -z "${2:-}" ]]; then
        echo "Error: $1 requires a port number." >&2
        exit 1
      fi
      PORT="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Error: Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

if ! [[ "$PORT" =~ ^[0-9]+$ ]] || (( PORT < 1 || PORT > 65535 )); then
  echo "Error: Invalid port '$PORT'. Must be between 1 and 65535." >&2
  exit 1
fi

setup_venv() {
  if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 is required but not installed." >&2
    exit 1
  fi

  if [[ ! -x "$VENV_DIR/bin/python" ]]; then
    echo "Creating virtual environment in .venv..."
    python3 -m venv "$VENV_DIR"
  fi

  if [[ ! -f "$STAMP_FILE" || "$SCRIPT_DIR/requirements.txt" -nt "$STAMP_FILE" ]]; then
    echo "Installing dependencies from requirements.txt..."
    "$VENV_DIR/bin/python" -m pip install -r "$SCRIPT_DIR/requirements.txt"
    touch "$STAMP_FILE"
  fi
}

case "$MODE" in
  local)
    if [[ "$PORT" != "5000" ]]; then
      echo "Error: app.py listens on port 5000 in --local mode. Use --gunicorn -p $PORT or --docker -p $PORT." >&2
      exit 1
    fi
    setup_venv
    echo "Starting Flask app on http://localhost:5000"
    exec "$VENV_DIR/bin/python" "$SCRIPT_DIR/app.py"
    ;;
  gunicorn)
    setup_venv
    echo "Starting Gunicorn server on http://localhost:$PORT"
    exec "$VENV_DIR/bin/gunicorn" --bind "0.0.0.0:$PORT" "app:create_app()"
    ;;
  docker)
    if ! command -v docker >/dev/null 2>&1; then
      echo "Error: docker is required for --docker mode." >&2
      exit 1
    fi
    echo "Building Docker image $IMAGE_NAME..."
    docker build -t "$IMAGE_NAME" "$SCRIPT_DIR"
    echo "Starting container $CONTAINER_NAME on http://localhost:$PORT"
    exec docker run --rm --name "$CONTAINER_NAME" -p "$PORT:5000" "$IMAGE_NAME"
    ;;
esac
