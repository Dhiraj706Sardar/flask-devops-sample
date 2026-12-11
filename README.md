# Flask DevOps Sample Application

A deliberately small Python Flask app for practising Docker, Kubernetes, and GitHub Actions. It has no database and no complex business logic.

## Requirements

- Python 3.12+
- Docker (for container practice)

## Run locally

```bash
python -m venv .venv
```

Activate the environment:

**Linux/macOS**
```bash
source .venv/bin/activate
```

**Windows PowerShell**
```powershell
.venv\Scripts\Activate.ps1
```

Install dependencies and start the app:

```bash
pip install -r requirements.txt
python app.py
```

Open `http://localhost:5000`.

## API endpoints

| Method | Endpoint | Expected result |
|---|---|---|
| GET | `/` | Welcome message |
| GET | `/health` | Health status |
| GET | `/api/info` | Application information |

## Test with curl

```bash
curl http://localhost:5000/
curl http://localhost:5000/health
curl http://localhost:5000/api/info
```

## Build and run with Docker

Build the image:

```bash
docker build -t flask-devops-app:1.0 .
```

Run a container:

```bash
docker run -d --name flask-app -p 5000:5000 flask-devops-app:1.0
```

Check it:

```bash
docker ps
docker logs flask-app
curl http://localhost:5000/health
```

Stop and remove the container:

```bash
docker stop flask-app
docker rm flask-app
```

## Learning path

1. Run the app locally and test all three endpoints.
2. Build and run the Docker image.
3. Inspect logs and container details; stop and restart the container.
4. Push this project to GitHub.
5. Add a GitHub Actions workflow to build and test the project.
6. Publish the image to a container registry.
7. Deploy the image to a local Kubernetes cluster.

## Notes

- The app listens on `0.0.0.0:5000`, which allows access from outside its container.
- Gunicorn is used as the container's application server.
- This is a learning app, not a production application with authentication or persistent storage.
