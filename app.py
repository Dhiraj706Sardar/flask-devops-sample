import os

from flask import Flask, jsonify

app = Flask(__name__)

@app.get("/")
def home():
    return jsonify({
        "message": "Hello from the Flask DevOps sample application!",
        "status": "running"
    })

@app.get("/health")
def health():
    return jsonify({"status": "healthy"}), 200

@app.get("/api/info")
def info():
    return jsonify({
        "application": "flask-devops-sample",
        "version": os.getenv("APP_VERSION", "1.0.0"),
        "purpose": "Docker, Kubernetes, and GitHub Actions practice"
    })

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
