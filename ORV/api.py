import uvicorn
import json
import logging
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from main import detect_food, predict_food, predict_gym
from mpi_contrast import InvalidImageError, correct_contrast_mpi

logger = logging.getLogger("uvicorn.error")

app = FastAPI(title="Gymmer Vision API", description="Združen API za hrano in fitnes")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Pomožna funkcija: slika gre v obdelavo neposredno, brez zapisa na disk
def process_upload(file: UploadFile, predict_function, model_path):
    return json.loads(predict_function(file.file, model_path))

# ---------------------------------------------------------
# 1. API KONČNA TOČKA ZA HRANO
# ---------------------------------------------------------
@app.post("/predict/food")
async def api_detect_food(file: UploadFile = File(...)):
    try:
        model_path = r"models/food/best.pt"
        return process_upload(file, predict_food, model_path)
    except Exception as e:
        return {"error": str(e)}

# ---------------------------------------------------------
# 2. API KONČNA TOČKA ZA FITNES OPREMO
# ---------------------------------------------------------
@app.post("/predict/gym")
async def api_detect_gym(file: UploadFile = File(...)):
    try:
        model_path = r"models/gym/best.pt"
        return process_upload(file, predict_gym, model_path)
    except Exception as e:
        return {"error": str(e)}

# ---------------------------------------------------------
# 3. API KONČNA TOČKA ZA HRANO S PORAZDELJENIM POPRAVKOM KONTRASTA (PPR)
# ---------------------------------------------------------
# Navaden def: FastAPI ga požene v ločeni niti, zato čakanje na MPI ne ustavi drugih zahtevkov.
@app.post("/ppr/predict/food")
def api_detect_food_mpi(file: UploadFile = File(...)):
    """
    Kontrast slike popravijo procesi MPI (mapa PPR), popravljeno sliko nato dobi YOLO.
    Odgovor je enak kot pri /predict/food, v ključu "ppr" je dodan opis delitve dela.
    """
    try:
        img, metrics = correct_contrast_mpi(file.file)
    except InvalidImageError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except TimeoutError:
        logger.exception("MPI ni končal v dovoljenem času")
        raise HTTPException(status_code=504, detail="Distributed image processing timed out.")
    except (ImportError, OSError, RuntimeError, ValueError):
        # Poti, imena računalnikov in izpis MPI ostanejo v dnevniku strežnika.
        logger.exception("Zagon MPI ni uspel")
        raise HTTPException(status_code=503, detail="Distributed image processing is not available.")

    result = json.loads(detect_food(img, r"models/food/best.pt"))
    result["ppr"] = metrics
    return result

if __name__ == "__main__":
    # Vse skupaj zdaj teče na enem portu (8001)
    uvicorn.run(app, host="0.0.0.0", port=8001)