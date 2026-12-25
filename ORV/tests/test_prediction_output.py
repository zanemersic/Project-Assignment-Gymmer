from pathlib import Path
from types import SimpleNamespace

import cv2 as cv
import numpy as np
import pytest
from fastapi.testclient import TestClient

import api
import main

IMAGE = np.zeros((40, 60, 3), np.uint8)


class FakeYOLO:
    """Kot YOLO: sliko zapiše v save_dir samo pri save=True."""
    names = {0: "burger"}

    def __init__(self, model_path):
        pass

    def predict(self, source, save=False, save_dir=None):
        assert source.shape == IMAGE.shape
        if save:
            Path(save_dir).mkdir(parents=True, exist_ok=True)
            cv.imwrite(str(Path(save_dir) / "image0.jpg"), source)
        return [SimpleNamespace(boxes=[SimpleNamespace(cls=[0], conf=[0.9])])]


@pytest.fixture(autouse=True)
def workdir(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "YOLO", FakeYOLO)
    monkeypatch.setattr(api, "correct_contrast_mpi", lambda file: (IMAGE, {"processes": 4}))
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.mark.parametrize(("url", "expected"), [
    ("/predict/food", {"found": [{"food": "burger", "confidence": 0.9}]}),
    ("/predict/gym", {"found": [{"item": "burger", "confidence": 0.9}]}),
    ("/ppr/predict/food", {"found": [{"food": "burger", "confidence": 0.9}], "ppr": {"processes": 4}}),
])
# Drugo ime bi v Windows prek začasne datoteke prepisalo shranjeni rezultat.
@pytest.mark.parametrize("filename", ["image.jpg", "x/../results_food/image0.jpg"])
def test_api_prediction_writes_no_files(workdir, url, expected, filename):
    tracked = workdir / "test-images/results_food/image0.jpg"
    tracked.parent.mkdir(parents=True)
    tracked.write_bytes(b"tracked")

    image = cv.imencode(".jpg", IMAGE)[1].tobytes()
    response = TestClient(api.app).post(url, files={"file": (filename, image, "image/jpeg")})

    assert (response.status_code, response.json()) == (200, expected)
    assert [path for path in workdir.rglob("*") if path.is_file()] == [tracked]
    assert tracked.read_bytes() == b"tracked"


@pytest.mark.parametrize("predict", [main.predict_food, main.predict_gym])
def test_image_is_saved_only_to_the_given_folder(workdir, predict):
    cv.imwrite("input.png", IMAGE)

    predict("input.png", "model.pt", "runs/out")

    assert {path.name for path in workdir.rglob("*") if path.is_file()} == {"input.png", "image0.jpg"}
    assert (workdir / "runs/out/image0.jpg").is_file()
