---
description: Project conventions and DevOps guardrails for flask-devops-sample
---

# flask-devops-sample Guidelines

- **No hardcoded image references or release tags**: Keep `deploy.sh` resolving the GHCR repository from `git remote get-url origin` (lowercased) and the tag dynamically from `--tag`, git tags, or branch/SHA. Keep `k8s/overlays/*/kustomization.yaml` defaulted to `main` rather than unpublished semver tags.
- **Runtime-only `requirements.txt`**: Keep `requirements.txt` limited to production runtime dependencies (`Flask`, `gunicorn`). Write tests using Python's standard-library `unittest` (compatible with `pytest`) so the production Docker image stays minimal.
- **Restricted Pod Security & Non-Root**: Maintain numeric `10001:10001` ownership in `Dockerfile` and `restricted` PodSecurity compatibility (`readOnlyRootFilesystem: true`, `/tmp` `emptyDir`, Gunicorn `--worker-tmp-dir /dev/shm`) in `k8s/base/deployment.yaml`.
- **Verification**: Validate Kustomize overlays with `./deploy.sh local --dry-run` and `./deploy.sh prod --dry-run` (or `kubectl kustomize`) and workflow YAML after edits.
