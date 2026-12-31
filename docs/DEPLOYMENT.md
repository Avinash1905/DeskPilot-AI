# DeskPilot-AI Deployment Guide

## 1. Local Python Development

```bash
pip install -e ".[api,dev]"
deskpilot serve --host 127.0.0.1 --port 8000 --reload
```

Frontend dev server:

```bash
cd frontend
npm install
npm run dev
```

## 2. Docker Compose

Start the API service:

```bash
docker compose -f infra/docker-compose.yml up --build -d
```

Start both the API and the Vite UI dev server:

```bash
docker compose -f infra/docker-compose.yml --profile ui up --build
```

Verify health:

```bash
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/ready
```

## 3. Kubernetes

Apply the baseline Deployment and Service manifests:

```bash
kubectl apply -f infra/k8s/deployment.yaml
kubectl rollout status deployment/deskpilot-api
```

Tune replicas, ingress, resource limits, and safety defaults using `infra/helm/values.yaml`.

## 4. Production Hardening Checklist

- Place TLS termination (Ingress / reverse proxy) in front of the API.
- Restrict `cors_origins` to trusted UI origins only.
- Enable API key authentication or mTLS for multi-user deployments.
- Mount persistent storage for `/app/workspace` when state persistence is required across pod restarts.
