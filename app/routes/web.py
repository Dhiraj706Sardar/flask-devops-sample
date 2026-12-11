from flask import Blueprint, jsonify, render_template, request

web_bp = Blueprint("web", __name__)


@web_bp.get("/")
def home():
    """Serve the Task Tracker UI to browsers and JSON status to API clients."""
    best = request.accept_mimetypes.best_match(["application/json", "text/html"])
    if best == "text/html" and request.accept_mimetypes["text/html"] > request.accept_mimetypes["application/json"]:
        return render_template("index.html")

    return jsonify(
        {
            "message": "Hello from the Flask DevOps Task Tracker!",
            "status": "running",
        }
    )
