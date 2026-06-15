"""
Analyze k6 load test results and generate plots + text summaries.

Reads k6 summary JSON files from results/gcp/ and results/aws/,
produces comparison plots (execution time, throughput, speedup) and
text analysis (scalability, elasticity, cost).

Usage:
    python analysis/analyze.py --results-dir results
"""

import argparse
import json
import os
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

# Publication-quality plot settings
plt.rcParams.update({
    "figure.figsize": (10, 6),
    "font.size": 12,
    "axes.grid": True,
    "grid.alpha": 0.3,
    "figure.dpi": 150,
    "savefig.dpi": 300,
})

# Colors for each platform
COLORS = {"gcp": "#4285F4", "aws": "#FF9900"}
LABELS = {"gcp": "GCP Cloud Run", "aws": "AWS Lambda"}


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------
def load_summaries(results_dir: str, platform: str) -> list[dict]:
    """Load k6 summary JSON files for a platform, sorted by request rate."""
    platform_dir = Path(results_dir) / platform
    if not platform_dir.exists():
        return []

    summaries = []
    for f in sorted(platform_dir.glob("summary_rate_*.json")):
        try:
            rate = int(f.stem.split("_")[-1])
            with open(f) as fp:
                data = json.load(fp)
            data["_rate"] = rate
            summaries.append(data)
        except (ValueError, json.JSONDecodeError) as e:
            print(f"  Warning: skipping {f.name}: {e}")

    summaries.sort(key=lambda d: d["_rate"])
    return summaries


def extract_metrics(summaries: list[dict]) -> dict:
    """Extract key metrics from k6 summary data."""
    rates = []
    mean_latency = []
    p95_latency = []
    throughput = []
    error_rate = []

    for s in summaries:
        rate = s["_rate"]
        rates.append(rate)

        # HTTP request duration (milliseconds)
        http_dur = s.get("metrics", {}).get("http_req_duration", {})
        # Prefer successful request duration to avoid skew from fast failures (e.g. 429)
        http_dur_success = s.get("metrics", {}).get("http_req_duration{expected_response:true}", http_dur)
        mean_latency.append(http_dur_success.get("avg", 0))
        p95_latency.append(http_dur_success.get("p(95)", 0))

        # Throughput: actual successful requests per second
        succ_reqs = s.get("metrics", {}).get("successful_requests", {})
        if succ_reqs and "rate" in succ_reqs:
            throughput.append(succ_reqs.get("rate", 0))
        else:
            http_reqs = s.get("metrics", {}).get("http_reqs", {})
            http_fails = s.get("metrics", {}).get("http_req_failed", {})
            fail_rate = http_fails.get("value", 0)
            throughput.append(http_reqs.get("rate", 0) * (1 - fail_rate))

        # Error rate (value is the fraction, so multiply by 100 for percentage)
        http_fails = s.get("metrics", {}).get("http_req_failed", {})
        error_rate.append(http_fails.get("value", 0) * 100)

    return {
        "rates": rates,
        "mean_latency_ms": mean_latency,
        "p95_latency_ms": p95_latency,
        "throughput_rps": throughput,
        "error_rate_pct": error_rate,
    }


# ---------------------------------------------------------------------------
# Plotting
# ---------------------------------------------------------------------------
def plot_execution_time(gcp: dict, aws: dict, out_dir: Path):
    """Plot mean and p95 latency vs request rate for both platforms."""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14, 6))

    # Mean latency
    if gcp["rates"]:
        ax1.plot(gcp["rates"], gcp["mean_latency_ms"], "o-",
                 color=COLORS["gcp"], label=LABELS["gcp"], linewidth=2)
    if aws["rates"]:
        ax1.plot(aws["rates"], aws["mean_latency_ms"], "s-",
                 color=COLORS["aws"], label=LABELS["aws"], linewidth=2)
    ax1.set_xlabel("Request Rate (req/s)")
    ax1.set_ylabel("Mean Latency (ms)")
    ax1.set_title("Mean Execution Time")
    ax1.legend()
    ax1.set_xscale("log") if max(gcp.get("rates", [1]) + aws.get("rates", [1])) > 20 else None

    # P95 latency
    if gcp["rates"]:
        ax2.plot(gcp["rates"], gcp["p95_latency_ms"], "o-",
                 color=COLORS["gcp"], label=LABELS["gcp"], linewidth=2)
    if aws["rates"]:
        ax2.plot(aws["rates"], aws["p95_latency_ms"], "s-",
                 color=COLORS["aws"], label=LABELS["aws"], linewidth=2)
    ax2.set_xlabel("Request Rate (req/s)")
    ax2.set_ylabel("P95 Latency (ms)")
    ax2.set_title("P95 Execution Time")
    ax2.legend()

    fig.suptitle("Execution Time: GCP Cloud Run vs AWS Lambda", fontsize=14, fontweight="bold")
    plt.tight_layout()
    fig.savefig(out_dir / "execution_time.png", bbox_inches="tight")
    plt.close(fig)
    print(f"  Saved: {out_dir / 'execution_time.png'}")


def plot_throughput(gcp: dict, aws: dict, out_dir: Path):
    """Plot actual throughput vs target request rate."""
    fig, ax = plt.subplots()

    max_rate = max(gcp.get("rates", [1]) + aws.get("rates", [1]))
    ideal = list(range(1, max_rate + 1))
    ax.plot(ideal, ideal, "--", color="gray", alpha=0.5, label="Ideal (target = actual)")

    if gcp["rates"]:
        ax.plot(gcp["rates"], gcp["throughput_rps"], "o-",
                color=COLORS["gcp"], label=LABELS["gcp"], linewidth=2)
    if aws["rates"]:
        ax.plot(aws["rates"], aws["throughput_rps"], "s-",
                color=COLORS["aws"], label=LABELS["aws"], linewidth=2)

    ax.set_xlabel("Target Request Rate (req/s)")
    ax.set_ylabel("Actual Throughput (req/s)")
    ax.set_title("Throughput: GCP Cloud Run vs AWS Lambda", fontsize=14, fontweight="bold")
    ax.legend()
    plt.tight_layout()
    fig.savefig(out_dir / "throughput.png", bbox_inches="tight")
    plt.close(fig)
    print(f"  Saved: {out_dir / 'throughput.png'}")


def plot_speedup(gcp: dict, aws: dict, out_dir: Path):
    """Plot speedup (throughput scaling relative to baseline)."""
    fig, ax = plt.subplots()

    for platform, data, color in [("gcp", gcp, COLORS["gcp"]), ("aws", aws, COLORS["aws"])]:
        if not data["throughput_rps"]:
            continue
        baseline = data["throughput_rps"][0] if data["throughput_rps"][0] > 0 else 1
        speedup = [t / baseline for t in data["throughput_rps"]]
        ax.plot(data["rates"], speedup, "o-", color=color,
                label=LABELS[platform], linewidth=2)

    # Ideal linear speedup
    if gcp["rates"] or aws["rates"]:
        rates = gcp["rates"] or aws["rates"]
        baseline_rate = rates[0] if rates[0] > 0 else 1
        ideal_speedup = [r / baseline_rate for r in rates]
        ax.plot(rates, ideal_speedup, "--", color="gray", alpha=0.5, label="Ideal linear")

    ax.set_xlabel("Request Rate (req/s)")
    ax.set_ylabel("Speedup (relative to baseline)")
    ax.set_title("Speedup: GCP Cloud Run vs AWS Lambda", fontsize=14, fontweight="bold")
    ax.legend()
    plt.tight_layout()
    fig.savefig(out_dir / "speedup.png", bbox_inches="tight")
    plt.close(fig)
    fig.savefig(out_dir / "speedup.png", bbox_inches="tight")
    plt.close(fig)
    print(f"  Saved: {out_dir / 'speedup.png'}")


def plot_error_rate(gcp: dict, aws: dict, out_dir: Path):
    """Plot error rate vs request rate."""
    fig, ax = plt.subplots()

    if gcp["rates"]:
        ax.plot(gcp["rates"], gcp["error_rate_pct"], "o-",
                color=COLORS["gcp"], label=LABELS["gcp"], linewidth=2)
    if aws["rates"]:
        ax.plot(aws["rates"], aws["error_rate_pct"], "s-",
                color=COLORS["aws"], label=LABELS["aws"], linewidth=2)

    ax.set_xlabel("Request Rate (req/s)")
    ax.set_ylabel("Error Rate (%)")
    ax.set_title("Error Rate: GCP Cloud Run vs AWS Lambda", fontsize=14, fontweight="bold")
    ax.legend()
    ax.set_ylim(bottom=-1, top=105)  # Percentage scale
    plt.tight_layout()
    fig.savefig(out_dir / "error_rate.png", bbox_inches="tight")
    plt.close(fig)
    print(f"  Saved: {out_dir / 'error_rate.png'}")


# ---------------------------------------------------------------------------
# Text analysis
# ---------------------------------------------------------------------------
def analyze_scalability(gcp: dict, aws: dict) -> str:
    """Generate scalability analysis text."""
    lines = ["=" * 60, "SCALABILITY ANALYSIS", "=" * 60, ""]

    for platform, data in [("GCP Cloud Run", gcp), ("AWS Lambda", aws)]:
        if not data["rates"]:
            continue
        lines.append(f"--- {platform} ---")

        if len(data["mean_latency_ms"]) >= 2:
            lat_increase = data["mean_latency_ms"][-1] / max(data["mean_latency_ms"][0], 1)
            lines.append(f"  Latency increase (lowest to highest rate): {lat_increase:.1f}x")

        if len(data["throughput_rps"]) >= 2:
            target = data["rates"][-1]
            actual = data["throughput_rps"][-1]
            efficiency = (actual / target * 100) if target > 0 else 0
            lines.append(f"  Throughput efficiency at {target} req/s: {efficiency:.1f}%")

        max_err_idx = np.argmax(data["error_rate_pct"]) if data["error_rate_pct"] else 0
        if data["error_rate_pct"] and data["error_rate_pct"][max_err_idx] > 0:
            lines.append(f"  Peak error rate: {data['error_rate_pct'][max_err_idx]:.1f}% "
                         f"at {data['rates'][max_err_idx]} req/s")
        else:
            lines.append("  No errors observed across all rates")
        lines.append("")

    return "\n".join(lines)


def analyze_elasticity(gcp: dict, aws: dict) -> str:
    """Generate elasticity analysis text."""
    lines = ["=" * 60, "ELASTICITY ANALYSIS", "=" * 60, ""]
    lines.append(
        "Elasticity measures how well the platform adapts to changing load.\n"
        "Key indicators: latency stability, error rate under load spikes,\n"
        "and throughput consistency.\n"
    )

    for platform, data in [("GCP Cloud Run", gcp), ("AWS Lambda", aws)]:
        if not data["rates"] or len(data["rates"]) < 2:
            continue
        lines.append(f"--- {platform} ---")

        # Latency stability: coefficient of variation
        if data["mean_latency_ms"]:
            mean_lat = np.mean(data["mean_latency_ms"])
            std_lat = np.std(data["mean_latency_ms"])
            cv = (std_lat / mean_lat * 100) if mean_lat > 0 else 0
            lines.append(f"  Latency variation (CV): {cv:.1f}%")
            if cv < 20:
                lines.append("  -> Excellent: latency remains stable across load levels")
            elif cv < 50:
                lines.append("  -> Good: moderate latency increase under higher load")
            else:
                lines.append("  -> Poor: significant latency degradation under load")

        # Error resilience
        any_errors = any(e > 0 for e in data["error_rate_pct"])
        if not any_errors:
            lines.append("  Error resilience: 100% success across all rates")
        else:
            first_err_rate = next(
                (data["rates"][i] for i, e in enumerate(data["error_rate_pct"]) if e > 0),
                None,
            )
            lines.append(f"  Errors start at: {first_err_rate} req/s")
        lines.append("")

    return "\n".join(lines)


def analyze_cost(gcp: dict, aws: dict) -> str:
    """Generate cost analysis text based on platform pricing."""
    lines = ["=" * 60, "COST ANALYSIS", "=" * 60, ""]

    # GCP Cloud Run pricing (us-central1)
    lines.append("--- GCP Cloud Run (us-central1) ---")
    lines.append("  Pricing: $0.000024/vCPU-s + $0.0000025/GiB-s + $0.40/M requests")
    lines.append("  Free tier: 180K vCPU-s, 360K GiB-s, 2M requests/month")
    if gcp["rates"] and gcp["mean_latency_ms"]:
        avg_lat_s = np.mean(gcp["mean_latency_ms"]) / 1000
        # Cost per request (2 vCPU, 4 GiB)
        cpu_cost = 2 * avg_lat_s * 0.000024
        mem_cost = 4 * avg_lat_s * 0.0000025
        req_cost = 0.40 / 1_000_000
        total_per_req = cpu_cost + mem_cost + req_cost
        lines.append(f"  Avg request duration: {avg_lat_s:.2f}s")
        lines.append(f"  Est. cost per request: ${total_per_req:.6f}")
        lines.append(f"  Est. cost per 1K requests: ${total_per_req * 1000:.4f}")
        lines.append(f"  Est. cost per 1M requests: ${total_per_req * 1_000_000:.2f}")
    lines.append("")

    # AWS Lambda pricing (us-east-1)
    lines.append("--- AWS Lambda (us-east-1) ---")
    lines.append("  Pricing: $0.0000166667/GB-s + $0.20/M requests")
    lines.append("  Free tier: 400K GB-s, 1M requests/month")
    if aws["rates"] and aws["mean_latency_ms"]:
        avg_lat_s = np.mean(aws["mean_latency_ms"]) / 1000
        # Cost per request (3 GB)
        gb_cost = 3 * avg_lat_s * 0.0000166667
        req_cost = 0.20 / 1_000_000
        total_per_req = gb_cost + req_cost
        lines.append(f"  Avg request duration: {avg_lat_s:.2f}s")
        lines.append(f"  Est. cost per request: ${total_per_req:.6f}")
        lines.append(f"  Est. cost per 1K requests: ${total_per_req * 1000:.4f}")
        lines.append(f"  Est. cost per 1M requests: ${total_per_req * 1_000_000:.2f}")
    lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="Analyze k6 load test results")
    parser.add_argument("--results-dir", default="results", help="Results directory")
    args = parser.parse_args()

    results_dir = args.results_dir
    out_dir = Path(results_dir) / "comparison"
    out_dir.mkdir(parents=True, exist_ok=True)

    print("Loading results...")
    gcp_summaries = load_summaries(results_dir, "gcp")
    aws_summaries = load_summaries(results_dir, "aws")

    if not gcp_summaries and not aws_summaries:
        print(f"No results found in {results_dir}/gcp/ or {results_dir}/aws/")
        print("Run load tests first: make test-gcp / make test-aws")
        sys.exit(1)

    gcp = extract_metrics(gcp_summaries) if gcp_summaries else {"rates": [], "mean_latency_ms": [], "p95_latency_ms": [], "throughput_rps": [], "error_rate_pct": []}
    aws = extract_metrics(aws_summaries) if aws_summaries else {"rates": [], "mean_latency_ms": [], "p95_latency_ms": [], "throughput_rps": [], "error_rate_pct": []}

    print(f"  GCP: {len(gcp_summaries)} test results")
    print(f"  AWS: {len(aws_summaries)} test results")

    # Generate plots
    print("\nGenerating plots...")
    plot_execution_time(gcp, aws, out_dir)
    plot_throughput(gcp, aws, out_dir)
    plot_speedup(gcp, aws, out_dir)
    plot_error_rate(gcp, aws, out_dir)

    # Generate text analysis
    print("\nGenerating analysis...")
    analysis_parts = [
        analyze_scalability(gcp, aws),
        analyze_elasticity(gcp, aws),
        analyze_cost(gcp, aws),
    ]
    full_analysis = "\n\n".join(analysis_parts)

    # Print to console
    print("\n" + full_analysis)

    # Save to file
    analysis_file = out_dir / "analysis.txt"
    with open(analysis_file, "w", encoding="utf-8") as f:
        f.write(full_analysis)
    print(f"\nSaved analysis to: {analysis_file}")
    print(f"Plots saved to: {out_dir}")


if __name__ == "__main__":
    main()
