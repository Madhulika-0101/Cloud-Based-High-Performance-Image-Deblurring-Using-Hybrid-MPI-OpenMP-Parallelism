import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.worker.client import HPCWorker

def main():
    api_url = "http://13.238.195.73"
    print(f"Connecting to API hub: {api_url}")
    worker = HPCWorker(api_url=api_url, device="cpu")
    task = worker.poll_for_job()
    print("Polled task:", task)
    if task:
        worker.process_job(task)
        print("Job processing finished successfully!")
    else:
        print("No pending job found.")

if __name__ == "__main__":
    main()
