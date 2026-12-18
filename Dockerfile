# Use an official Python runtime as a parent image
FROM python:3.11-slim

# Set the working directory in the container
WORKDIR /app

# Copy the dependencies file to the working directory
COPY requirements.txt .

# Install any needed packages specified in requirements.txt
RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir -r requirements.txt

# Copy the rest of the application's code to the working directory.
# The GitHub update check reads the running commit from .git/HEAD and .git/refs, so do not
# exclude those in .dockerignore (the object history and data/ secrets are excluded there).
COPY . .

# Optional override for images built without .git, e.g. --build-arg GIT_SHA=$(git rev-parse HEAD)
ARG GIT_SHA=""
ENV APP_GIT_SHA=${GIT_SHA}

# Command to run the application
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]