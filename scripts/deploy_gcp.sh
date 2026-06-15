#!/bin/bash
# Deploy to Google Cloud Run
set -e

echo "=== GCP Cloud Run Deployment ==="

# Validate gcloud
if ! command -v gcloud &> /dev/null; then
    echo "ERROR: gcloud CLI not installed"
    echo "Install: https://cloud.google.com/sdk/docs/install"
    exit 1
fi

PROJECT_ID=$(gcloud config get-value project 2>/dev/null)
if [ -z "$PROJECT_ID" ]; then
    echo "ERROR: No GCP project set. Run: gcloud config set project YOUR_PROJECT_ID"
    exit 1
fi

# Configuration
SERVICE_NAME="${1:-llm-serverless}"
REGION="${2:-europe-west1}"
MEMORY="8Gi"
CPU="4"
TIMEOUT="300"
CONCURRENCY="1"  # one inference at a time per instance (CPU-bound)

echo "Project:     $PROJECT_ID"
echo "Service:     $SERVICE_NAME"
echo "Region:      $REGION"
echo "Memory/CPU:  $MEMORY / $CPU vCPU"
echo ""

# Enable required APIs
echo "Enabling APIs..."
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com --quiet

# Deploy (builds Docker image via Cloud Build, then deploys)
echo "Deploying (this takes 5-10 min for first build)..."
gcloud run deploy "$SERVICE_NAME" \
    --source . \
    --platform managed \
    --region "$REGION" \
    --allow-unauthenticated \
    --memory "$MEMORY" \
    --cpu "$CPU" \
    --timeout "$TIMEOUT" \
    --concurrency "$CONCURRENCY" \
    --execution-environment gen2 \
    --quiet

# Get URL
SERVICE_URL=$(gcloud run services describe "$SERVICE_NAME" --region "$REGION" --format 'value(status.url)')
echo ""
echo "=== Deployed ==="
echo "URL: $SERVICE_URL"
echo ""
echo "Test:    curl $SERVICE_URL/health"
echo "Delete:  gcloud run services delete $SERVICE_NAME --region $REGION"
