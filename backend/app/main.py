
from fastapi import FastAPI

# Create the FastAPI application
app = FastAPI(
    title="Dependency Time Machine",
    description="An AI-powered dependency upgrade analysis platform",
    version="1.0.0"
)


# Root endpoint
@app.get("/")
def home():
    return {
        "message": "Welcome to Dependency Time Machine!",
        "project": "Predictive Software Reliability and Upgrade Intelligence",
        "status": "Backend is running successfully"
    }


# Health check endpoint
@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "application": "Dependency Time Machine"
    }
