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
RUN python -m compileall -q backend

# pytoyoda is deliberately unpinned for local builds: Toyota changes its API often and pytoyoda
# follows quickly. The dependency layer above is reused from the build cache while requirements.txt
# is unchanged, so upgrade pytoyoda after the code copy: every rebuild with new code (git pull)
# then fetches the newest release. For a new pytoyoda without code changes, build without cache:
#   docker compose build --pull --no-cache && docker compose up -d
# The published image is rebuilt by .github/workflows/docker-image.yml when pytoyoda is released,
# passing PYTOYODA_VERSION so tests and all architectures install the exact same release.
ARG PYTOYODA_VERSION=""
RUN if [ -n "$PYTOYODA_VERSION" ]; then \
        pip install --no-cache-dir --upgrade "pytoyoda==$PYTOYODA_VERSION"; \
    else \
        pip install --no-cache-dir --upgrade pytoyoda; \
    fi

# Optional override for images built without .git, e.g. --build-arg GIT_SHA=$(git rev-parse HEAD)
ARG GIT_SHA=""
ENV APP_GIT_SHA=${GIT_SHA}

# "image" for the published image, so the dashboard explains the right way to update. A Home Assistant
# add-on runs the published image and overrides this with "addon", and APP_DATA_DIR with /data.
ARG INSTALL_CHANNEL="source"
ENV APP_INSTALL_CHANNEL=${INSTALL_CHANNEL}

EXPOSE 8000

# Command to run the application
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
