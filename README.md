# AI Image Enhancer

A full-stack web application for enhancing images using AI technology. Built with React.js, Tailwind CSS, and Python FastAPI.

## How it works

`POST /api/enhance` takes one JPEG, PNG or WebP upload and returns a PNG upscaled
4x by a pretrained [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) model
(no training involved). The default model, `realesr-general-x4v3`, is the small,
fast Real-ESRGAN variant that suits CPU hosting; `RealESRGAN_x4plus` (sharper,
slower) can be picked with `MODEL_NAME`. Inference is tiled so memory stays
bounded, and transparency is kept.

The server checks every upload by its bytes (not its filename): allowed
formats, a size cap (413 when exceeded), and pixel/dimension caps. Bad input
gets a 400 with a readable `detail` message, which the frontend shows.

## Project Structure

```
.
├── backend/
│   ├── app/
│   │   ├── main.py          # FastAPI app and routes
│   │   ├── config.py        # settings from environment variables
│   │   ├── enhancer.py      # model loading + tiled inference
│   │   ├── models.py        # Real-ESRGAN architectures + pinned weights
│   │   └── validation.py    # upload checks
│   ├── scripts/download_weights.py
│   ├── tests/
│   ├── Dockerfile
│   ├── .env.example
│   ├── requirements.txt
│   └── requirements-dev.txt
└── frontend/
    ├── src/
    │   ├── components/
    │   └── styles/
    ├── public/
    ├── .env.example
    └── package.json
```

## Setup Instructions

### Backend Setup

Requires Python 3.12+.

1. Create a virtual environment:
```bash
cd backend
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
```

2. Install dependencies (CPU-only PyTorch first keeps the install small):
```bash
pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements-dev.txt
```

3. Download the pretrained weights (checksum-verified, about 5 MB; add `--all` for the 64 MB `RealESRGAN_x4plus` too):
```bash
python scripts/download_weights.py
```

4. Run the backend server:
```bash
uvicorn app.main:app --reload
```

The backend server will run on http://localhost:8000. `GET /health` reports
whether the model loaded. Settings come from environment variables or
`backend/.env`; see `backend/.env.example` (CORS origins, model, size caps,
tiling).

5. Run the tests:
```bash
pytest
```
Endpoint tests use a stand-in enhancer and run in under a second; the model
tests run the real weights and are skipped if they are not downloaded.

### Frontend Setup

1. Install dependencies:
```bash
cd frontend
npm install
```

2. Run the development server:
```bash
npm start
```

The frontend will run on http://localhost:3000. It calls the API at
`REACT_APP_API_URL` (default `http://localhost:8000`); see
`frontend/.env.example`.

### Docker (backend)

```bash
cd backend
docker build -t image-enhancer-api .
docker run --rm -p 8080:8080 -e CORS_ORIGINS=http://localhost:3000 image-enhancer-api
curl -F "file=@some-photo.jpg" http://localhost:8080/api/enhance -o enhanced.png
```

The weights are downloaded and verified during the build, so the container
needs no network at startup. Pass `--build-arg MODELS=--all` to include both
models.

## Deploy (AWS)

**Chosen path: Amazon ECS Express Mode (Fargate).** It runs the container
above behind a managed HTTPS load balancer with autoscaling from a single
command. It fits CPU inference: requests can run for tens of seconds and the
4x PNGs can be several MB. Why not the others:

- **App Runner** no longer accepts new customers; AWS points new users to ECS
  Express Mode.
- **Lambda + container** limits buffered responses to 6 MB, and API Gateway
  times out around 30 s by default; large 4x PNGs and CPU inference can exceed
  both.

These steps create billed resources (Fargate tasks, a load balancer, ECR
storage). Check pricing for your region first. Replace `<account>` and
`<region>`.

1. Build and push the image to ECR:
```bash
aws ecr create-repository --repository-name image-enhancer-api --region <region>
aws ecr get-login-password --region <region> | docker login --username AWS --password-stdin <account>.dkr.ecr.<region>.amazonaws.com
cd backend
docker build --platform linux/amd64 -t <account>.dkr.ecr.<region>.amazonaws.com/image-enhancer-api:1 .
docker push <account>.dkr.ecr.<region>.amazonaws.com/image-enhancer-api:1
```

2. Make sure the two IAM roles exist: a task execution role with the
`AmazonECSTaskExecutionRolePolicy` (usually `ecsTaskExecutionRole`) and an
ECS infrastructure role for Express services (the console offers to create
both the first time you open ECS Express Mode).

3. Create the service (2 vCPU / 4 GB, one task to start):
```bash
aws ecs create-express-gateway-service \
  --service-name image-enhancer-api \
  --execution-role-arn arn:aws:iam::<account>:role/ecsTaskExecutionRole \
  --infrastructure-role-arn arn:aws:iam::<account>:role/<express-infrastructure-role> \
  --health-check-path /health \
  --cpu 2048 --memory 4096 --cpu-architecture X86_64 \
  --primary-container '{
    "image": "<account>.dkr.ecr.<region>.amazonaws.com/image-enhancer-api:1",
    "containerPort": 8080,
    "environment": [{"name": "CORS_ORIGINS", "value": "https://<your-frontend-domain>"}]
  }' \
  --scaling-target '{"minTaskCount": 1, "maxTaskCount": 2, "autoScalingMetric": "AVERAGE_CPU", "autoScalingTargetValue": 70}' \
  --query 'service.activeConfigurations[0].ingressPaths[*].endpoint'
```
The command prints the public HTTPS endpoint of the API.

4. Build the frontend against that endpoint and host the static files (for
example S3 + CloudFront, or Amplify Hosting):
```bash
cd frontend
REACT_APP_API_URL=https://<api-endpoint> npm run build   # output in build/
```
Then add the frontend's final URL to `CORS_ORIGINS` on the service if it
changed.

To stop all charges, delete the ECS service, the load balancer it created
(deleted with the service), and the ECR repository.

## Features

- Modern, responsive UI built with React and Tailwind CSS
- Drag-and-drop image upload
- 4x AI upscaling with pretrained Real-ESRGAN
- FastAPI backend for efficient image processing
- CORS enabled for secure frontend-backend communication

## Technologies Used

- Frontend:
  - React.js
  - Tailwind CSS
  - Axios for API calls
  - React Dropzone for file uploads

- Backend:
  - FastAPI
  - Python
  - Pillow for image processing
  - PyTorch + Real-ESRGAN (pretrained) for upscaling