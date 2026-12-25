# ORV

## Setup

### 1. Create and Activate a Python Virtual Environment

> Requires Python 3.12+

```bash
python -m venv venv
```

**Windows**

```bash
venv\Scripts\activate
```

**Linux / macOS**

```bash
source venv/bin/activate
```

### 2. Install Dependencies

```bash
pip install -r requirements.txt
```

Required packages include:

* fastapi
* uvicorn
* ultralytics
* opencv-python
* numpy
* Pillow
* python-dotenv
* roboflow

### 3. Configure Environment Variables

Create a `.env` file in the project root:

```env
ROBOFLOW_API_KEY=your_api_key_here
```

---

## Usage

### 1. Start the API Server

Run the FastAPI application using Uvicorn:

```bash
uvicorn api:app --host 0.0.0.0 --port 8001 --reload
```

Alternatively:

```bash
python api.py
```

The API will be available at:

```text
http://localhost:8001
```

Interactive Swagger documentation:

```text
http://localhost:8001/docs
```

---

### 2. Command Line Inference

#### Food Detection

```bash
python main.py path/to/image.jpg food
```

#### Gym Equipment Detection

```bash
python main.py path/to/image.jpg gym
```

Results are printed as JSON and annotated images are saved to `runs/food` or `runs/gym`, which Git ignores. The API saves no images.

---

### 3. Profile Theme Generation

Generate a UI color theme from an image:

```bash
python profile_theme.py path/to/profile_pic.jpg
```

Returns:

* Dominant color
* Secondary complementary color
* Recommended text color
* CSS gradient string

---

## API Endpoints

### POST `/predict/food`

Upload a food image and detect food items.

**Confidence Threshold:** > 10%

Example response:

```json
{
  "found": [
    {
      "food": "Pizza",
      "confidence": 0.85
    },
    {
      "food": "Tomato",
      "confidence": 0.62
    }
  ]
}
```

---

### POST `/predict/gym`

Upload an image containing gym equipment.

**Confidence Threshold:** > 50%

Example response:

```json
{
  "found": [
    {
      "item": "treadmill",
      "confidence": 0.92
    }
  ]
}
```

### POST `/ppr/predict/food`

Same as `/predict/food`, except that the contrast is corrected by the MPI program from [`PPR`](../PPR/README.md) instead of CLAHE. The image is scaled down to a width of 1024 px and broadcast to all processes, each process corrects its own rows, and the gathered image goes straight to YOLO.

The response has an additional `ppr` key that shows how the work was divided:

```json
{
  "found": [{ "food": "Pizza", "confidence": 0.85 }],
  "ppr": {
    "width": 1024,
    "height": 768,
    "processes": 4,
    "gather": "MPI_Gather",
    "timing": { "algorithm_seconds": 0.0019 },
    "ranks": [{ "rank": 0, "host": "node1", "first_row": 0, "rows": 192 }],
    "launch_seconds": 0.33
  }
}
```

(`timing` and `ranks` are shortened here.)

| Status | Meaning |
| ------ | ------- |
| 400 | The uploaded file is not an image |
| 503 | MPI could not run: not installed, not built, wrong settings or a computer failed during the run |
| 504 | MPI did not finish within `PPR_TIMEOUT` |

The reason for a 503 or 504 is written to the server log, not to the response.

**Setup.** The endpoint needs Linux or WSL with Open MPI. Clone the repository inside WSL: a Windows checkout may have CRLF line endings, which break the shell scripts in `PPR`. From the repository root, with the virtual environment from [Setup](#setup) active:

```bash
sudo apt install -y build-essential openmpi-bin libopenmpi-dev python3-venv
make -C PPR
cd ORV
uvicorn api:app --host 0.0.0.0 --port 8001 --env-file .env
```

The Docker image contains Open MPI and the MPI program, so this endpoint also works there, with local processes only. From the repository root run `docker compose up --build orv-api`; in Docker leave `PPR_HOSTFILE` unset. Without Compose, build the image with `docker build --build-context ppr=PPR ORV`. If the `orv-api` container is running, stop it first, because it uses the same port.

**Settings** are read from the server environment (`ORV/.env`). The names and the arguments for several computers are the same as in `PPR/scripts/run_distributed.sh`.

| Variable | Default | Meaning |
| -------- | ------- | ------- |
| `PPR_PROCESSES` | `4` | Number of MPI processes |
| `PPR_TIMEOUT` | `20` | Seconds for one MPI run, including waiting for the previous one. Keep it below 24: stopping a stuck run can take another 6 s and the RAI backend gives up after 30 s |
| `PPR_HOSTFILE` | not set | Absolute path to the hostfile, with this computer first. Unreachable computers are skipped. If not set, or if no other computer is available, all processes run on this computer |
| `PPR_BINARY` | `PPR/build/contrast_mpi`; with a hostfile `~/.local/lib/gymmer-ppr/contrast_mpi` | MPI program, on the same absolute path on every computer |
| `PPR_INTERFACE` | `tailscale0` | Network interface between the computers, empty to let MPI choose |
| `PPR_HWLOC_NO_GL` | `0` | `1` if MPI hangs in WSL (see `PPR/README.md`) |
| `PPR_LAUNCH_AGENT` | `orted_no_gl.sh` next to `PPR_BINARY` | Used only with `PPR_HWLOC_NO_GL=1` and a hostfile |

**Phone.** The RAI backend calls `{ORV_API_URL}/predict/food`, so the phone starts using MPI when `RAI/backend/.env` contains the following line. Remove `/ppr` to switch back.

```env
ORV_API_URL=http://<orv-ip>:8001/ppr
```

---

## Model Training

### Download Dataset

The dataset is managed through Roboflow.

Download the latest YOLO-formatted dataset:

```bash
python prenos_podatkov.py
```

### Train the Model

```bash
python train.py
```

Training configuration:

| Parameter  | Value   |
| ---------- | ------- |
| Model      | YOLO11m |
| Epochs     | 150     |
| Image Size | 640     |
| Batch Size | 8       |
| Patience   | 25      |
| Device     | GPU (0) |

Resume interrupted training:

```bash
python resume.py
```

---

## Performance (Food Model)

Latest training results:

* mAP50: 0.633
* Dataset Size: 9,339 images
* Instances: 23,881

Top performing classes:

| Class             | mAP50 |
| ----------------- | ----- |
| Rice              | 0.815 |
| French Fries      | 0.815 |
| Mung Bean Sprouts | 0.927 |
| Pizza             | 0.781 |

---

## Project Structure

```text
├── api.py               # FastAPI server setup and routes
├── main.py              # YOLO inference and JSON formatting
├── process.py           # Image preprocessing
├── mpi_contrast.py      # Contrast correction with MPI (PPR)
├── profile_theme.py     # Theme generation utility
├── train.py             # YOLO11 training configuration
├── resume.py            # Resume training utility
├── prenos_podatkov.py   # Roboflow dataset download script
└── models/
    ├── food/
    │   └── best.pt
    └── gym/
        └── best.pt
```
****
