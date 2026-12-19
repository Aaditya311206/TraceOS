"""Start the TraceOS API with a localhost listener."""
import uvicorn

if __name__ == "__main__":
    uvicorn.run("backend.app:app", host="127.0.0.1", port=8000)
