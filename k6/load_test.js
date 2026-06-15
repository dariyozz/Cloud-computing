/**
 * k6 Load Test for Serverless LLM API
 *
 * Uses constant-arrival-rate executor for precise request rate control.
 * Configurable via environment variables: BASE_URL, RATE, DURATION.
 *
 * Usage:
 *   k6 run --env BASE_URL=http://localhost:8080 --env RATE=10 --env DURATION=30s \
 *     --summary-export=results/summary.json k6/load_test.js
 */

import http from "k6/http";
import { check, sleep } from "k6";
import { Trend, Counter } from "k6/metrics";

// ---------------------------------------------------------------------------
// Custom metrics (extracted from server response for accurate measurement)
// ---------------------------------------------------------------------------
const inferenceTime = new Trend("inference_time_ms", true);
const totalServerTime = new Trend("total_server_time_ms", true);
const successCount = new Counter("successful_requests");
const failureCount = new Counter("failed_requests");

// ---------------------------------------------------------------------------
// Configuration from environment variables
// ---------------------------------------------------------------------------
const BASE_URL = __ENV.BASE_URL || "http://localhost:8080";
const RATE = parseInt(__ENV.RATE || "1");
const DURATION = __ENV.DURATION || "30s";

// Standardized ~1000-character prompt for consistent testing
const TEST_PROMPT =
  "Explain the concept of serverless computing in cloud infrastructure. " +
  "Discuss how serverless platforms like AWS Lambda and Google Cloud Run " +
  "handle automatic scaling, cold starts, and resource allocation. " +
  "Compare the pricing models of these two providers, focusing on " +
  "compute time billing, memory allocation costs, and free tier limits. " +
  "Additionally, explain the challenges of deploying machine learning " +
  "models in serverless environments, including container size limits, " +
  "memory constraints, and execution timeouts. What strategies can be " +
  "used to optimize inference latency in these constrained environments? " +
  "Consider techniques such as model quantization, model warm-up during " +
  "container initialization, and efficient memory management. Finally, " +
  "discuss the trade-offs between serverless and traditional server-based " +
  "deployment for AI workloads, considering factors like cost efficiency, " +
  "scalability, and operational complexity. Provide specific examples " +
  "where serverless deployment would be advantageous and where it might " +
  "not be the best choice for production machine learning systems.";

// ---------------------------------------------------------------------------
// k6 options
// ---------------------------------------------------------------------------
export const options = {
  scenarios: {
    constant_load: {
      executor: "constant-arrival-rate",
      duration: DURATION,
      rate: RATE,
      timeUnit: "1s",
      preAllocatedVUs: Math.max(RATE * 2, 10), // enough VUs to handle the rate
      maxVUs: Math.max(RATE * 5, 50),
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.5"],          // less than 50% failures
    http_req_duration: ["p(95)<60000"],     // p95 under 60s
  },
};

// ---------------------------------------------------------------------------
// Test function — called once per iteration (= once per request)
// ---------------------------------------------------------------------------
export default function () {
  const payload = JSON.stringify({
    prompt: TEST_PROMPT,
    max_tokens: 50,
  });

  const params = {
    headers: { "Content-Type": "application/json" },
    timeout: "120s",
  };

  const res = http.post(`${BASE_URL}/generate`, payload, params);

  // Validate response
  const passed = check(res, {
    "status is 200": (r) => r.status === 200,
    "has response body": (r) => r.body && r.body.length > 0,
    "has inference_time_ms": (r) => {
      try {
        return JSON.parse(r.body).inference_time_ms > 0;
      } catch {
        return false;
      }
    },
  });

  if (passed) {
    successCount.add(1);
    try {
      const body = JSON.parse(res.body);
      inferenceTime.add(body.inference_time_ms);
      totalServerTime.add(body.total_time_ms);
    } catch {
      // body parse failed, metrics from k6 still captured
    }
  } else {
    failureCount.add(1);
  }
}

// ---------------------------------------------------------------------------
// Setup — verify the service is reachable before testing
// ---------------------------------------------------------------------------
export function setup() {
  const healthRes = http.get(`${BASE_URL}/health`, { timeout: "30s" });
  const ok = check(healthRes, {
    "health check passed": (r) => r.status === 200,
  });
  if (!ok) {
    console.error(`Health check failed: ${healthRes.status} ${healthRes.body}`);
    throw new Error("Service not healthy — aborting test");
  }

  const info = JSON.parse(healthRes.body);
  console.log(`Platform: ${info.platform}, Model loaded: ${info.model_loaded}`);
  console.log(`Test config: rate=${RATE} req/s, duration=${DURATION}`);
  console.log(`Prompt length: ${TEST_PROMPT.length} characters`);
}
