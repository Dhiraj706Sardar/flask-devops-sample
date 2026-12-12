#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

resolve_image_name() {
  if [[ -n "${IMAGE_NAME:-}" ]]; then
    echo "${IMAGE_NAME,,}"
    return
  fi

  local remote_url repo_path
  remote_url="$(git remote get-url origin 2>/dev/null || true)"
  if [[ "$remote_url" =~ github\.com[:/]([^/]+/[^/.]+)(\.git)?$ ]]; then
    repo_path="${BASH_REMATCH[1]}"
    echo "ghcr.io/${repo_path,,}"
    return
  fi

  echo "ghcr.io/dhiraj706sardar/flask-devops-sample"
}

resolve_image_tag() {
  if [[ -n "${IMAGE_TAG:-}" ]]; then
    echo "$IMAGE_TAG"
    return
  fi

  local exact_tag branch
  exact_tag="$(git describe --tags --exact-match --match 'v*' 2>/dev/null || true)"
  if [[ -n "$exact_tag" ]]; then
    echo "${exact_tag#v}"
    return
  fi

  branch="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
  if [[ -n "$branch" && "$branch" != "HEAD" ]]; then
    echo "${branch//\//-}"
    return
  fi

  local short_sha
  short_sha="$(git rev-parse --short=7 HEAD 2>/dev/null || true)"
  if [[ -n "$short_sha" ]]; then
    echo "sha-$short_sha"
    return
  fi

  echo "latest"
}

IMAGE_NAME="$(resolve_image_name)"
IMAGE_TAG="${IMAGE_TAG:-}"
CONTAINER_NAME="flask-app"

ENV_NAME=""
RUNTIME="k8s"
ACTION="apply"
PORT="5000"

usage() {
  cat <<'EOF'
Usage: ./deploy.sh <local|prod> [OPTIONS]

Manage local (dev) and production deployments for flask-devops-sample.
Image repository and tag are resolved automatically from git unless overridden.

Environments:
  local            Deploy to local/dev environment (k8s/overlays/dev or local Docker)
  prod             Deploy to production environment (k8s/overlays/prod or prod Docker)

Options:
  --k8s            Deploy using Kubernetes Kustomize (default)
  --docker         Build and run using Docker instead of Kubernetes
  --tag TAG        Override container image tag (default: git tag, branch, or sha)
  --dry-run        Render and validate manifests without applying (k8s only)
  --delete         Tear down the environment resources
  -p, --port PORT  Host port for --docker mode (default: 5000)
  -h, --help       Show this help message

Examples:
  ./deploy.sh local
  ./deploy.sh prod
  ./deploy.sh prod --tag sha-a7f0ebb
  ./deploy.sh prod --dry-run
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
    --tag)
      if [[ $# -lt 2 || -z "${2:-}" ]]; then
        echo "Error: --tag requires a value." >&2
        exit 1
      fi
      IMAGE_TAG="$2"
      shift 2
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

IMAGE_TAG="$(resolve_image_tag)"
FULL_IMAGE="${IMAGE_NAME}:${IMAGE_TAG}"

render_manifests() {
  local overlay="$1"
  kubectl kustomize "$overlay" | sed -E "s|image: ghcr\.io/[^:]+:[^[:space:]]+|image: ${FULL_IMAGE}|g"
}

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
      echo "Rendering '$ENV_NAME' manifests with image $FULL_IMAGE..."
      render_manifests "$overlay"
      ;;
    delete)
      echo "Deleting '$ENV_NAME' resources from namespace '$namespace'..."
      kubectl delete -k "$overlay" --ignore-not-found
      ;;
    apply)
      echo "Applying '$ENV_NAME' manifests with image $FULL_IMAGE..."
      if [[ "$ENV_NAME" == "prod" ]]; then
        local existing_jwt resolved_jwt
        existing_jwt="$(kubectl get secret flask-devops-sample-secret -n "$namespace" -o jsonpath='{.data.JWT_SECRET}' 2>/dev/null | base64 -d 2>/dev/null || true)"
        if [[ -n "${JWT_SECRET:-}" ]]; then
          resolved_jwt="$JWT_SECRET"
        elif [[ -n "$existing_jwt" && "$existing_jwt" != change-me* ]]; then
          resolved_jwt="$existing_jwt"
        else
          resolved_jwt="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
        fi
        render_manifests "$overlay" | sed "s|JWT_SECRET: change-me-jwt-secret-in-prod|JWT_SECRET: ${resolved_jwt}|g" | kubectl apply -f -
      else
        render_manifests "$overlay" | kubectl apply -f -
      fi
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

  echo "Building Docker image $FULL_IMAGE..."
  docker build --build-arg "APP_VERSION=$IMAGE_TAG" -t "$FULL_IMAGE" "$SCRIPT_DIR"
  docker rm -f "$container" >/dev/null 2>&1 || true

  if [[ "$ENV_NAME" == "local" ]]; then
    echo "Starting local container '$container' on http://localhost:$PORT..."
    exec docker run --rm --name "$container" -p "$PORT:5000" "$FULL_IMAGE"
  else
    echo "Starting production container '$container' (detached) on port $PORT..."
    docker run -d \
      --name "$container" \
      --restart unless-stopped \
      --read-only \
      --tmpfs /tmp:rw,noexec,nosuid,size=64m \
      --cap-drop ALL \
      --security-opt no-new-privileges:true \
      -p "$PORT:5000" \
      "$FULL_IMAGE"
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
