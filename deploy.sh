#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

IMAGE_NAME="ghcr.io/dhiraj706sardar/flask-devops-sample"
LOCAL_IMAGE="flask-devops-app:1.0"
CONTAINER_NAME="flask-app"

ENV_NAME=""
RUNTIME="k8s"
ACTION="apply"
PORT="5000"

usage() {
  cat <<'EOF'
Usage: ./deploy.sh <local|prod> [OPTIONS]

Manage local (dev) and production deployments for flask-devops-sample.

Environments:
  local            Deploy to local/dev environment (k8s/overlays/dev or local Docker)
  prod             Deploy to production environment (k8s/overlays/prod or prod Docker)

Options:
  --k8s            Deploy using Kubernetes Kustomize (default)
  --docker         Build and run using Docker instead of Kubernetes
  --dry-run        Render and validate manifests without applying (k8s only)
  --delete         Tear down the environment resources
  -p, --port PORT  Host port for --docker mode (default: 5000)
  -h, --help       Show this help message

Examples:
  ./deploy.sh local
  ./deploy.sh local --dry-run
  ./deploy.sh prod
  ./deploy.sh local --docker
  ./deploy.sh prod --docker -p 8080
  ./deploy.sh local --delete
EOF
}

if [[ $# -eq 0 ]]; then
  usage
  exit 1
fi

case "$1" in
  local|dev)
    ENV_NAME="local"
    shift
    ;;
  prod|production)
    ENV_NAME="prod"
    shift
    ;;
  -h|--help)
    usage
    exit 0
    ;;
  *)
    echo "Error: First argument must be 'local' or 'prod' (got '$1')." >&2
    usage >&2
    exit 1
    ;;
esac

while [[ $# -gt 0 ]]; do
  case "$1" in
    --k8s)
      RUNTIME="k8s"
      shift
      ;;
    --docker)
      RUNTIME="docker"
      shift
      ;;
    --dry-run)
      ACTION="dry-run"
      shift
      ;;
    --delete)
      ACTION="delete"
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

deploy_k8s() {
  if ! command -v kubectl >/dev/null 2>&1; then
    echo "Error: kubectl is required for --k8s mode." >&2
    exit 1
  fi

  local overlay namespace
  if [[ "$ENV_NAME" == "local" ]]; then
    overlay="$SCRIPT_DIR/k8s/overlays/dev"
    namespace="flask-devops-dev"
  else
    overlay="$SCRIPT_DIR/k8s/overlays/prod"
    namespace="flask-devops-prod"
  fi

  case "$ACTION" in
    dry-run)
      echo "Rendering Kustomize manifests for '$ENV_NAME' ($overlay)..."
      kubectl kustomize "$overlay"
      ;;
    delete)
      echo "Deleting '$ENV_NAME' resources from namespace '$namespace'..."
      kubectl delete -k "$overlay" --ignore-not-found
      ;;
    apply)
      echo "Applying '$ENV_NAME' manifests ($overlay)..."
      kubectl apply -k "$overlay"
      echo "Waiting for Deployment rollout in namespace '$namespace'..."
      kubectl rollout status deployment/flask-devops-sample -n "$namespace" --timeout=120s
      echo
      kubectl get pods,svc,ingress -n "$namespace"
      if [[ "$ENV_NAME" == "local" ]]; then
        echo
        echo "To access locally, run:"
        echo "  kubectl port-forward svc/flask-devops-sample $PORT:80 -n $namespace"
      fi
      ;;
  esac
}

deploy_docker() {
  if ! command -v docker >/dev/null 2>&1; then
    echo "Error: docker is required for --docker mode." >&2
    exit 1
  fi

  local container="${CONTAINER_NAME}-${ENV_NAME}"

  if [[ "$ACTION" == "delete" ]]; then
    echo "Stopping and removing container '$container'..."
    docker rm -f "$container" >/dev/null 2>&1 || true
    exit 0
  fi

  if [[ "$ACTION" == "dry-run" ]]; then
    echo "Error: --dry-run is only supported for --k8s mode." >&2
    exit 1
  fi

  if [[ "$ENV_NAME" == "local" ]]; then
    echo "Building local Docker image $LOCAL_IMAGE..."
    docker build -t "$LOCAL_IMAGE" "$SCRIPT_DIR"
    docker rm -f "$container" >/dev/null 2>&1 || true
    echo "Starting local container '$container' on http://localhost:$PORT..."
    exec docker run --rm --name "$container" -p "$PORT:5000" "$LOCAL_IMAGE"
  else
    echo "Building production Docker image $IMAGE_NAME:1.0.0..."
    docker build -t "$IMAGE_NAME:1.0.0" "$SCRIPT_DIR"
    docker rm -f "$container" >/dev/null 2>&1 || true
    echo "Starting production container '$container' (detached) on port $PORT..."
    docker run -d \
      --name "$container" \
      --restart unless-stopped \
      --read-only \
      --tmpfs /tmp:rw,noexec,nosuid,size=64m \
      --cap-drop ALL \
      --security-opt no-new-privileges:true \
      -p "$PORT:5000" \
      "$IMAGE_NAME:1.0.0"
    docker ps --filter "name=$container"
  fi
}

case "$RUNTIME" in
  k8s)
    deploy_k8s
    ;;
  docker)
    deploy_docker
    ;;
esac
