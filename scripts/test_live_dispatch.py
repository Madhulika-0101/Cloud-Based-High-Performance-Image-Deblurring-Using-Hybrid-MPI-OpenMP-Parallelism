import json
import time
import requests

def main():
    api_url = "http://13.238.195.73"
    print(f"Submitting job to {api_url}...")
    files = {
        "image": ("test_blur.png", open("data/browser_tests/test_blur.png", "rb"), "image/png"),
        "reference_image": ("test_sharp.png", open("data/browser_tests/test_sharp.png", "rb"), "image/png"),
    }
    data = {
        "mode": "openmp",
        "threads": 2,
        "device": "cpu",
    }

    resp = requests.post(f"{api_url}/api/jobs", files=files, data=data, timeout=10)
    print(f"Submission status: {resp.status_code}")
    submission = resp.json()
    print("Submission response:", json.dumps(submission, indent=2))
    job_id = submission["job_id"]

    print(f"\nPolling job {job_id} until completion...")
    for i in range(1, 25):
        time.sleep(1)
        status_resp = requests.get(f"{api_url}/api/jobs/{job_id}", timeout=10)
        status_data = status_resp.json()
        status = status_data.get("status")
        stage = status_data.get("stage")
        elapsed = status_data.get("elapsed_seconds")
        print(f"[{i}s] Status: {status} | Stage: {stage} | Elapsed: {elapsed}s")
        if status == "completed":
            break
        elif status == "failed":
            print(f"FAILED: {status_data.get('error')}")
            break

    result_resp = requests.get(f"{api_url}/api/jobs/{job_id}/result", timeout=10)
    print("\n--- FINAL RESULT ---")
    print(json.dumps(result_resp.json(), indent=2))

if __name__ == "__main__":
    main()
