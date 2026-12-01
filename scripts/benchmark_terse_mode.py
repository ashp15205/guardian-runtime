import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

try:
    from google import genai
    from google.genai import types
except ImportError:
    print("Please install the Gemini SDK: pip install google-genai")
    sys.exit(1)

PROMPTS = [
    "Write a Python script to parse a CSV file and output JSON.",
    "Explain the difference between threading and multiprocessing in Python.",
    "How do I set up a basic React component with hooks?",
    "Refactor this code to be more efficient: `for i in range(len(lst)): print(lst[i])`",
    "What is the best way to handle errors in an Express.js app?",
    "Write a bash script to find all files larger than 100MB and delete them.",
    "Explain how a JWT works and how to securely store it.",
    "Write a SQL query to find the top 5 customers who spent the most money.",
    "How does Garbage Collection work in Go?",
    "Create a Dockerfile for a Node.js web application.",
]

DEFAULT_MODEL = "gemini-2.5-flash"

TERSE_SYSTEM_PROMPT = (
    "You are a highly efficient technical assistant. Be concise and direct. "
    "Provide brief, clear reasoning alongside the required code. "
    "Do not use conversational filler, pleasantries, or repetitive summaries. "
    "Maintain 100% technical accuracy while minimizing unnecessary wordiness."
)


def _format_markdown(report: dict) -> str:
    lines = [
        f"# Terse Mode Benchmark ({report['model']})",
        "",
        f"- **Timestamp:** {report['timestamp']}",
        f"- **Prompts:** {len(report['results'])}",
        f"- **Total Normal Output Tokens:** {report['total_normal_tokens']}",
        f"- **Total Terse Output Tokens:** {report['total_terse_tokens']}",
        f"- **Overall Token Reduction:** {report['overall_reduction_pct']:.2f}%",
        "",
        "| # | Prompt | Normal Tokens | Terse Tokens | Saved (%) |",
        "| --- | --- | ---: | ---: | ---: |",
    ]
    for idx, item in enumerate(report["results"], start=1):
        prompt_preview = item["prompt"].replace("|", "\\|")[:55]
        lines.append(
            f"| {idx} | {prompt_preview} | {item['normal_tokens']} | "
            f"{item['terse_tokens']} | {item['reduction_pct']:.1f}% |"
        )
    lines.append("")
    return "\n".join(lines)


def _save_report(report: dict, output_arg: str) -> tuple[Path, Path]:
    if output_arg == "auto":
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        json_path = Path("benchmarks/results") / f"terse_mode_{ts}.json"
    else:
        json_path = Path(output_arg)
        if json_path.suffix.lower() != ".json":
            json_path = json_path.with_suffix(".json")
    md_path = json_path.with_suffix(".md")
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    md_path.write_text(_format_markdown(report), encoding="utf-8")
    return json_path, md_path


def run_benchmark(model: str = DEFAULT_MODEL, output: str | None = None) -> dict | None:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        print("Please set the GEMINI_API_KEY environment variable to run the benchmark.")
        return None

    client = genai.Client(api_key=api_key)

    print(f"Starting Terse Mode Benchmark across {len(PROMPTS)} developer prompts using {model}...\n")
    normal_tokens = 0
    terse_tokens = 0
    results = []

    for i, prompt in enumerate(PROMPTS):
        print(f"Prompt {i+1}/{len(PROMPTS)}: {prompt[:40]}...")

        try:
            # 1. Normal Call
            res_normal = client.models.generate_content(model=model, contents=prompt)
            normal_count = (res_normal.usage_metadata.candidates_token_count or 0) if res_normal.usage_metadata else 0
            normal_tokens += normal_count
            print("\n[NORMAL AGENT OUTPUT]------------------------------------")
            print((res_normal.text or "").strip())
            print("---------------------------------------------------------")

            # 2. Terse Call
            res_terse = client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(system_instruction=TERSE_SYSTEM_PROMPT),
            )
            terse_count = (res_terse.usage_metadata.candidates_token_count or 0) if res_terse.usage_metadata else 0
            terse_tokens += terse_count
            print("\n[GUARDIAN TERSE MODE OUTPUT]-----------------------------")
            print((res_terse.text or "").strip())
            print("---------------------------------------------------------")

            reduction = ((normal_count - terse_count) / normal_count) * 100 if normal_count > 0 else 0.0
            print(f"\n=> Tokens Used: Normal ({normal_count}) vs Terse ({terse_count}) | SAVED: {reduction:.1f}%\n")
            results.append(
                {
                    "prompt": prompt,
                    "normal_tokens": normal_count,
                    "terse_tokens": terse_count,
                    "reduction_pct": round(reduction, 2),
                }
            )
        except Exception as e:
            print(f"  -> Error calling API: {e}")

    print("====================================")
    print("        BENCHMARK RESULTS           ")
    print("====================================")
    print(f"Total Normal Output Tokens: {normal_tokens}")
    print(f"Total Terse Output Tokens:  {terse_tokens}")

    overall_reduction = ((normal_tokens - terse_tokens) / normal_tokens) * 100 if normal_tokens > 0 else 0.0
    if normal_tokens > 0:
        print(f"\n=> FINAL TOKEN REDUCTION: {overall_reduction:.2f}%")
        print("====================================")

    report = {
        "model": model,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "total_normal_tokens": normal_tokens,
        "total_terse_tokens": terse_tokens,
        "overall_reduction_pct": round(overall_reduction, 2),
        "results": results,
    }

    if output:
        json_path, md_path = _save_report(report, output)
        print(f"\nSaved JSON report to: {json_path}")
        print(f"Saved Markdown summary to: {md_path}")

    return report


def main():
    parser = argparse.ArgumentParser(description="Benchmark Guardian Terse Mode token reduction.")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"Gemini model to benchmark (default: {DEFAULT_MODEL})")
    parser.add_argument(
        "--output",
        nargs="?",
        const="auto",
        default=None,
        help="Save JSON and Markdown reports (defaults to benchmarks/results/terse_mode_<timestamp>.json/.md)",
    )
    args = parser.parse_args()
    run_benchmark(model=args.model, output=args.output)


if __name__ == "__main__":
    main()

