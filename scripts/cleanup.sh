#!/bin/bash
# Clean up cloud resources
set -e

TARGET="${1:-all}"
echo "=== Cleanup: $TARGET ==="

cleanup_gcp() {
    echo "Deleting GCP Cloud Run service..."
    SERVICE_NAME="${2:-llm-serverless}"
    REGION="${3:-europe-west1}"
    gcloud run services delete "$SERVICE_NAME" --region "$REGION" --quiet 2>/dev/null && \
        echo "GCP service deleted" || echo "GCP service not found"
}

cleanup_aws() {
    FUNCTION_NAME="${2:-llm-serverless}"
    REGION="${3:-eu-west-1}"
    REPO_NAME="llm-serverless"

    echo "Deleting Lambda function..."
    aws lambda delete-function --function-name "$FUNCTION_NAME" --region "$REGION" 2>/dev/null && \
        echo "Lambda function deleted" || echo "Lambda function not found"

    echo "Cleaning ECR images..."
    aws ecr batch-delete-image --repository-name "$REPO_NAME" --region "$REGION" \
        --image-ids imageTag=latest 2>/dev/null && \
        echo "ECR image deleted" || echo "ECR image not found"
}

case "$TARGET" in
    gcp) cleanup_gcp "$@" ;;
    aws) cleanup_aws "$@" ;;
    all) cleanup_gcp "$@"; cleanup_aws "$@" ;;
    *)   echo "Usage: $0 [gcp|aws|all]"; exit 1 ;;
esac

echo "Done."
