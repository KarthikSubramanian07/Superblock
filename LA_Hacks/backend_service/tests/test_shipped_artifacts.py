from __future__ import annotations

import unittest
import warnings
from unittest.mock import patch

from fastapi.testclient import TestClient
from sklearn.exceptions import InconsistentVersionWarning

from app import als_model_loader, model_loader
from app.main import app
from app.settings import Settings
from tests.test_als import make_valid_als_payload
from tests.test_api import make_valid_feature_payload


class ShippedArtifactTests(unittest.TestCase):
    """The other tests train throwaway models; these load the committed ones."""

    def setUp(self) -> None:
        shipped = Settings()
        for module in (model_loader, als_model_loader):
            patcher = patch.object(module, "get_settings", return_value=shipped)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.reload_models()
        self.addCleanup(self.reload_models)
        self.client = TestClient(app)

    @staticmethod
    def reload_models() -> None:
        model_loader.reload_loaded_model()
        als_model_loader.reload_loaded_als_model()

    def test_shipped_models_load_and_predict(self) -> None:
        with warnings.catch_warnings():
            warnings.simplefilter("error", InconsistentVersionWarning)
            self.assertEqual(self.client.get("/health").json()["status"], "ready")
            self.assertEqual(self.client.get("/als/health").json()["status"], "ready")

        context = self.client.post(
            "/predict/context", json={"features": make_valid_feature_payload()}
        )
        self.assertEqual(context.status_code, 200)
        self.assertAlmostEqual(sum(context.json()["probabilities"].values()), 1.0, places=6)

        als = self.client.post("/predict/als", json={"features": make_valid_als_payload()})
        self.assertEqual(als.status_code, 200)
        self.assertTrue(0.0 <= als.json()["als_score"] <= 1.0)


if __name__ == "__main__":
    unittest.main()
