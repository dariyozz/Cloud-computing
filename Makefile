.PHONY: build run-local test-local test-gcp test-aws test-all analyze deploy-gcp deploy-aws clean

# --- Configuration ---
GCP_URL ?= https://llm-serverless-1024780686756.europe-west1.run.app
AWS_URL ?= https://6462tqmo4pbrwudo2g2fohlgny0rwgbh.lambda-url.eu-west-1.on.aws
RATES ?= 1,5,10,25,50,100
DURATION ?= 30s
IMAGE_NAME ?= llm-serverless

# --- Docker ---
build:
	docker build -t $(IMAGE_NAME) .

run-local:
	docker run --rm -p 8080:8080 $(IMAGE_NAME)

# --- Deployment ---
deploy-gcp:
	bash scripts/deploy_gcp.sh

deploy-aws:
	bash scripts/deploy_aws.sh

# --- Load Testing with k6 ---
# Run against local Docker container
test-local:
	@for rate in $$(echo $(RATES) | tr ',' ' '); do \
		echo "=== Testing rate=$$rate req/s ==="; \
		mkdir -p results/local; \
		k6 run \
			--env BASE_URL=http://localhost:8080 \
			--env RATE=$$rate \
			--env DURATION=$(DURATION) \
			--out json=results/local/k6_rate_$${rate}.json \
			--summary-export=results/local/summary_rate_$${rate}.json \
			k6/load_test.js; \
		echo ""; \
	done

# Run against deployed GCP service
test-gcp:
	@for rate in $$(echo $(RATES) | tr ',' ' '); do \
		echo "=== GCP rate=$$rate req/s ==="; \
		mkdir -p results/gcp; \
		k6 run \
			--env BASE_URL=$(GCP_URL) \
			--env RATE=$$rate \
			--env DURATION=$(DURATION) \
			--out json=results/gcp/k6_rate_$${rate}.json \
			--summary-export=results/gcp/summary_rate_$${rate}.json \
			k6/load_test.js; \
		echo ""; \
	done

# Run against deployed AWS Lambda
test-aws:
	@for rate in $$(echo $(RATES) | tr ',' ' '); do \
		echo "=== AWS rate=$$rate req/s ==="; \
		mkdir -p results/aws; \
		k6 run \
			--env BASE_URL=$(AWS_URL) \
			--env RATE=$$rate \
			--env DURATION=$(DURATION) \
			--out json=results/aws/k6_rate_$${rate}.json \
			--summary-export=results/aws/summary_rate_$${rate}.json \
			k6/load_test.js; \
		echo ""; \
	done

# Run full test suite on both platforms
test-all: test-gcp test-aws

PYTHON ?= python3

# --- Analysis ---
analyze:
	$(PYTHON) analysis/analyze.py --results-dir results

# --- Cleanup ---
clean:
	bash scripts/cleanup.sh all

clean-results:
	rm -rf results/
