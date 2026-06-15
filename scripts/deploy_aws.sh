#!/bin/bash
# Deploy to AWS Lambda (container image)
set -e

echo "=== AWS Lambda Deployment ==="

# Validate tools
for cmd in aws docker; do
    if ! command -v $cmd &> /dev/null; then
        echo "ERROR: $cmd not installed"
        exit 1
    fi
done

ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text 2>/dev/null)
if [ -z "$ACCOUNT_ID" ]; then
    echo "ERROR: AWS not configured. Run: aws configure"
    exit 1
fi

# Configuration
FUNCTION_NAME="${1:-llm-serverless}"
REGION="${2:-eu-west-1}"
MEMORY="3008"       # MB (Lambda max for free tier-friendly usage)
TIMEOUT="300"       # seconds
REPO_NAME="llm-serverless"
ECR_REPO="$ACCOUNT_ID.dkr.ecr.$REGION.amazonaws.com/$REPO_NAME"

echo "Account:   $ACCOUNT_ID"
echo "Function:  $FUNCTION_NAME"
echo "Region:    $REGION"
echo "Memory:    ${MEMORY}MB"
echo ""

# 1. Create ECR repository
echo "Setting up ECR..."
if ! aws ecr describe-repositories --repository-names "$REPO_NAME" --region "$REGION" > /dev/null 2>&1; then
    aws ecr create-repository --repository-name "$REPO_NAME" --region "$REGION" --query 'repository.repositoryUri' --output text
    echo "ECR repository created"
else
    echo "ECR repository exists"
fi

# 2. Login to ECR
echo "Logging into ECR..."
aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$ECR_REPO"

# 3. Build and push
echo "Building Docker image..."
docker build --provenance=false -t "$REPO_NAME" .
docker tag "$REPO_NAME:latest" "$ECR_REPO:latest"

echo "Pushing to ECR..."
docker push "$ECR_REPO:latest"
IMAGE_URI="$ECR_REPO:latest"

# 4. Create or update Lambda function
if aws lambda get-function --function-name "$FUNCTION_NAME" --region "$REGION" > /dev/null 2>&1; then
    echo "Updating existing function..."
    aws lambda update-function-code \
        --function-name "$FUNCTION_NAME" \
        --image-uri "$IMAGE_URI" \
        --region "$REGION" \
        --query 'FunctionArn' --output text

    aws lambda wait function-updated --function-name "$FUNCTION_NAME" --region "$REGION"

    aws lambda update-function-configuration \
        --function-name "$FUNCTION_NAME" \
        --memory-size "$MEMORY" \
        --timeout "$TIMEOUT" \
        --region "$REGION" > /dev/null 2>&1
else
    echo "Creating new function..."
    ROLE_NAME="${FUNCTION_NAME}-role"

    # Create IAM role if needed
    if ! aws iam get-role --role-name "$ROLE_NAME" > /dev/null 2>&1; then
        TRUST_POLICY='{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}'
        ROLE_ARN=$(aws iam create-role \
            --role-name "$ROLE_NAME" \
            --assume-role-policy-document "$TRUST_POLICY" \
            --query 'Role.Arn' --output text)

        aws iam attach-role-policy \
            --role-name "$ROLE_NAME" \
            --policy-arn "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"

        echo "Waiting for IAM role propagation..."
        sleep 10
    else
        ROLE_ARN=$(aws iam get-role --role-name "$ROLE_NAME" --query 'Role.Arn' --output text)
    fi

    aws lambda create-function \
        --function-name "$FUNCTION_NAME" \
        --package-type Image \
        --code "ImageUri=$IMAGE_URI" \
        --role "$ROLE_ARN" \
        --memory-size "$MEMORY" \
        --timeout "$TIMEOUT" \
        --region "$REGION" \
        --architectures x86_64 \
        --query 'FunctionArn' --output text
fi

# 5. Set up Function URL
echo "Setting up Function URL..."
FUNCTION_URL=$(aws lambda list-function-url-configs \
    --function-name "$FUNCTION_NAME" --region "$REGION" \
    --query 'FunctionUrlConfigs[0].FunctionUrl' --output text 2>/dev/null)

if [ "$FUNCTION_URL" == "None" ] || [ -z "$FUNCTION_URL" ]; then
    FUNCTION_URL=$(aws lambda create-function-url-config \
        --function-name "$FUNCTION_NAME" --auth-type NONE --region "$REGION" \
        --query 'FunctionUrl' --output text)

    aws lambda add-permission \
        --function-name "$FUNCTION_NAME" \
        --statement-id FunctionURLAllowPublicAccess \
        --action lambda:InvokeFunctionUrl \
        --principal "*" \
        --function-url-auth-type NONE \
        --region "$REGION" > /dev/null 2>&1 || true
fi

echo ""
echo "=== Deployed ==="
echo "URL: $FUNCTION_URL"
echo ""
echo "Test:    curl ${FUNCTION_URL}health"
echo "Delete:  bash scripts/cleanup.sh aws"
