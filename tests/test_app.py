import unittest

from app import app


class FlaskAppTestCase(unittest.TestCase):
    """Unit tests for the Flask DevOps sample application endpoints."""

    def setUp(self):
        app.config["TESTING"] = True
        self.client = app.test_client()

    def test_home_returns_running_status(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content_type, "application/json")
        self.assertEqual(
            response.get_json(),
            {
                "message": "Hello from the Flask DevOps sample application!",
                "status": "running",
            },
        )

    def test_health_returns_healthy(self):
        response = self.client.get("/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content_type, "application/json")
        self.assertEqual(response.get_json(), {"status": "healthy"})

    def test_info_returns_application_metadata(self):
        response = self.client.get("/api/info")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content_type, "application/json")
        self.assertEqual(
            response.get_json(),
            {
                "application": "flask-devops-sample",
                "version": "1.0.0",
                "purpose": "Docker, Kubernetes, and GitHub Actions practice",
            },
        )

    def test_unknown_route_returns_404(self):
        response = self.client.get("/nonexistent")

        self.assertEqual(response.status_code, 404)

    def test_post_not_allowed_on_get_endpoints(self):
        for path in ("/", "/health", "/api/info"):
            with self.subTest(path=path):
                response = self.client.post(path)
                self.assertEqual(response.status_code, 405)


if __name__ == "__main__":
    unittest.main()
